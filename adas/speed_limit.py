"""SpeedLimitResolver – xác định giới hạn tốc độ hiện hành và NGUỒN của nó.

Thứ tự ưu tiên:
  1. Biển P.127 camera vừa xác nhận                      (source = "camera")
  2. Điểm biển tốc độ trong CSDL xe vừa đi qua           (source = "db")
     – đã lọc theo vị trí + hướng đi ở RoadAlertEngine
  3. Tốc độ mặc định theo Thông tư 38/2024/TT-BGTVT      (source = "default")
     – trong/ngoài khu đông dân cư (biển R.420/R.421), loại xe, loại đường

Giới hạn từ (1)/(2) được giữ cho tới khi:
  - gặp biển tốc độ mới, hoặc biển hết hạn chế (DP.127 / DP.135);
  - đổi khu đông dân cư (R.420 / R.421) – chế độ tốc độ thay đổi;
  - xe rẽ sang đường khác (hướng đi đổi >= turn_reset_deg trong turn_window_m mét);
  - đi quá max_hold_m kể từ vị trí biển.
Điểm CSDL đi qua SAU biển camera hơn camera_fresh_m mét được coi là biển mới hơn -> thay thế
biển camera. Trong phạm vi camera_fresh_m, biển camera thắng (hai nguồn cùng mô tả một cột biển).
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import yaml

from .geo import angle_diff

ROAD_LABEL = {"divided": "đường đôi", "undivided": "đường hai chiều"}
VEHICLE_LABEL = {"car": "ô tô", "heavy": "ô tô tải/khách lớn", "motorbike": "xe máy",
                 "trailer": "ô tô kéo rơ moóc", "moped": "xe gắn máy"}
ORIGIN_LABEL = {"camera": "camera tự học", "manual": "nhập tay", "osm": "OpenStreetMap",
                "import": "nhập file", "demo": "dữ liệu mẫu"}

# Dùng khi không đọc được data/speed_rules_vn.yaml
FALLBACK_RULES = {
    "source": "Thông tư 38/2024/TT-BGTVT", "source_short": "TT 38/2024",
    "residential": {"divided": 60, "undivided": 50},
    "outside": {"car": {"divided": 90, "undivided": 80}, "heavy": {"divided": 80, "undivided": 70},
                "motorbike": {"divided": 70, "undivided": 60}, "trailer": {"divided": 60, "undivided": 50}},
    "fixed": {"moped": 40},
}


class SpeedRules:
    """Bảng tốc độ mặc định (data/speed_rules_vn.yaml)."""

    def __init__(self, data: dict | None = None):
        self.data = data or FALLBACK_RULES
        self.source = self.data.get("source", "")
        self.source_short = self.data.get("source_short", self.source)

    @classmethod
    def load(cls, path: str | Path | None) -> "SpeedRules":
        if path and Path(path).exists():
            with open(path, "r", encoding="utf-8") as f:
                return cls(yaml.safe_load(f) or FALLBACK_RULES)
        return cls(FALLBACK_RULES)

    def cap(self, vehicle: str) -> int | None:
        """Tốc độ trần cố định theo loại xe (xe gắn máy: 40) – áp dụng cả khi biển cho phép cao hơn."""
        return (self.data.get("fixed") or {}).get(vehicle)

    def default(self, vehicle: str, road_type: str, residential: bool) -> int:
        cap = self.cap(vehicle)
        if cap:
            return int(cap)
        road = road_type if road_type in ("divided", "undivided") else "undivided"
        if residential:
            return int(self.data["residential"][road])
        table = self.data["outside"].get(vehicle) or self.data["outside"]["car"]
        return int(table[road])

    def describe(self, vehicle: str, road_type: str, residential: bool) -> str:
        if self.cap(vehicle):
            return f"{VEHICLE_LABEL.get(vehicle, vehicle).capitalize()} – tối đa mọi nơi"
        zone = "Trong khu đông dân cư" if residential else "Ngoài khu đông dân cư"
        return f"{zone} · {ROAD_LABEL.get(road_type, road_type)} · {VEHICLE_LABEL.get(vehicle, vehicle)}"


@dataclass
class _Held:
    value: int
    odo: float
    source: str                 # camera | db
    origin: str = "camera"      # nguồn của điểm CSDL: camera | manual | osm | import | demo
    point_id: int | None = None
    code: str = "P.127"
    confirmations: int = 1


@dataclass
class SpeedLimit:
    value: int
    source: str                 # camera | db | default
    label: str                  # dòng chính hiển thị dưới vòng giới hạn
    detail: str                 # dòng phụ
    held_m: float | None = None
    point_id: int | None = None
    residential: bool = True

    def to_dict(self) -> dict:
        return {"value": self.value, "source": self.source, "label": self.label, "detail": self.detail,
                "held_m": None if self.held_m is None else round(self.held_m),
                "point_id": self.point_id, "residential": self.residential}


class TurnDetector:
    """Phát hiện xe rẽ sang đường khác: hướng đi đổi >= angle_deg trong vòng window_m mét."""

    def __init__(self, angle_deg: float = 60.0, window_m: float = 50.0, min_span_m: float = 12.0,
                 min_speed_kmh: float = 8.0):
        self.angle, self.window, self.min_span, self.min_speed = angle_deg, window_m, min_span_m, min_speed_kmh
        self.hist: deque = deque()

    def update(self, odo: float, heading: float | None, speed_kmh: float | None) -> bool:
        if heading is None or speed_kmh is None or speed_kmh < self.min_speed:
            return False
        self.hist.append((odo, heading))
        while self.hist and odo - self.hist[0][0] > self.window:
            self.hist.popleft()
        for o, h in self.hist:
            if odo - o < self.min_span:
                break
            if abs(angle_diff(heading, h)) >= self.angle:
                self.hist.clear()
                self.hist.append((odo, heading))
                return True
        return False


class SpeedLimitResolver:
    def __init__(self, cfg: dict, rules: SpeedRules | None = None):
        self.cfg = cfg
        self.rules = rules or SpeedRules()
        self.vehicle = cfg.get("vehicle", "car")
        self.road_type = cfg.get("road_type", "undivided")
        self.residential = bool(cfg.get("start_in_residential", True))
        self.fresh_m = float(cfg.get("camera_fresh_m", 150.0))
        self.max_hold_m = float(cfg.get("max_hold_m", 3000.0))
        self.turns = TurnDetector(float(cfg.get("turn_reset_deg", 60.0)), float(cfg.get("turn_window_m", 50.0)))
        self.camera: _Held | None = None
        self.db: _Held | None = None
        self.odo = 0.0
        self.on_zone_change = None          # callback(residential: bool)
        self._lock = threading.RLock()

    # ---------------- cập nhật theo hành trình ----------------
    def update(self, odo: float, heading: float | None = None, speed_kmh: float | None = None) -> bool:
        """Gọi mỗi lần có fix GPS. Trả về True nếu vừa phát hiện rẽ (giới hạn biển bị bỏ)."""
        with self._lock:
            self.odo = odo
            turned = self.turns.update(odo, heading, speed_kmh)
            if turned:
                self.camera = self.db = None
            if self.camera and odo - self.camera.odo > self.max_hold_m:
                self.camera = None
            if self.db and odo - self.db.odo > self.max_hold_m:
                self.db = None
            return turned

    def _camera_fresh(self, odo: float) -> bool:
        return self.camera is not None and odo - self.camera.odo <= self.fresh_m

    # ---------------- sự kiện biển báo ----------------
    def on_speed_sign(self, value: int, source: str = "camera", origin: str | None = None,
                      point_id: int | None = None, code: str = "P.127", confirmations: int = 1,
                      odo: float | None = None) -> bool:
        """Biển tốc độ: camera vừa xác nhận (source='camera') hoặc xe vừa đi qua điểm CSDL (source='db').

        Trả về True nếu giới hạn hiện hành thay đổi theo biển này.
        """
        with self._lock:
            odo = self.odo if odo is None else odo
            held = _Held(int(value), odo, source, origin or source, point_id, code, confirmations)
            if source == "camera":
                self.camera = held
                return True
            if self._camera_fresh(odo):
                self.db = held              # dự phòng, biển camera vẫn được ưu tiên
                return False
            self.camera = None              # điểm CSDL nằm sau biển camera -> biển mới hơn
            self.db = held
            return True

    def on_speed_end(self, source: str = "camera", odo: float | None = None) -> bool:
        """Biển hết hạn chế tốc độ (DP.127) / hết mọi lệnh cấm (DP.135) -> về tốc độ mặc định."""
        with self._lock:
            odo = self.odo if odo is None else odo
            if source == "db" and self._camera_fresh(odo):
                return False
            changed = self.camera is not None or self.db is not None
            self.camera = self.db = None
            return changed

    def on_zone(self, residential: bool, source: str = "camera", odo: float | None = None) -> bool:
        """R.420 (bắt đầu khu đông dân cư) / R.421 (hết khu đông dân cư)."""
        with self._lock:
            odo = self.odo if odo is None else odo
            if residential == self.residential:
                return False
            self.residential = residential
            # chế độ tốc độ đổi -> bỏ giới hạn biển cũ, giữ biển vừa thấy cùng cột (cách < camera_fresh_m)
            if self.camera and odo - self.camera.odo > self.fresh_m:
                self.camera = None
            if self.db and odo - self.db.odo > self.fresh_m:
                self.db = None
            cb = self.on_zone_change
        if cb:
            cb(residential)
        return True

    def set_options(self, vehicle: str | None = None, road_type: str | None = None,
                    residential: bool | None = None) -> None:
        with self._lock:
            if vehicle:
                self.vehicle = vehicle
            if road_type:
                self.road_type = road_type
        if residential is not None:
            self.on_zone(bool(residential), source="manual")

    # ---------------- kết quả ----------------
    def current(self) -> SpeedLimit:
        with self._lock:
            cap = self.rules.cap(self.vehicle)
            held = self.camera or self.db
            if held is not None:
                value = min(held.value, cap) if cap else held.value
                ago = max(0.0, self.odo - held.odo)
                if held.source == "camera":
                    label = f"Biển {held.code} · camera"
                    detail = f"Nhận diện cách đây {int(round(ago))} m"
                else:
                    label = f"CSDL · {ORIGIN_LABEL.get(held.origin, held.origin)}"
                    detail = f"Điểm #{held.point_id} · đi qua {int(round(ago))} m trước"
                    if held.origin == "camera" and held.confirmations > 1:
                        detail += f" · thấy {held.confirmations} lần"
                if cap and held.value > cap:
                    detail += f" · {VEHICLE_LABEL.get(self.vehicle)} tối đa {cap}"
                return SpeedLimit(value, held.source, label, detail, ago, held.point_id, self.residential)
            value = self.rules.default(self.vehicle, self.road_type, self.residential)
            return SpeedLimit(value, "default", f"Mặc định {self.rules.source_short}",
                              self.rules.describe(self.vehicle, self.road_type, self.residential),
                              None, None, self.residential)

    def options(self) -> dict:
        with self._lock:
            return {"vehicle": self.vehicle, "road_type": self.road_type, "residential": self.residential}
