"""GPS: đọc NMEA từ module UART/USB (NEO-6M, NEO-M8N...) hoặc mô phỏng chạy theo tuyến."""
from __future__ import annotations

import logging
import math
import random
import threading
import time
from dataclasses import asdict, dataclass

from .geo import interpolate_along

log = logging.getLogger(__name__)


@dataclass
class GpsFix:
    lat: float = 0.0
    lon: float = 0.0
    speed_kmh: float = 0.0
    heading: float | None = None
    sats: int = 0
    hdop: float | None = None
    valid: bool = False
    ts: float = 0.0
    source: str = "none"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["age_s"] = round(time.monotonic() - self.ts, 1) if self.ts else None
        for k in ("lat", "lon"):
            d[k] = round(d[k], 6)
        d["speed_kmh"] = round(d["speed_kmh"], 1)
        return d


class BaseGps:
    source = "none"

    def __init__(self):
        self._lock = threading.Lock()
        self._fix = GpsFix(source=self.source)

    def latest(self) -> GpsFix:
        with self._lock:
            f = self._fix
            # quá 3 giây không cập nhật -> coi như mất fix
            if f.valid and time.monotonic() - f.ts > 3.0:
                return GpsFix(**{**asdict(f), "valid": False})
            return f

    def speed_kmh(self) -> float | None:
        f = self.latest()
        return f.speed_kmh if f.valid else None

    def start(self):
        return self

    def stop(self):
        pass


class NullGps(BaseGps):
    source = "none"


class SerialGps(BaseGps):
    """Đọc NMEA (RMC + GGA) qua pyserial. Tự kết nối lại khi rút cáp."""
    source = "serial"

    def __init__(self, port: str, baud: int = 9600):
        super().__init__()
        self.port, self.baud = port, baud
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="gps", daemon=True)
        self._speed_ema: float | None = None

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._running = False

    def _loop(self):
        import pynmea2
        import serial

        while self._running:
            try:
                with serial.Serial(self.port, self.baud, timeout=1) as ser:
                    log.info("GPS: mở %s @%d", self.port, self.baud)
                    while self._running:
                        line = ser.readline().decode("ascii", errors="ignore").strip()
                        if line.startswith("$"):
                            self.feed(line, pynmea2)
            except Exception as e:
                log.warning("GPS lỗi (%s) – thử lại sau 2s", e)
                time.sleep(2.0)

    def feed(self, line: str, pynmea2=None) -> None:
        """Xử lý một câu NMEA (tách riêng để test được)."""
        if pynmea2 is None:
            import pynmea2
        try:
            msg = pynmea2.parse(line)
        except Exception:
            return
        st = msg.sentence_type
        with self._lock:
            f = self._fix
            if st == "RMC":
                valid = getattr(msg, "status", "V") == "A"
                if valid and msg.latitude and msg.longitude:
                    spd = float(msg.spd_over_grnd or 0.0) * 1.852
                    self._speed_ema = spd if self._speed_ema is None else 0.6 * spd + 0.4 * self._speed_ema
                    heading = f.heading
                    if msg.true_course not in (None, "") and spd > 3.0:
                        heading = float(msg.true_course)
                    self._fix = GpsFix(lat=float(msg.latitude), lon=float(msg.longitude),
                                       speed_kmh=self._speed_ema, heading=heading, sats=f.sats,
                                       hdop=f.hdop, valid=True, ts=time.monotonic(), source=self.source)
                else:
                    self._fix = GpsFix(**{**asdict(f), "valid": False})
            elif st == "GGA":
                try:
                    f.sats = int(msg.num_sats or 0)
                    f.hdop = float(msg.horizontal_dil) if msg.horizontal_dil else None
                except (TypeError, ValueError):
                    pass


class SimGps(BaseGps):
    """GPS giả lập: đứng yên tại sim_start, hoặc chạy dọc tuyến đường đang dẫn đường."""
    source = "sim"

    def __init__(self, start: tuple[float, float], speed_kmh: float = 35.0, noise_m: float = 0.0,
                 hz: float = 5.0):
        super().__init__()
        self.pos = tuple(start)
        self.speed_target = float(speed_kmh)
        self.noise_m = noise_m
        self.hz = hz
        self.route_provider = None   # callable -> (version, points, cum) | None
        self._route_ver = None
        self._s = 0.0
        self._running = True
        self.paused = False
        self._thread = threading.Thread(target=self._loop, name="gps-sim", daemon=True)
        self._fix = GpsFix(lat=start[0], lon=start[1], valid=True, ts=time.monotonic(), sats=9,
                           source=self.source)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._running = False

    def set_speed(self, kmh: float):
        self.speed_target = max(0.0, float(kmh))

    def _loop(self):
        dt = 1.0 / self.hz
        heading = 0.0
        while self._running:
            time.sleep(dt)
            route = self.route_provider() if self.route_provider else None
            speed = 0.0 if self.paused else self.speed_target
            lat, lon = self.pos
            if route:
                ver, pts, cum = route
                if ver != self._route_ver:
                    self._route_ver, self._s = ver, 0.0
                if len(pts) >= 2:
                    self._s = min(cum[-1], self._s + speed / 3.6 * dt)
                    (lat, lon), heading = interpolate_along(pts, cum, self._s)
                    if self._s >= cum[-1]:
                        speed = 0.0
            if self.noise_m > 0:
                lat += random.gauss(0, self.noise_m) / 111_320.0
                lon += random.gauss(0, self.noise_m) / (111_320.0 * math.cos(math.radians(lat)))
            self.pos = (lat, lon)
            with self._lock:
                self._fix = GpsFix(lat=lat, lon=lon, speed_kmh=speed, heading=heading, sats=9, hdop=0.9,
                                   valid=True, ts=time.monotonic(), source=self.source)


def make_gps(gps_cfg: dict, override: str | None = None) -> BaseGps:
    kind = override or gps_cfg.get("source", "serial")
    if kind == "sim":
        return SimGps(tuple(gps_cfg["sim_start"]), gps_cfg.get("sim_speed_kmh", 35.0),
                      gps_cfg.get("sim_noise_m", 0.0))
    if kind == "serial":
        return SerialGps(gps_cfg["port"], int(gps_cfg["baud"]))
    return NullGps()
