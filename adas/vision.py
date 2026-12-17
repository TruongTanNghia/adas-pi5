"""Luồng thị giác máy tính: biển báo (chính) -> đèn tín hiệu -> va chạm (phụ, bật/tắt) -> vẽ HUD.

Biển vừa xác nhận được chuyển cho RoadAlertEngine: cập nhật giới hạn tốc độ + tự học vào CSDL.
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from dataclasses import replace

import cv2
import numpy as np

from .alerts import AlertManager
from .detector import Detection, make_detector, resolve_model_path
from .sign_check import check_signs
from .sign_match import SignMatcher
from .hud import draw_hud
from .risk import GROUP_VI, RiskAssessor, watched_groups
from .signs import SignCatalog, SignTracker, _iou as iou
from .config import resolve_path
from .state import SharedState
from .tracker import IouTracker
from .light_cv import LIGHT_BLOCKERS, LightFinder

SIGN_MODEL_LIGHTS = ("Green Light", "Red Light")      # lớp đèn giao thông trong model biển báo VN
from .traffic_light import LightStateTracker

log = logging.getLogger(__name__)


class VisionPipeline(threading.Thread):
    def __init__(self, cfg: dict, camera, gps, alerts: AlertManager, state: SharedState,
                 show_window: bool = False, record_path: str | None = None, max_frames: int | None = None,
                 road=None):
        super().__init__(name="vision", daemon=True)
        self.cfg, self.camera, self.gps, self.alerts, self.state = cfg, camera, gps, alerts, state
        self.road = road
        self.show_window, self.record_path, self.max_frames = show_window, record_path, max_frames
        self._writer = None
        self._running = True
        self.frames_done = 0
        # Video mượt: luồng "stream" lấy khung mới nhất của camera theo web.stream_fps và vẽ kết quả nhận diện
        # gần nhất lên đó, thay vì chỉ gửi khung vừa nhận diện xong (Pi 4: ~2 khung/giây -> video giật).
        # Video file chạy offline thì khung nào cũng phải qua nhận diện -> giữ cách cũ.
        wcfg = cfg["web"]
        self.smooth_stream = bool(wcfg.get("enabled", True) and wcfg.get("smooth_stream", True)
                                  and getattr(getattr(camera, "source", None), "realtime", True))
        self._overlay: dict | None = None
        self._olock = threading.Lock()

        rcfg = cfg["risk"]
        self.groups: dict[str, str] = watched_groups(rcfg)   # vd. chỉ "person" khi risk.watch: [pedestrian]
        self.collision = bool(self.groups)
        self.risk = RiskAssessor(rcfg, cfg["camera"])
        self.tracker = IouTracker()

        ocfg = cfg["models"]["objects"]
        scfg = cfg["models"]["signs"]
        self.sign_cfg = scfg
        self.sign_det = None
        self.ai_error = None    # lý do không chạy được AI (vd. Pi OS 32-bit không có PyTorch) -> chỉ hiện video
        if scfg.get("enabled") and resolve_model_path(scfg["path"]):
            self.sign_det = self._detector(scfg)
        elif scfg.get("enabled"):
            log.warning("Chưa có model biển báo (%s) – tạm dùng lớp 'stop sign' của COCO. "
                        "Xem training/README.md để train model biển báo Việt Nam.", scfg["path"])

        # model COCO chỉ cần cho va chạm / đèn tín hiệu / biển STOP (khi chưa có model biển báo)
        wanted = set(self.groups)
        if cfg["traffic_light"].get("enabled", True):
            wanted.add("traffic light")
        if self.sign_det is None:
            wanted.add("stop sign")
        self.obj_det = None
        if wanted and not self.ai_error:
            self.obj_det = self._detector(ocfg)
            if self.obj_det:
                self.obj_det.classes = self.obj_det.class_ids(wanted) or None
        if self.ai_error:
            log.warning("Không chạy được AI nhận diện (%s) – camera chỉ hiển thị video, không đọc biển báo",
                        self.ai_error)
        else:
            watching = ", ".join(GROUP_VI.get(g, g) for g in sorted(set(self.groups.values())))
            log.info("Thị giác: biển báo=%s, đèn=%s, cảnh báo phía trước=%s",
                     "model VN" if self.sign_det else "STOP (COCO)",
                     "bật" if "traffic light" in wanted else "tắt", watching or "tắt")

        self.catalog = SignCatalog(resolve_path(scfg["catalog"]))
        self.signs = SignTracker(self.catalog, scfg["confirm_hits"], scfg["confirm_window"],
                                 scfg["hold_s"], scfg["repeat_s"], low_speed_kmh=scfg.get("low_speed_kmh", 30),
                                 low_speed_min_conf=scfg.get("low_speed_min_conf", 0.8),
                                 instant_conf=scfg.get("instant_conf"))
        # So với hình biển chuẩn: chạy ở luồng riêng (realtime) để biển rõ, gần được đọc ngay, không chờ model
        self._sign_lock = threading.RLock()
        self._near: list[tuple] = []          # vùng có dạng biển, đủ to để cần khung nhìn gần
        self._was_near = False
        self._watch_until = 0.0               # vừa thấy người phía trước -> chưa được bỏ lượt model người
        self._turn = (-1, False)              # (số khung, có chạy model biển không)
        self._sign_lights: list[tuple] = []   # cột đèn model biển vừa thấy, chuyển cho bộ đọc đèn
        self.matcher = None
        tpl = resolve_path(scfg.get("templates") or "")
        if scfg.get("enabled") and scfg.get("match", True) and tpl and tpl.is_file():
            self.matcher = SignMatcher(tpl)
        self.match_thread = self.matcher is not None and bool(
            getattr(getattr(camera, "source", None), "realtime", True))
        tl = cfg["traffic_light"]
        self.tl_cfg = tl
        self.light_tracker = LightStateTracker(tl["confirm_frames"])
        self.lights = LightFinder(tl)       # model AI tìm cột đèn + OpenCV đọc màu mọi khung

    def _detector(self, mcfg: dict):
        try:
            m = self.cfg["models"]
            return make_detector(mcfg["path"], mcfg["imgsz"], mcfg["conf"], mcfg.get("iou", 0.5),
                                 threads=m.get("ncnn_threads"), separate_process=m.get("ncnn_process"))
        except ImportError as e:      # thiếu cả ultralytics lẫn ncnn
            self.ai_error = f"thiếu thư viện {e.name or e}"
        except Exception as e:
            self.ai_error = str(e)
        return None

    def stop(self):
        self._running = False

    # ------------------------------------------------------------
    def _sign_turn(self, frame_i, ts=None) -> bool:
        """Khung này có chạy model biển không – quyết một lần cho mỗi khung (người vừa xuất hiện giữa khung không
        làm đổi ý). Đang có người phía trước thì model biển thưa lại (busy_every_n_frames) để model người chạy dày."""
        if self.sign_det is None:
            return False
        if self._turn[0] != frame_i:
            n = int(self.sign_cfg.get("every_n_frames", 2))
            if ts is not None and ts < self._watch_until:
                n = max(n, int(self.sign_cfg.get("busy_every_n_frames", n)))
            self._turn = (frame_i, frame_i % max(1, n) == 0)
        return self._turn[1]

    def _skip_objects(self, frame_i, ts) -> bool:
        """Máy chậm (Pi 4): lượt chạy model biển thì bỏ model người/đèn để biển được xét dày hơn – trừ khi
        vừa thấy người đi bộ (hoặc nhóm đang theo dõi) phía trước: khi đó lượt nào cũng chạy model người."""
        return (bool(self.cfg["models"]["objects"].get("skip_on_sign_frames", False))
                and ts >= self._watch_until and self._sign_turn(frame_i, ts))

    def _detect_signs(self, frame, frame_i, ts, coco_dets):
        H, W = frame.shape[:2]
        roi_px = None
        if self.sign_det is not None:
            if not self._sign_turn(frame_i, ts):
                return [], roi_px, False
            fx1, fy1, fx2, fy2 = self.sign_cfg.get("roi", [0, 0, 1, 1])
            x1, y1, x2, y2 = int(fx1 * W), int(fy1 * H), int(fx2 * W), int(fy2 * H)
            roi_px = (x1, y1, x2, y2)
            near = self._near_view(frame, roi_px)
            if near is not None:
                crop, ox, oy, k = near
                found = [replace(d, x1=d.x1 / k + ox, y1=d.y1 / k + oy, x2=d.x2 / k + ox, y2=d.y2 / k + oy)
                         for d in self.sign_det(crop)]
                # chỉ lấy kết quả trùng vùng có dạng biển (model có khi khoanh cả tờ giấy rồi gọi bừa một tên)
                found = [d for d in found if any(iou(d, Detection(*b, 1.0, -1, "")) > .4 for b in self._near)]
            else:
                found = [d.shifted(x1, y1) for d in self.sign_det(frame[y1:y2, x1:x2])]
            # model biển có lớp "Green Light" / "Red Light" (chính cột đèn): đưa sang bộ đọc đèn, không phải biển
            lights = [(d.x1, d.y1, d.x2, d.y2) for d in found if d.label in SIGN_MODEL_LIGHTS]
            if lights:
                self._sign_lights = lights
            found = [d for d in found if d.label not in SIGN_MODEL_LIGHTS]
            dets = check_signs(found, frame, self.catalog)
        else:
            dets = [d for d in coco_dets if d.label == "stop sign"]
        with self._sign_lock:
            return self.signs.update(dets, ts), roi_px, True

    def _near_view(self, frame, roi_px):
        """Biển chiếm nhiều khung hình (hoặc bị cạnh vùng roi cắt ngang) thì model nhận kém vì chỉ học biển nhỏ:
        xen kẽ một lượt nhìn rộng hơn quanh biển đó, để biển còn khoảng 60 px trong ảnh vào model."""
        near, self._was_near = (self._near if not self._was_near else []), False
        if not near:
            return None
        x1, y1, x2, y2 = max(near, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        size = self.sign_det.imgsz
        mh, mw = size if isinstance(size, (tuple, list)) else (size, size)
        s = max(x2 - x1, y2 - y1) / 60.0
        w, h = int(mw * s), int(mh * s)
        ox, oy = int((x1 + x2 - w) / 2), int((y1 + y2 - h) / 2)
        H, W = frame.shape[:2]
        a, b, c, d = max(0, ox), max(0, oy), min(W, ox + w), min(H, oy + h)
        if c - a < 16 or d - b < 16:
            return None
        k = min(1.0, mw / w)                   # thu nhỏ trước cho nhẹ rồi mới đệm viền
        part = cv2.resize(frame[b:d, a:c], None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        view = np.full((max(1, int(h * k)) + 2, max(1, int(w * k)) + 2, 3), 114, np.uint8)
        py, px = int((b - oy) * k), int((a - ox) * k)
        part = part[:view.shape[0] - py, :view.shape[1] - px]
        view[py:py + part.shape[0], px:px + part.shape[1]] = part
        self._was_near = True
        return view, ox, oy, k

    def _match_signs(self, frame, ts) -> list:
        """Một lượt so mẫu trên cả khung hình -> biển vừa được xác nhận."""
        H, W = frame.shape[:2]
        dets, boxes = self.matcher.scan(frame)
        rx1, ry1, rx2, ry2 = self.sign_cfg.get("roi", [0, 0, 1, 1])
        near = []
        for b in boxes:
            cut = b[0] < rx1 * W < b[2] or b[1] < ry2 * H < b[3]
            if max(b[2] - b[0], b[3] - b[1]) > 0.11 * W or cut:
                near.append(b)
        self._near = near
        if not dets:
            return []
        with self._sign_lock:
            return self.signs.update(dets, ts, advance=False)

    def _on_new_signs(self, newly, frame_wh) -> None:
        for info in newly:
            if self.road is not None:
                tr = self.signs.tracks.get(info.key)
                self.road.on_camera_sign(info, tr.box if tr else None, frame_wh,
                                         seen_ts=tr.last_seen if tr else None)
            else:
                self.alerts.on_sign(info, self.sign_cfg.get("speak_unknown", False))

    def _match_loop(self):
        period = 1.0 / max(0.5, float(self.sign_cfg.get("match_fps", 4)))
        seq = -1
        while self._running:
            t0 = time.monotonic()
            seq, frame, ts = self.camera.read(seq, timeout=1.0)
            if frame is None:
                continue
            try:
                newly = self._match_signs(frame, ts)
                self._on_new_signs(newly, (frame.shape[1], frame.shape[0]))
            except Exception as e:
                log.warning("So mẫu biển báo lỗi: %s", e)
            used = time.monotonic() - t0          # máy chậm thì nghỉ lâu hơn, tối đa khoảng 40% một lõi
            time.sleep(max(0.02, 1.5 * used, period - used))

    def _traffic_light(self, frame, ts, dets=None):
        """dets: kết quả model đối tượng nếu vừa chạy ở khung này, None nếu không chạy.
        Trả về (khung + màu để vẽ, màu đèn chính, có kết quả mới) – xem LightFinder."""
        if not self.tl_cfg.get("enabled", True):
            return [], None, False
        boxes = None if dets is None else [(d.x1, d.y1, d.x2, d.y2) for d in dets if d.label == "traffic light"]
        # người, xe model vừa thấy: đốm đỏ/vàng trên đó là áo, mũ, đèn hậu – không phải đèn giao thông
        blockers = None if dets is None else [(d.x1, d.y1, d.x2, d.y2) for d in dets if d.label in LIGHT_BLOCKERS]
        extra, self._sign_lights = self._sign_lights, []
        return self.lights.update(frame, ts, boxes, blockers, extra_boxes=extra)

    def run(self):
        seq = -1
        frame_i = 0
        fps = 0.0
        t_prev = time.perf_counter()
        roi_px = None
        try:
            if self.obj_det:
                self.obj_det.warmup()
            if self.sign_det:
                self.sign_det.warmup()
        except Exception as e:
            log.warning("Warmup lỗi: %s", e)
        if self.smooth_stream:
            threading.Thread(target=self._stream_loop, name="stream", daemon=True).start()
        if self.match_thread:
            threading.Thread(target=self._match_loop, name="sign-match", daemon=True).start()

        tracks, hazards, top, light_boxes, light, state = [], [], 0, [], None, None
        while self._running:
            seq, frame, ts = self.camera.read(seq, timeout=1.0)
            if frame is None:
                continue
            frame_i += 1
            H, W = frame.shape[:2]
            speed = self.gps.speed_kmh()

            dets = []
            ran_objects = False
            if self.obj_det and not self._skip_objects(frame_i, ts):   # lượt bỏ qua: giữ kết quả lần trước
                dets = self.obj_det(frame)
                ran_objects = True
                tracks, hazards, top = [], [], 0
                if self.collision:
                    hazard_dets = [d for d in dets if d.label in self.groups]
                    if hazard_dets:
                        self._watch_until = ts + 3.0
                    tracks = self.tracker.update(hazard_dets, ts, self.groups, frame.shape)
                    hazards, top = self.risk.assess(tracks, frame.shape, speed)
                    self.alerts.on_hazards(hazards, top, speed)


            # đèn giao thông: OpenCV đọc màu mọi khung, không chỉ khung model đối tượng chạy
            boxes_now, color, fresh = self._traffic_light(frame, ts, dets if ran_objects else None)
            if fresh:
                light_boxes, light = boxes_now, color
                state, prev = self.light_tracker.update(light)
                if prev is not None:
                    self.alerts.on_light_change(state, prev, speed)

            newly, roi, ran = self._detect_signs(frame, frame_i, ts, dets)
            roi_px = roi or roi_px
            if self.matcher is not None and not self.match_thread:
                newly = newly + self._match_signs(frame, ts)
            self._on_new_signs(newly, (W, H))
            if self.road is None:      # chạy riêng luồng thị giác (không có CSDL): giới hạn theo biển camera
                self.alerts.check_overspeed(speed, self.signs.speed_limit)

            # ---- vẽ & xuất ----
            infer = {}
            if self.obj_det:
                infer["obj"] = self.obj_det.last_ms
            if self.sign_det:
                infer["sign"] = self.sign_det.last_ms
            overlay = dict(zone_px=self.risk.zone_px(W, H) if self.collision else None,
                           tracks=[copy.copy(t) for t in tracks], sign_boxes=self._sign_boxes(ts),
                           sign_roi_px=roi_px, lights=light_boxes, top_level=top, fps=fps, infer_ms=infer)
            img = None
            if self.smooth_stream:
                with self._olock:
                    self._overlay = overlay
                if self.record_path or self.show_window:
                    img = draw_hud(frame.copy(), **overlay, blink=(frame_i // 3) % 2 == 0)
            else:
                img = draw_hud(frame, **overlay, blink=(frame_i // 3) % 2 == 0)
            self._publish(img, hazards, top, light or state, fps, infer)

            now = time.perf_counter()
            dt = now - t_prev
            t_prev = now
            if dt > 0:
                fps = 0.9 * fps + 0.1 * (1.0 / dt) if fps else 1.0 / dt
            self.frames_done = frame_i
            if self.max_frames and frame_i >= self.max_frames:
                break
        self._close()

    def _sign_boxes(self, ts):
        with self._sign_lock:      # model biển trên Pi 4 vài giây mới chạy một lượt -> giữ khung lâu hơn
            return self.signs.boxes(ts, float(self.sign_cfg.get("box_hold_s", 1.5)))

    def _stream_loop(self):
        """Gửi video lên giao diện theo stream_fps, độc lập với tốc độ nhận diện."""
        period = 1.0 / max(1, int(self.cfg["web"].get("stream_fps", 15)))
        seq, n = -1, 0
        while self._running:
            t0 = time.monotonic()
            seq, frame, _ = self.camera.read(seq, timeout=1.0)
            if frame is None:
                continue
            n += 1
            with self._olock:
                ov = self._overlay
            img = frame.copy()
            if ov:
                ov = {**ov, "sign_boxes": self._sign_boxes(time.monotonic())}    # biển: lấy kết quả mới nhất
                draw_hud(img, **ov, blink=(n // 3) % 2 == 0)
            try:
                self._send_jpeg(img)
            except Exception as e:
                log.debug("stream lỗi: %s", e)
            time.sleep(max(0.0, period - (time.monotonic() - t0)))

    def _send_jpeg(self, frame):
        wcfg = self.cfg["web"]
        sw = int(wcfg.get("stream_width", 960))
        out = frame
        if frame.shape[1] > sw:
            out = cv2.resize(frame, (sw, int(frame.shape[0] * sw / frame.shape[1])), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, int(wcfg.get("jpeg_quality", 70))])
        if ok:
            self.state.set_jpeg(buf.tobytes())

    def _publish(self, frame, hazards, top, light, fps, infer):
        """frame: khung đã vẽ HUD (None khi luồng stream lo phần video và không ghi/hiện cửa sổ)."""
        wcfg = self.cfg["web"]
        if frame is not None and self.record_path:
            if self._writer is None:
                h, w = frame.shape[:2]
                self._writer = cv2.VideoWriter(self.record_path, cv2.VideoWriter_fourcc(*"mp4v"), 15, (w, h))
            self._writer.write(frame)
        if frame is not None and self.show_window:
            cv2.imshow("ADAS Pi5", frame)
            if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                self._running = False
        if frame is not None and wcfg.get("enabled", True) and not self.smooth_stream:
            self._send_jpeg(frame)
        self.state.set_vision({
            "fps": round(fps, 1),
            "camera_fps": round(getattr(self.camera, "fps", 0.0), 1),
            "infer_ms": {k: round(v, 1) for k, v in infer.items()},
            "level": top,
            "hazards": [h.to_dict() for h in hazards[:8]],
            "signs": self._active_signs(),
            "light": light,
            "sign_model": bool(self.sign_det),
            "collision": self.collision,
        }, self.signs.speed_limit)

    def _active_signs(self):
        with self._sign_lock:
            return self.signs.active()

    def _close(self):
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        if self.show_window:
            cv2.destroyAllWindows()
