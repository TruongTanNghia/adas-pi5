"""Xem/chỉnh giao diện trên PC – không cần camera, model, GPS hay loa.

Chạy engine cảnh báo THẬT trên tuyến demo (GPS giả lập + CSDL điểm mẫu trong RAM), video là ảnh giả.

    python tools/ui_preview.py                -> http://localhost:8001
    python tools/ui_preview.py --no-camera    -> giao diện chế độ chỉ GPS + CSDL
    (sửa React có hot-reload:  cd web && PI_HOST=http://localhost:8001 npm run dev)
"""
import argparse
import sys
import threading
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.alerts import AlertManager  # noqa: E402
from adas.config import load_config, resolve_path  # noqa: E402
from adas.gps import SimGps  # noqa: E402
from adas.navigation import Navigator  # noqa: E402
from adas.pointdb import PointDB  # noqa: E402
from adas.road_alerts import RoadAlertEngine  # noqa: E402
from adas.signs import SignCatalog  # noqa: E402
from adas.speed_limit import SpeedLimitResolver, SpeedRules  # noqa: E402
from adas.state import SharedState  # noqa: E402
from adas.web import AppContext, create_app  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-camera", action="store_true")
    ap.add_argument("--speed", type=float, default=45.0)
    ap.add_argument("--port", type=int, default=8001)
    a = ap.parse_args()

    cfg = load_config(ROOT / "config.yaml")
    cfg["road_alerts"]["remember_zone"] = False
    state = SharedState()
    gps = SimGps(tuple(cfg["gps"]["sim_start"]), a.speed).start()
    alerts = AlertManager(cfg["alerts"], None, cfg["risk"])
    nav = Navigator(dict(cfg["navigation"], routes_api_key=""), gps, alerts).start()
    gps.route_provider = nav.route_for_sim
    db = PointDB(":memory:")
    db.import_geojson(resolve_path(cfg["road_alerts"]["demo_points"]), default_source="demo")
    resolver = SpeedLimitResolver(cfg["speed_limit"], SpeedRules.load(resolve_path(cfg["speed_limit"]["rules"])))
    road = RoadAlertEngine(cfg, db, resolver, gps, alerts, SignCatalog(resolve_path(cfg["models"]["signs"]["catalog"])))
    road.start()
    threading.Timer(0.5, lambda: nav.set_destination("demo")).start()

    img = np.full((540, 960, 3), 55, np.uint8)
    cv2.putText(img, "UI PREVIEW - video gia", (250, 280), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (200, 200, 200), 3)
    state.set_jpeg(cv2.imencode(".jpg", img)[1].tobytes())
    state.set_vision({
        "fps": 12.4, "camera_fps": 30, "infer_ms": {"obj": 38.0, "sign": 61.0}, "level": 0, "light": "red",
        "sign_model": True, "hazards": [], "collision": False,
        "signs": [{"code": "W.224", "name": "Đường người đi bộ cắt ngang", "type": "warning", "value": None},
                  {"code": "P.102", "name": "Cấm đi ngược chiều", "type": "prohibitory", "value": None}],
    }, None)
    state.system.update({"camera": "không dùng" if a.no_camera else "picamera2 (giả)", "camera_on": not a.no_camera,
                         "voice": "none", "gps": "sim"})

    import uvicorn
    print(f"Mở http://localhost:{a.port}")
    uvicorn.run(create_app(AppContext(cfg, state, gps, nav, alerts, road=road)), host="0.0.0.0", port=a.port,
                log_level="warning")


if __name__ == "__main__":
    main()
