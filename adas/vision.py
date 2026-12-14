"""Luồng thị giác máy tính: biển báo (chính) -> đèn tín hiệu -> va chạm (phụ, bật/tắt) -> vẽ HUD.

Biển vừa xác nhận được chuyển cho RoadAlertEngine: cập nhật giới hạn tốc độ + tự học vào CSDL.
"""
from __future__ import annotations

import copy
import logging
import threading
import time

import cv2

from .alerts import AlertManager
from .detector import make_detector, resolve_model_path
from .sign_check import check_signs
from .hud import draw_hud
from .risk import GROUP_VI, RiskAssessor, watched_groups
from .signs import SignCatalog, SignTracker
from .config import resolve_path
from .state import SharedState
from .tracker import IouTracker
from .traffic_light import LightStateTracker, classify_light_color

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
                                 low_speed_min_conf=scfg.get("low_speed_min_conf", 0.8))
        tl = cfg["traffic_light"]
        self.tl_cfg = tl
        self.light_tracker = LightStateTracker(tl["confirm_frames"])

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
    def _detect_signs(self, frame, frame_i, ts, coco_dets):
        H, W = frame.shape[:2]
        roi_px = None
        if self.sign_det is not None:
            if frame_i % max(1, int(self.sign_cfg.get("every_n_frames", 2))) != 0:
                return [], roi_px, False
            fx1, fy1, fx2, fy2 = self.sign_cfg.get("roi", [0, 0, 1, 1])
            x1, y1, x2, y2 = int(fx1 * W), int(fy1 * H), int(fx2 * W), int(fy2 * H)
            roi_px = (x1, y1, x2, y2)
            crop = frame[y1:y2, x1:x2]
            dets = check_signs([d.shifted(x1, y1) for d in self.sign_det(crop)], frame, self.catalog)
        else:
            dets = [d for d in coco_dets if d.label == "stop sign"]
        return self.signs.update(dets, ts), roi_px, True

    def _traffic_light(self, frame, dets):
        if not self.tl_cfg.get("enabled", True):
            return [], None
        H, W = frame.shape[:2]
        lo, hi = self.tl_cfg["center_band"]
        boxes, best, best_h = [], None, 0.0
        for d in dets:
            if d.label != "traffic light":
                continue
            crop = frame[max(0, int(d.y1)):int(d.y2), max(0, int(d.x1)):int(d.x2)]
            color, _ = classify_light_color(crop)
            boxes.append(((d.x1, d.y1, d.x2, d.y2), color))
            if d.h >= self.tl_cfg["min_height_frac"] * H and lo * W <= d.cx <= hi * W and d.h > best_h:
                best, best_h = color, d.h
        return boxes, best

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

        while self._running:
            seq, frame, ts = self.camera.read(seq, timeout=1.0)
            if frame is None:
                continue
            frame_i += 1
            H, W = frame.shape[:2]
            speed = self.gps.speed_kmh()

            dets = self.obj_det(frame) if self.obj_det else []
            tracks, hazards, top = [], [], 0
            if self.collision:
                hazard_dets = [d for d in dets if d.label in self.groups]
                tracks = self.tracker.update(hazard_dets, ts, self.groups, frame.shape)
                hazards, top = self.risk.assess(tracks, frame.shape, speed)
                self.alerts.on_hazards(hazards, top, speed)

            light_boxes, light = self._traffic_light(frame, dets)
            state, prev = self.light_tracker.update(light)
            if prev is not None:
                self.alerts.on_light_change(state, prev, speed)

            newly, roi, ran = self._detect_signs(frame, frame_i, ts, dets)
            roi_px = roi or roi_px
            for info in newly:
                if self.road is not None:
                    tr = self.signs.tracks.get(info.key)
                    self.road.on_camera_sign(info, tr.box if tr else None, (W, H))
                else:
                    self.alerts.on_sign(info, self.sign_cfg.get("speak_unknown", False))
            if self.road is None:      # chạy riêng luồng thị giác (không có CSDL): giới hạn theo biển camera
                self.alerts.check_overspeed(speed, self.signs.speed_limit)

            # ---- vẽ & xuất ----
            infer = {}
            if self.obj_det:
                infer["obj"] = self.obj_det.last_ms
            if self.sign_det:
                infer["sign"] = self.sign_det.last_ms
            overlay = dict(zone_px=self.risk.zone_px(W, H) if self.collision else None,
                           tracks=[copy.copy(t) for t in tracks], sign_boxes=self.signs.boxes(ts),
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
            "signs": self.signs.active(),
            "light": light,
            "sign_model": bool(self.sign_det),
            "collision": self.collision,
        }, self.signs.speed_limit)

    def _close(self):
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        if self.show_window:
            cv2.destroyAllWindows()
