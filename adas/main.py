"""Điểm khởi chạy:  python -m adas.main [tuỳ chọn]

Ví dụ:
  python -m adas.main                          # chạy thật trên xe (camera + GPS theo config.yaml)
  python -m adas.main --source none --gps sim --demo-route   # chỉ GPS + CSDL điểm cảnh báo (không camera)
  python -m adas.main --source dashcam.mp4 --gps sim --demo-route
  python -m adas.main --no-web --window        # chỉ cửa sổ OpenCV, không có web
"""
from __future__ import annotations

import argparse
import importlib
import logging
import signal
import sys
import threading
import time

from .alerts import PREWARM, PREWARM_COLLISION, AlertManager
from .config import load_config, resolve_path
from .gps import make_gps
from .navigation import Navigator
from .pointdb import PointDB
from .road_alerts import RoadAlertEngine
from .signs import SignCatalog
from .speed_limit import SpeedLimitResolver, SpeedRules
from .state import SharedState
from .tts import Speaker
from .web import AppContext, create_app

log = logging.getLogger("adas")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Thiết bị cảnh báo giao thông – Raspberry Pi 4 / Pi 5")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--source", help="auto | picamera2 | rpicam | usb | 0 | đường dẫn video | none (không camera)")
    p.add_argument("--gps", choices=["serial", "sim", "none"], help="ghi đè gps.source")
    p.add_argument("--demo-route", action="store_true",
                   help="nạp sẵn tuyến demo + CSDL điểm cảnh báo mẫu (không cần API key)")
    p.add_argument("--db", help="đường dẫn CSDL điểm cảnh báo (mặc định road_alerts.db)")
    p.add_argument("--no-web", action="store_true")
    p.add_argument("--window", action="store_true", help="hiện cửa sổ OpenCV")
    p.add_argument("--no-voice", action="store_true")
    p.add_argument("--record", help="ghi video đã chú thích ra file .mp4")
    p.add_argument("--offline", action="store_true", help="video file: xử lý từng khung, không theo thời gian thực")
    p.add_argument("--max-frames", type=int, help="dừng sau N khung (dùng để test)")
    p.add_argument("--port", type=int)
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def open_point_db(cfg: dict, demo: bool = False, override: str | None = None) -> PointDB:
    """CSDL thật (data/points.db) hoặc CSDL demo riêng, nạp điểm mẫu dọc tuyến demo."""
    rc = cfg["road_alerts"]
    if override:
        return PointDB(resolve_path(override))
    if not demo:
        return PointDB(resolve_path(rc["db"]))
    db = PointDB(resolve_path(rc["demo_db"]))
    seed = resolve_path(rc.get("demo_points"))
    if seed and seed.exists():
        res = db.import_geojson(seed, default_source="demo")
        log.info("CSDL demo %s: +%d điểm mẫu, cập nhật %d", db.path, res["added"], res["updated"])
    return db


class CameraManager:
    """Mở camera + luồng thị giác. Lỗi thì ghi lý do lên giao diện (system.camera_error) và – với camera
    thật – tự thử lại mỗi retry_s giây: camera đang bị chương trình khác giữ, vừa cắm lại cáp, hay vừa
    cài OpenCV đều tự lên hình mà không cần chạy lại ./run.sh."""

    LIVE = ("auto", "picamera2", "rpicam", "usb")

    def __init__(self, cfg, args, gps, alerts, state, road, retry_s: float = 5.0):
        self.cfg, self.args, self.gps, self.alerts, self.state, self.road = cfg, args, gps, alerts, state, road
        self.src = str(args.source or cfg["camera"].get("source", "auto"))
        self.live = self.src.lower() in self.LIVE or self.src.isdigit()
        self.retry_s = retry_s
        self.camera = self.vision = None
        self._stop = threading.Event()
        self._last_err = None

    def start(self):
        if self.src.lower() == "none":
            self.state.system.update({"camera": "không dùng", "camera_on": False, "camera_error": None})
            return
        if not self._try() and self.live:
            log.info("Sẽ tự thử mở lại camera mỗi %.0f s", self.retry_s)
            threading.Thread(target=self._retry_loop, name="camera-retry", daemon=True).start()

    def _try(self) -> bool:
        camera = None
        try:
            importlib.invalidate_caches()        # vừa cài OpenCV (apt) trong lúc chương trình đang chạy
            from .camera import LatestFrameCamera, open_source
            from .vision import VisionPipeline

            source = open_source(self.cfg["camera"], self.args.source)
            camera = LatestFrameCamera(source)
            vision = VisionPipeline(self.cfg, camera, self.gps, self.alerts, self.state,
                                    show_window=self.args.window, record_path=self.args.record,
                                    max_frames=self.args.max_frames, road=self.road)
            vision.start()
        except Exception as e:
            if camera is not None:
                camera.stop()
            err = f"{type(e).__name__}: {e}" if isinstance(e, ImportError) else str(e)
            if err != self._last_err:          # không lặp log mỗi lần thử lại
                log.error("Không chạy được camera/thị giác (%s) – tiếp tục ở chế độ chỉ GPS + CSDL điểm cảnh báo",
                          err)
                self._last_err = err
            self.state.system.update({"camera": "lỗi", "camera_on": False, "camera_error": err})
            return False
        self.camera, self.vision = camera, vision
        self.state.system.update({"camera": source.name, "camera_on": True, "camera_error": None})
        if self._last_err:
            log.info("Đã mở được camera (%s) sau khi thử lại", source.name)
        return True

    def _retry_loop(self):
        while not self._stop.wait(self.retry_s):
            if self._try():
                return

    def stop(self):
        self._stop.set()
        if self.vision:
            self.vision.stop()
        if self.camera:
            self.camera.stop()


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s", datefmt="%H:%M:%S")
    cfg = load_config(args.config)
    if args.no_voice:
        cfg["voice"]["engine"] = "none"
    if args.offline:
        cfg["camera"]["file_realtime"] = False
        cfg["camera"]["loop_file"] = False
    if args.no_web:
        cfg["web"]["enabled"] = False
    if args.port:
        cfg["web"]["port"] = args.port

    state = SharedState()
    speaker = Speaker(cfg["voice"])
    speaker.start()
    speaker.prewarm(PREWARM + (PREWARM_COLLISION if cfg["risk"].get("enabled") else []))
    alerts = AlertManager(cfg["alerts"], speaker, cfg["risk"])

    gps = make_gps(cfg["gps"], args.gps).start()
    nav = Navigator(cfg["navigation"], gps, alerts).start()
    if getattr(gps, "source", "") == "sim":
        gps.route_provider = nav.route_for_sim
        if nav.last_pos and not args.demo_route:   # thử trong nhà: xe giả lập đứng ở chỗ GPS thật bắt được lần cuối
            gps.move_to(*nav.last_pos)
            log.info("GPS giả lập bắt đầu tại vị trí GPS thật cuối cùng %.5f, %.5f", *nav.last_pos)

    # ---- cảnh báo giao thông: CSDL điểm + giới hạn tốc độ (chạy cả khi không có camera) ----
    db = open_point_db(cfg, args.demo_route, args.db)
    scfg = cfg["speed_limit"]
    resolver = SpeedLimitResolver(scfg, SpeedRules.load(resolve_path(scfg.get("rules"))))
    catalog = SignCatalog(resolve_path(cfg["models"]["signs"]["catalog"]))
    if getattr(gps, "source", "") == "sim" and not args.demo_route and not args.db:
        # GPS giả lập: vị trí xe là giả -> không ghi biển camera thấy vào CSDL thật (thử trong nhà làm bẩn dữ liệu).
        # Muốn thử tự học: --demo-route (CSDL demo riêng)
        cfg["road_alerts"].setdefault("learn", {})["enabled"] = False
        log.info("GPS giả lập: tắt tự học biển vào CSDL thật %s", db.path)
    road = RoadAlertEngine(cfg, db, resolver, gps, alerts, catalog)
    road.start()
    log.info("CSDL điểm cảnh báo: %s (%d điểm)", db.path, db.count())

    # ---- camera + thị giác (tuỳ chọn; lỗi thì tự thử lại) ----
    cams = CameraManager(cfg, args, gps, alerts, state, road)
    cams.start()
    state.system.update({"gps": gps.source, "voice": speaker.engine_name})
    alerts.notify("ready", "Hệ thống cảnh báo giao thông đã sẵn sàng", priority=5, cooldown_s=0, ttl_s=10)

    ctx = AppContext(cfg, state, gps, nav, alerts, speaker, road=road)
    if args.demo_route:
        # không chạy tuyến demo nếu giao diện đang ở tab Camera (tab đó dừng mô phỏng)
        threading.Timer(1.0, lambda: ctx.view != "camera" and nav.set_destination("demo")).start()

    stop_evt = threading.Event()

    def shutdown(*_):
        log.info("Đang tắt…")
        cams.stop()
        road.stop()
        nav.stop()
        gps.stop()
        speaker.stop()
        road.join(timeout=1.0)
        db.close()

    if cfg["web"].get("enabled", True):
        import uvicorn

        app = create_app(ctx)
        log.info("Giao diện: http://localhost:%d", cfg["web"]["port"])
        try:
            uvicorn.run(app, host=cfg["web"]["host"], port=int(cfg["web"]["port"]), log_level="warning")
        finally:
            shutdown()
    else:
        def on_signal(*_):
            stop_evt.set()
            if cams.vision:
                cams.vision.stop()

        signal.signal(signal.SIGINT, on_signal)
        signal.signal(signal.SIGTERM, on_signal)
        while not stop_evt.is_set() and (cams.vision is None or cams.vision.is_alive()):
            time.sleep(0.2)
        shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
