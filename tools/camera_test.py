"""Kiểm tra camera:  python tools/camera_test.py [--source auto|picamera2|rpicam|usb] [--seconds 5]

Đo FPS thực tế và lưu ảnh camera_test.jpg (xem góc camera, độ nét, vùng tìm biển báo).
Trước đó nên chạy:  rpicam-hello --list-cameras   (Module 2 = "imx219", Module 3 = "imx708")
Luôn in từng bước; mở camera bị treo hoặc không có khung hình thì tự dừng và báo rõ.
"""
import argparse
import logging
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import cv2
    import numpy as np
except ImportError as e:
    sys.exit(f"❌ Thiếu {e.name}. Pi OS 32-bit: sudo apt install -y python3-opencv  |  64-bit: ./install.sh")

from adas.camera import open_source  # noqa: E402
from adas.config import load_config  # noqa: E402
from adas.sensor import fov_of  # noqa: E402

HINT = """Gợi ý:
  - Tắt chương trình khác đang giữ camera (./run.sh đang chạy, dịch vụ tự khởi động):
      pkill -f adas.main ; systemctl --user stop adas
  - rpicam-hello -t 5000   -> phải thấy hình. Không thấy: tắt máy, cắm lại cáp CSI chặt hai đầu
    (Pi 4: cáp 15 chân, mặt tiếp xúc quay về phía cổng HDMI; Pi 5: cáp 22 chân).
  - Thử riêng từng cách đọc:  python tools/camera_test.py --source rpicam   |   --source picamera2
  - Webcam USB: python tools/camera_test.py --source usb"""

_stage = {"name": "khởi động", "t": time.time(), "limit": 25.0}


def _watchdog():
    while True:
        time.sleep(0.5)
        if time.time() - _stage["t"] > _stage["limit"]:
            print(f"\n❌ Treo ở bước: {_stage['name']} (quá {_stage['limit']:.0f} s).\n{HINT}", flush=True)
            os._exit(2)


def stage(name, limit):
    _stage.update(name=name, t=time.time(), limit=limit)
    print(f"… {name}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source")
    ap.add_argument("--seconds", type=float, default=5)
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)   # in ngay từng dòng (thoát bằng os._exit không mất chữ)
    logging.basicConfig(level=logging.INFO, format="   %(levelname).1s %(name)s: %(message)s")
    threading.Thread(target=_watchdog, daemon=True).start()

    cfg = load_config(ROOT / "config.yaml")
    print(f"Máy: {cfg['_board']} · cấu hình camera: {cfg['camera']['width']}x{cfg['camera']['height']}"
          f"@{cfg['camera']['fps']} · nguồn: {a.source or cfg['camera'].get('source', 'auto')}", flush=True)
    stage("mở camera", 25)
    try:
        src = open_source(cfg["camera"], a.source)
    except Exception as e:
        print(f"❌ Không mở được camera: {e}\n{HINT}", flush=True)
        os._exit(1)
    print("Nguồn:", src.name, flush=True)
    if src.sensor:
        print(f"Cảm biến: {src.sensor} · chế độ: {src.mode or 'mặc định libcamera'}")
    h, v = fov_of(cfg["camera"])
    print(f"Góc nhìn dùng để tính khoảng cách: {h:g}° x {v:g}°"
          + ("" if src.fov else "  (không dò được cảm biến – lấy theo config/mặc định)"), flush=True)

    stage("chờ khung hình đầu tiên", 8)
    ok, frame, _ = src.read()
    if not ok or frame is None:
        print(f"❌ Mở được camera ({src.name}) nhưng không nhận được khung hình.\n{HINT}", flush=True)
        src.release()
        os._exit(1)
    stage(f"đo FPS trong {a.seconds:g} s", a.seconds + 8)
    n, t0 = 1, time.time()
    while time.time() - t0 < a.seconds:
        ok, f, _ = src.read()
        if ok:
            frame, n = f, n + 1
    fps = n / (time.time() - t0)
    _stage["limit"] = 1e9
    src.release()
    print(f"✅ {fps:.1f} FPS, khung {frame.shape[1]}x{frame.shape[0]}")
    H, W = frame.shape[:2]
    if cfg["risk"].get("enabled"):
        zone = np.array([(fx * W, fy * H) for fx, fy in cfg["risk"]["ego_zone"]], np.int32)
        cv2.polylines(frame, [zone], True, (0, 255, 255), 2)
    x1, y1, x2, y2 = cfg["models"]["signs"]["roi"]
    cv2.rectangle(frame, (int(x1 * W), int(y1 * H)), (int(x2 * W), int(y2 * H)), (255, 200, 0), 2)
    out = ROOT / "camera_test.jpg"
    cv2.imwrite(str(out), frame)
    print(f"Đã lưu {out} (khung xanh = vùng tìm biển báo: biển bên lề phải phải nằm trong khung này)")
    os._exit(0)


if __name__ == "__main__":
    main()
