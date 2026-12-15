"""RoadAlertEngine – bộ não cảnh báo giao thông kiểu Vietmap (chạy theo GPS, không cần camera).

Mỗi chu kỳ (mặc định 5 Hz):
  1. Cập nhật quãng đường đã đi (odometer) và hướng đi.
  2. Lấy từ CSDL các điểm PHÍA TRƯỚC: hành lang ±30° quanh hướng đi, bán kính 500 m,
     hướng áp dụng của điểm trùng hướng xe.
  3. Đọc cảnh báo ở các mốc 500 / 200 m, gộp các điểm sát nhau thành một câu:
     "Phía trước ba trăm mét có camera phạt nguội, tốc độ tối đa sáu mươi".
  4. Phát hiện xe ĐI QUA điểm -> cập nhật SpeedLimitResolver (biển tốc độ, hết hạn chế, khu dân cư).
  5. So tốc độ GPS với giới hạn hiện hành -> cảnh báo quá tốc độ 3 mức (AlertManager).

Từ luồng camera (on_camera_sign): biển vừa xác nhận -> cập nhật giới hạn ngay, đọc biển (trừ khi
đã được báo trước từ CSDL) và TỰ HỌC: lưu biển vào CSDL kèm vị trí ước lượng + hướng đi, gộp với
các lần thấy trước trong bán kính 30 m. Lần sau đi qua, thiết bị báo trước khi camera nhìn thấy biển.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from .geo import destination_point, haversine_m, relative_position
from .sensor import fov_of
from .pointdb import POINT_TYPES, AlertPoint, PointDB, direction_ok
from .speed_limit import SpeedLimitResolver
from .vi_text import distance_phrase, lower_first, number_to_words

log = logging.getLogger(__name__)

CAMERA_TYPES = ("speed_camera", "traffic_camera")
# thứ tự áp dụng khi đi qua nhiều điểm trong cùng một chu kỳ
PASS_ORDER = {"residential_start": 0, "residential_end": 0, "speed_end": 1, "speed_limit": 2}


def sign_to_point(info) -> tuple[str, str, int | None] | None:
    """Biển camera nhận diện (SignInfo) -> (loại điểm, mã biển, giá trị) để lưu CSDL; None = không lưu."""
    code = info.code or ""
    if info.type == "speed_limit":
        return ("speed_limit", "P.127", int(info.value)) if info.value else None
    if info.type == "end_limit":
        return "speed_end", code, None
    if code == "R.420":
        return "residential_start", code, None
    if code == "R.421":
        return "residential_end", code, None
    if code == "CAM.GS":                   # biển "Đường có camera giám sát" -> tự học vị trí camera
        return "traffic_camera", code, None
    if code == "W.244":                    # "Đoạn đường hay xảy ra tai nạn" -> điểm đen
        return "black_spot", code, None
    if code.startswith("GEN-") or info.type not in ("prohibitory", "warning", "mandatory"):
        return None
    return info.type, code, None


def point_phrase(p: AlertPoint, limit_hint: int | None = None) -> str:
    """Phần câu mô tả một điểm, ghép sau "Phía trước <khoảng cách> ..."."""
    t, v = p.type, p.value
    if t == "speed_camera":
        lim = v or limit_hint
        return "có camera phạt nguội" + (f", tốc độ tối đa {number_to_words(lim)}" if lim else "")
    if t == "traffic_camera":
        return "có camera giám sát giao thông"
    if t == "speed_limit":
        return f"có biển hạn chế tốc độ {number_to_words(v)}" if v else "có biển hạn chế tốc độ"
    if t == "speed_end":
        return "có biển hết hạn chế tốc độ"
    if t == "school":
        return "có trường học, chú ý giảm tốc độ"
    if t == "black_spot":
        return "là điểm đen tai nạn, hãy đi chậm"
    if t == "residential_start":
        return "bắt đầu khu đông dân cư"
    if t == "residential_end":
        return "hết khu đông dân cư"
    if t == "railway":
        return "có đường sắt cắt ngang"
    if t == "toll":
        return "có trạm thu phí"
    name = p.name or POINT_TYPES.get(t, "biển báo")
    name = name if name.lower().startswith("biển") else f"biển {lower_first(name)}"
    return f"có {lower_first(name)}"


def position_at_capture(lat: float, lon: float, heading: float, speed_kmh: float, lag_s: float,
                        max_lag_s: float = 5.0) -> tuple[float, float]:
    """Vị trí xe lúc chụp khung hình: lùi lại quãng xe đã đi trong lúc mô hình chạy.

    Trên Pi 4 một lần nhận biển mất khoảng 2 giây; lấy GPS lúc xác nhận thì ở 60 km/h điểm học
    lệch hơn 30 m về phía trước biển."""
    lag_s = min(max(0.0, lag_s), max_lag_s)
    back = max(0.0, speed_kmh) / 3.6 * lag_s
    if back < 0.5:
        return lat, lon
    return destination_point(lat, lon, (heading + 180.0) % 360.0, back)


def estimate_sign_position(lat: float, lon: float, heading: float, box=None, frame_wh=None,
                           hfov_deg: float = 66.0, vfov_deg: float = 41.0, sign_size_m: float = 0.7,
                           default_m: float = 20.0, clamp_m=(5.0, 60.0)) -> tuple[float, float]:
    """Vị trí biển ≈ vị trí xe + khoảng cách ước lượng từ kích thước biển trên ảnh (camera lỗ kim)."""
    dist, ang = default_m, 0.0
    if box is not None and frame_wh:
        W, H = frame_wh
        x1, y1, x2, y2 = box
        h = max(1.0, y2 - y1)
        fy = (H / 2.0) / math.tan(math.radians(vfov_deg) / 2.0)
        fx = (W / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
        dist = min(max(fy * sign_size_m / h, clamp_m[0]), clamp_m[1])
        ang = math.degrees(math.atan(((x1 + x2) / 2.0 - W / 2.0) / fx))
    return destination_point(lat, lon, (heading + ang) % 360.0, dist / math.cos(math.radians(ang)))


@dataclass
class _Tracked:
    point: AlertPoint
    first_seen: float
    last_in_corridor: float
    dist: float = float("inf")
    along: float = float("inf")
    cross: float = 0.0
    bands: set = field(default_factory=set)
    announced: bool = False


class RoadAlertEngine(threading.Thread):
    def __init__(self, cfg: dict, db: PointDB, resolver: SpeedLimitResolver, gps, alerts, catalog=None):
        super().__init__(name="road-alerts", daemon=True)
        self.full_cfg = cfg
        self.cfg = cfg["road_alerts"]
        self.lcfg = self.cfg.get("learn") or {}
        self.cam_cfg = cfg.get("camera", {})
        self.db, self.resolver, self.gps, self.alerts, self.catalog = db, resolver, gps, alerts, catalog
        self._lock = threading.RLock()
        self._running = True
        self.tracked: dict[int, _Tracked] = {}
        self._passed_ids: dict[int, float] = {}               # id điểm vừa đi qua -> odo lúc qua
        self.odo = 0.0
        self._prev_pos = None
        self._heading: float | None = None
        self._recent_announced: deque = deque(maxlen=40)    # (now, type, code, value, lat, lon)
        self._learn_last: dict[tuple, float] = {}            # (type, code, value) -> odo lần học trước
        self.passed: deque = deque(maxlen=5)
        self.learned: deque = deque(maxlen=5)
        self._last_limit_key = None
        self._db_total = db.count()
        self._db_total_at = 0.0
        self._snapshot: dict = {}
        # nhớ trạng thái khu đông dân cư qua các lần khởi động
        if self.cfg.get("remember_zone", True):
            saved = db.get_meta("residential")
            if saved is not None:
                resolver.residential = bool(saved)
            resolver.on_zone_change = lambda res: db.set_meta("residential", bool(res))
        self._publish(None, None, 0.0)

    # ---------------- vòng lặp ----------------
    def run(self):
        period = 1.0 / max(1.0, float(self.cfg.get("hz", 5)))
        while self._running:
            t0 = time.monotonic()
            try:
                self.tick()
            except Exception:
                log.exception("Lỗi road-alerts tick")
            time.sleep(max(0.02, period - (time.monotonic() - t0)))

    def stop(self):
        self._running = False

    # ---------------- một chu kỳ ----------------
    def tick(self, fix=None, now: float | None = None) -> None:
        fix = fix or self.gps.latest()
        now = time.monotonic() if now is None else now
        if not fix.valid:
            self.alerts.check_overspeed(None, None, now)
            self._publish(None, None, now)
            return
        speed = fix.speed_kmh
        with self._lock:
            self._update_odometer(fix)
            if fix.heading is not None and (speed >= self.cfg["min_heading_speed_kmh"] or self._heading is None):
                self._heading = fix.heading
            heading = self._heading
            self.resolver.update(self.odo, heading, speed)
            passed, to_say = [], []
            if heading is not None:
                passed, to_say = self._scan(fix, heading, now)
            for tr in sorted(passed, key=lambda t: PASS_ORDER.get(t.point.type, 9)):
                self._on_pass(tr.point, now)
        for text, key, prio, level in to_say:
            self.alerts.notify(key, text, level=level, priority=prio, cooldown_s=0, ttl_s=7.0, now=now)
        limit = self.resolver.current()
        self._log_limit_change(limit, now)
        self.alerts.check_overspeed(speed, limit.value, now)
        self._publish(fix, heading, now)

    def _update_odometer(self, fix) -> None:
        pos = (fix.lat, fix.lon)
        if self._prev_pos is None:
            self._prev_pos = pos
            return
        dd = haversine_m(*self._prev_pos, *pos)
        if dd > 250:                    # nhảy vị trí (mất fix lâu, đổi tuyến giả lập) -> không cộng
            self._prev_pos = pos
        elif fix.speed_kmh >= 2.0 or dd > 8.0:   # đứng yên: bỏ qua nhiễu GPS
            self.odo += dd
            self._prev_pos = pos

    def _scan(self, fix, heading: float, now: float):
        c = self.cfg
        lat, lon = fix.lat, fix.lon
        # lấy rộng thêm cluster_m để điểm nằm ngay sau mốc 500 m được đọc chung câu với điểm trước nó
        for pid in [k for k, o in self._passed_ids.items() if self.odo - o > 1000]:
            del self._passed_ids[pid]
        for a in self.db.corridor(lat, lon, heading, c["radius_m"] + c["cluster_m"], c["half_angle_deg"],
                                  c["heading_tol_deg"], c["min_confidence"]):
            if a.point.id in self._passed_ids and self.odo - self._passed_ids[a.point.id] < 100:
                continue                       # vừa đi qua (trong bán kính pass_radius_m) – không theo dõi lại
            tr = self.tracked.get(a.point.id)
            if tr is None:
                tr = self.tracked[a.point.id] = _Tracked(a.point, now, now)
            tr.point, tr.last_in_corridor = a.point, now
        passed = []
        for pid, tr in list(self.tracked.items()):
            p = tr.point
            d, _, along, cross = relative_position(lat, lon, heading, p.lat, p.lon)
            tr.dist, tr.along, tr.cross = d, along, cross
            if not direction_ok(p.heading, heading, c["heading_tol_deg"]):
                del self.tracked[pid]              # quay đầu / rẽ sang hướng khác
                continue
            if d <= c["pass_radius_m"] or (along <= c["pass_along_m"] and abs(cross) <= c["pass_cross_m"]):
                passed.append(tr)
                del self.tracked[pid]
                self._passed_ids[pid] = self.odo
                continue
            if d > c["radius_m"] + 150 or (now - tr.last_in_corridor > c["lost_s"] and d > 60):
                del self.tracked[pid]
        return passed, self._announcements(now)

    # ---------------- đọc cảnh báo trước ----------------
    def _should_announce(self, p: AlertPoint, current_limit: int) -> bool:
        if p.source == "camera" and p.confirmations < int(self.lcfg.get("min_confirmations_to_warn", 1)):
            return False
        if p.type == "speed_limit":
            return bool(p.value) and p.value != current_limit    # cùng giới hạn hiện tại -> không nói
        return p.type in self.cfg.get("announce_types", POINT_TYPES)

    def _limit_hint(self, cam: _Tracked, group: list[_Tracked], current: int) -> int:
        for g in group:
            if g.point.type == "speed_limit" and g.point.value:
                return g.point.value
        before = [t for t in self.tracked.values()
                  if t.point.type == "speed_limit" and t.point.value and 0 < t.along <= cam.along]
        if before:
            return max(before, key=lambda t: t.along).point.value
        return current

    def _mark(self, tr: _Tracked, band: float) -> None:
        for b in self.cfg["announce_m"]:
            if b >= band or tr.dist - b < self.cfg["min_gap_m"]:   # mốc kế tiếp quá gần -> bỏ, tránh nói liền 2 lần
                tr.bands.add(b)

    def _announcements(self, now: float) -> list[tuple]:
        bands = sorted(self.cfg["announce_m"])
        current = self.resolver.current().value
        speakable = {pid: tr for pid, tr in self.tracked.items()
                     if tr.along > 0 and self._should_announce(tr.point, current)}
        due: list[tuple[_Tracked, float]] = []
        for tr in self.tracked.values():
            if tr.along <= 0:
                continue
            band = next((b for b in bands if tr.dist <= b), None)
            if band is None or band in tr.bands:
                continue
            self._mark(tr, band)
            if tr.point.id in speakable:
                due.append((tr, band))
        due.sort(key=lambda x: x[0].dist)
        due_ids = {tr.point.id for tr, _ in due}
        out, done = [], set()
        for lead, band in due:
            if lead.point.id in done:
                continue
            # gộp điểm dẫn đầu với các điểm ngay sau nó (< cluster_m), kể cả điểm chưa tới mốc:
            # biển 60 + camera cách 40 m -> "có camera phạt nguội, tốc độ tối đa sáu mươi"
            group = []
            for pid, tr in speakable.items():
                if pid in done or not (tr is lead or 0 <= tr.dist - lead.dist <= self.cfg["cluster_m"]):
                    continue
                if pid not in due_ids:
                    if band in tr.bands:
                        continue
                    self._mark(tr, band)
                group.append(tr)
                done.add(pid)
            out.append(self._sentence(lead, group, current, now))
        return out

    def _sentence(self, lead: _Tracked, group: list[_Tracked], current: int, now: float) -> tuple:
        group = sorted(group, key=lambda t: (t.point.type not in CAMERA_TYPES, t.dist))
        has_cam = any(t.point.type == "speed_camera" for t in group)
        phrases = []
        for t in group:
            p = t.point
            if p.type == "speed_limit" and has_cam:
                continue                                    # đã nói trong câu camera
            hint = self._limit_hint(t, group, current) if p.type == "speed_camera" else None
            phrases.append(point_phrase(p, hint))
            t.announced = True
            self._recent_announced.append((now, p.type, p.code, p.value, p.lat, p.lon))
        text = f"Phía trước {distance_phrase(lead.dist)} " + ", ".join(phrases)
        near = lead.dist <= min(self.cfg["announce_m"]) + 1
        level = "camera" if lead.point.type in CAMERA_TYPES else (
            "warn" if lead.point.type in ("black_spot", "school", "railway") else "sign")
        return text, f"road:{lead.point.id}:{int(lead.dist)}", (2 if near else 3), level

    # ---------------- đi qua điểm ----------------
    def _on_pass(self, p: AlertPoint, now: float) -> None:
        self.passed.appendleft({"id": p.id, "type": p.type, "label": p.label, "value": p.value, "ts": time.time()})
        r = self.resolver
        if p.type == "speed_limit" and p.value:
            r.on_speed_sign(p.value, source="db", origin=p.source, point_id=p.id, code=p.code or "P.127",
                            confirmations=p.confirmations)
        elif p.type == "speed_end":
            r.on_speed_end(source="db")
        elif p.type == "residential_start":
            r.on_zone(True, source="db")
        elif p.type == "residential_end":
            r.on_zone(False, source="db")

    def _log_limit_change(self, limit, now: float) -> None:
        key = (limit.value, limit.source, limit.point_id)
        if self._last_limit_key is not None and key != self._last_limit_key:
            self.alerts.notify("limit", f"Giới hạn {limit.value} km/h – {limit.label}", level="limit",
                               speak=False, cooldown_s=0, now=now)
        self._last_limit_key = key

    # ---------------- từ camera ----------------
    def _pre_announced(self, mapped, lat: float, lon: float, now: float) -> bool:
        if not mapped:
            return False
        t, code, value = mapped
        for ts, pt, pcode, pval, plat, plon in self._recent_announced:
            if now - ts > 120 or pt != t:
                continue
            if t == "speed_limit" and pval != value:
                continue
            if t not in ("speed_limit",) and pcode and code and pcode != code:
                continue
            if haversine_m(lat, lon, plat, plon) <= 150:
                return True
        return False

    def on_camera_sign(self, info, box=None, frame_wh=None, now: float | None = None,
                       seen_ts: float | None = None) -> dict:
        """Gọi từ luồng thị giác khi một biển vừa được xác nhận qua nhiều khung.

        seen_ts: thời điểm (time.monotonic) chụp khung hình có biển, để học đúng vị trí trên máy chậm."""
        lag = 0.0 if seen_ts is None else time.monotonic() - seen_ts
        now = time.monotonic() if now is None else now
        fix = self.gps.latest()
        mapped = sign_to_point(info)
        res = {"mapped": mapped, "learned": None, "spoken": True}
        if mapped:
            t, code, value = mapped
            if t == "speed_limit":
                self.resolver.on_speed_sign(value, source="camera", code=code)
            elif t == "speed_end":
                self.resolver.on_speed_end(source="camera")
            elif t == "residential_start":
                self.resolver.on_zone(True, source="camera")
            elif t == "residential_end":
                self.resolver.on_zone(False, source="camera")
        with self._lock:
            pre = fix.valid and self._pre_announced(mapped, fix.lat, fix.lon, now)
            heading = self._heading if self._heading is not None else fix.heading
        res["spoken"] = not pre
        self.alerts.on_sign(info, self.full_cfg["models"]["signs"].get("speak_unknown", False), speak=not pre, now=now)
        if mapped and self.lcfg.get("enabled", True):
            res["learned"] = self._learn(mapped, info, fix, heading, box, frame_wh, lag)
        return res

    def _learn(self, mapped, info, fix, heading, box, frame_wh, lag_s: float = 0.0):
        lc = self.lcfg
        if not fix.valid or heading is None or fix.speed_kmh < lc.get("min_speed_kmh", 5.0):
            return None
        if fix.hdop is not None and fix.hdop > lc.get("max_hdop", 5.0):
            return None
        with self._lock:
            last = self._learn_last.get(mapped)
            if last is not None and self.odo - last < lc.get("same_pass_m", 150.0):
                return None                  # cùng một lần đi qua (biển bị che rồi hiện lại)
            self._learn_last[mapped] = self.odo
        hfov, vfov = fov_of(self.cam_cfg)   # góc nhìn thật của cảm biến (sai góc -> sai vị trí biển)
        car_lat, car_lon = position_at_capture(fix.lat, fix.lon, heading, fix.speed_kmh, lag_s)
        lat, lon = estimate_sign_position(car_lat, car_lon, heading, box, frame_wh, hfov, vfov,
                                          lc.get("sign_size_m", 0.7))
        t, code, value = mapped
        p, status = self.db.learn(t, lat, lon, heading, value=value, code=code, name=info.name,
                                  radius_m=lc.get("merge_radius_m", 30.0),
                                  heading_tol_deg=lc.get("heading_tol_deg", 45.0))
        ev = {"id": p.id, "label": p.label, "value": p.value, "status": status, "confirmations": p.confirmations,
              "confidence": p.confidence, "ts": time.time()}
        with self._lock:
            self.learned.appendleft(ev)
            self._db_total_at = 0.0
        log.info("Tự học: %s #%s (%s, %d lần)", p.label, p.id, status, p.confirmations)
        return ev

    # ---------------- thao tác từ dashboard ----------------
    def add_here(self, type: str = "speed_camera", value: int | None = None, name: str | None = None) -> AlertPoint:
        if type not in POINT_TYPES:
            raise ValueError(f"Loại điểm không hợp lệ: {type}")
        fix = self.gps.latest()
        if not fix.valid:
            raise RuntimeError("Chưa có tín hiệu GPS")
        heading = fix.heading if fix.speed_kmh >= self.cfg["min_heading_speed_kmh"] else self._heading
        p = self.db.add(AlertPoint(type=type, lat=fix.lat, lon=fix.lon, heading=heading, value=value, name=name,
                                   source="manual"), dedupe_m=0)
        self._db_total_at = 0.0
        self.alerts.notify(f"added:{p.id}", f"Đã lưu {lower_first(POINT_TYPES[type])}", level="info", priority=4,
                           cooldown_s=0, ttl_s=5.0)
        return p

    def delete_point(self, pid: int) -> bool:
        with self._lock:
            self.tracked.pop(pid, None)
            self._db_total_at = 0.0
        return self.db.delete(pid)

    # ---------------- trạng thái cho web ----------------
    def _publish(self, fix, heading, now: float) -> None:
        limit = self.resolver.current()
        with self._lock:
            ahead = sorted((t for t in self.tracked.values() if t.along > 0), key=lambda t: t.dist)
            if now - self._db_total_at > 10 or self._db_total_at == 0.0:
                self._db_total, self._db_total_at = self.db.count(), max(now, 1e-6)
            self._snapshot = {
                "limit": limit.to_dict(),
                "overspeed": dict(self.alerts.overspeed),
                "ahead": [{"id": t.point.id, "type": t.point.type, "label": t.point.label, "code": t.point.code,
                           "value": t.point.value, "dist_m": round(t.dist), "source": t.point.source,
                           "confidence": t.point.confidence, "confirmations": t.point.confirmations,
                           "announced": t.announced} for t in ahead[:6]],
                "passed": list(self.passed)[:3],
                "learned": list(self.learned)[:3],
                "options": self.resolver.options(),
                "heading": None if heading is None else round(heading),
                "odo_m": round(self.odo),
                "db_total": self._db_total,
            }

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot
