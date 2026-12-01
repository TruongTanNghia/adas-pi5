"""Xem/chỉnh giao diện trên PC với dữ liệu giả (không cần camera, model, GPS).

    python tools/ui_preview.py            -> mở http://localhost:8001
    (kết hợp: cd web && PI_HOST=http://localhost:8001 npm run dev  để sửa React có hot-reload)
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.alerts import AlertManager  # noqa: E402
from adas.config import load_config  # noqa: E402
from adas.gps import GpsFix  # noqa: E402
from adas.navigation import Navigator  # noqa: E402
from adas.state import SharedState  # noqa: E402
from adas.web import AppContext, create_app  # noqa: E402


class MockGps:
    source = "sim"

    def __init__(self):
        self.speed_target, self.paused = 62.0, False

    def set_speed(self, v):
        self.speed_target = v

    def latest(self):
        return GpsFix(lat=10.7780, lon=106.7010, speed_kmh=self.speed_target, heading=225, sats=11,
                      valid=True, ts=time.monotonic(), source="sim")

    def speed_kmh(self):
        return self.speed_target


def main():
    cfg = load_config(ROOT / "config.yaml")
    state, gps = SharedState(), MockGps()
    alerts = AlertManager(cfg["alerts"], None, cfg["risk"])
    nav = Navigator(cfg["navigation"], gps, alerts)
    nav.set_destination("demo")
    for i in range(4):
        nav.tick(GpsFix(lat=10.7790 - i * 0.0003, lon=106.7000 + i * 0.0003, speed_kmh=40, valid=True,
                        ts=time.monotonic()))
    for t, lvl in [("Chú ý, có xe máy phía trước", "warn"), ("Tốc độ tối đa năm mươi ki lô mét trên giờ", "sign"),
                   ("Bạn đang chạy quá tốc độ. Tốc độ tối đa năm mươi ki lô mét trên giờ", "warn")]:
        alerts.notify(t, t, level=lvl, speak=False, cooldown_s=0)
    img = np.full((540, 960, 3), 60, np.uint8)
    cv2.putText(img, "UI PREVIEW", (330, 280), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (200, 200, 200), 3)
    state.set_jpeg(cv2.imencode(".jpg", img)[1].tobytes())
    state.set_vision({
        "fps": 12.4, "camera_fps": 30, "infer_ms": {"obj": 38.0, "sign": 61.0}, "level": 2, "light": "red",
        "sign_model": True,
        "hazards": [{"id": 3, "label": "motorcycle", "label_vi": "Xe máy", "group": "two_wheeler", "dist": 9.5,
                     "ttc": 2.4, "in_path": True, "level": 2}],
        "signs": [
            {"code": "P.127", "name": "Tốc độ tối đa cho phép", "type": "speed_limit", "value": 50},
            {"code": "W.224", "name": "Đường người đi bộ cắt ngang", "type": "warning", "value": None},
            {"code": "P.102", "name": "Cấm đi ngược chiều", "type": "prohibitory", "value": None},
        ],
    }, 50)
    state.system.update({"camera": "picamera2", "voice": "piper"})

    import uvicorn
    uvicorn.run(create_app(AppContext(cfg, state, gps, nav, alerts)), host="0.0.0.0", port=8001, log_level="warning")


if __name__ == "__main__":
    main()
