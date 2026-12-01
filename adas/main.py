"""Điểm khởi chạy:  python -m adas.main [tuỳ chọn]

Ví dụ:
  python -m adas.main                          # chạy thật trên xe (camera + GPS theo config.yaml)
  python -m adas.main --source dashcam.mp4 --gps sim --demo-route
  python -m adas.main --no-web --window        # chỉ cửa sổ OpenCV, không có web
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time

from .alerts import PREWARM, AlertManager
from .camera import LatestFrameCamera, open_source
from .config import load_config
from .gps import make_gps
from .navigation import Navigator
from .state import SharedState
from .tts import Speaker
from .vision import VisionPipeline
from .web import AppContext, create_app

log = logging.getLogger("adas")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Thiết bị hỗ trợ tài xế – Raspberry Pi 5")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--source", help="auto | picamera2 | rpicam | usb | 0 | đường dẫn video")
    p.add_argument("--gps", choices=["serial", "sim", "none"], help="ghi đè gps.source")
    p.add_argument("--demo-route", action="store_true", help="nạp sẵn tuyến demo (không cần API key)")
    p.add_argument("--no-web", action="store_true")
    p.add_argument("--window", action="store_true", help="hiện cửa sổ OpenCV")
    p.add_argument("--no-voice", action="store_true")
    p.add_argument("--record", help="ghi video đã chú thích ra file .mp4")
    p.add_argument("--offline", action="store_true", help="video file: xử lý từng khung, không theo thời gian thực")
    p.add_argument("--max-frames", type=int, help="dừng sau N khung (dùng để test)")
    p.add_argument("--port", type=int)
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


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
    speaker.prewarm(PREWARM)
    alerts = AlertManager(cfg["alerts"], speaker, cfg["risk"])

    gps = make_gps(cfg["gps"], args.gps).start()
    nav = Navigator(cfg["navigation"], gps, alerts).start()
    if getattr(gps, "source", "") == "sim":
        gps.route_provider = nav.route_for_sim

    source = open_source(cfg["camera"], args.source)
    camera = LatestFrameCamera(source)
    state.system.update({"camera": source.name, "gps": gps.source, "voice": speaker.engine_name})

    vision = VisionPipeline(cfg, camera, gps, alerts, state, show_window=args.window,
                            record_path=args.record, max_frames=args.max_frames)
    vision.start()

    if args.demo_route:
        threading.Timer(1.0, lambda: nav.set_destination("demo")).start()

    def shutdown(*_):
        log.info("Đang tắt…")
        vision.stop()
        nav.stop()
        gps.stop()
        camera.stop()
        speaker.stop()

    if cfg["web"].get("enabled", True):
        import uvicorn

        app = create_app(AppContext(cfg, state, gps, nav, alerts, speaker))
        log.info("Giao diện: http://localhost:%d", cfg["web"]["port"])
        try:
            uvicorn.run(app, host=cfg["web"]["host"], port=int(cfg["web"]["port"]), log_level="warning")
        finally:
            shutdown()
    else:
        signal.signal(signal.SIGINT, lambda *_: vision.stop())
        signal.signal(signal.SIGTERM, lambda *_: vision.stop())
        while vision.is_alive():
            time.sleep(0.2)
        shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
