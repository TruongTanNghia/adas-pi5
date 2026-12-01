"""Trạng thái dùng chung giữa các luồng (thị giác, GPS, dẫn đường, web)."""
from __future__ import annotations

import os
import threading
import time


def cpu_temp_c() -> float | None:
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip()) / 1000.0, 1)
    except Exception:
        return None


class SharedState:
    def __init__(self):
        self._lock = threading.Lock()
        self._jpeg: bytes | None = None
        self._jpeg_seq = 0
        self.vision: dict = {"fps": 0.0, "infer_ms": {}, "level": 0, "hazards": [], "signs": [], "light": None}
        self.speed_limit: int | None = None
        self.system: dict = {}
        self.started = time.time()

    def set_jpeg(self, data: bytes) -> None:
        with self._lock:
            self._jpeg = data
            self._jpeg_seq += 1

    def get_jpeg(self) -> tuple[int, bytes | None]:
        with self._lock:
            return self._jpeg_seq, self._jpeg

    def set_vision(self, vision: dict, speed_limit: int | None) -> None:
        with self._lock:
            self.vision = vision
            self.speed_limit = speed_limit

    def get_vision(self) -> tuple[dict, int | None]:
        with self._lock:
            return self.vision, self.speed_limit

    def system_stats(self) -> dict:
        try:
            load = os.getloadavg()[0]
        except (OSError, AttributeError):    # Windows không có getloadavg
            load = None
        return {**self.system, "cpu_temp": cpu_temp_c(), "load": load,
                "uptime_s": round(time.time() - self.started)}
