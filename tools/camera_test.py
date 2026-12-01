"""Kiểm tra camera:  python tools/camera_test.py [--source auto|picamera2|rpicam|usb] [--seconds 5]

Đo FPS thực tế và lưu ảnh camera_test.jpg (xem góc camera, độ nét, vùng tìm biển báo).
Trước đó nên chạy:  rpicam-hello --list-cameras   (Module 2 = "imx219", Module 3 = "imx708")
"""
import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.camera import open_source  # noqa: E402
from adas.config import load_config  # noqa: E402
from adas.sensor import fov_of  # noqa: E402

HINT = """Gợi ý:
  - rpicam-hello --list-cameras  -> không thấy camera: kiểm tra cáp CSI (Pi 4: cáp 15 chân, mặt tiếp xúc
    quay về phía cổng HDMI; Pi 5: cáp 22 chân), cắm chặt cả hai đầu, tắt máy trước khi cắm.
  - Thấy camera nhưng không có khung hình: tắt chương trình khác đang dùng camera (./run.sh, systemd adas):
    systemctl --user stop adas
  - Webcam USB: python tools/camera_test.py --source usb"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source")
    ap.add_argument("--seconds", type=float, default=5)
    a = ap.parse_args()
    cfg = load_config(ROOT / "config.yaml")
    print(f"Máy: {cfg['_board']} · cấu hình camera: {cfg['camera']['width']}x{cfg['camera']['height']}"
          f"@{cfg['camera']['fps']}")
    try:
        src = open_source(cfg["camera"], a.source)
    except Exception as e:
        sys.exit(f"❌ Không mở được camera: {e}\n{HINT}")
    print("Nguồn:", src.name)
    if src.sensor:
        print(f"Cảm biến: {src.sensor} · chế độ: {src.mode or 'mặc định libcamera'}")
    h, v = fov_of(cfg["camera"])
    print(f"Góc nhìn dùng để tính khoảng cách: {h:g}° x {v:g}°"
          + ("" if src.fov else "  (không dò được cảm biến – lấy theo config/mặc định)"))
    n, t0, frame = 0, time.time(), None
    while time.time() - t0 < a.seconds:
        ok, f, _ = src.read()
        if ok:
            frame, n = f, n + 1
        elif time.time() - t0 > 3 and frame is None:
            break
    src.release()
    if frame is None:
        sys.exit(f"❌ Mở được camera ({src.name}) nhưng không nhận được khung hình nào.\n{HINT}")
    print(f"✅ {n / a.seconds:.1f} FPS, khung {frame.shape[1]}x{frame.shape[0]}")
    H, W = frame.shape[:2]
    if cfg["risk"].get("enabled"):
        zone = np.array([(fx * W, fy * H) for fx, fy in cfg["risk"]["ego_zone"]], np.int32)
        cv2.polylines(frame, [zone], True, (0, 255, 255), 2)
    x1, y1, x2, y2 = cfg["models"]["signs"]["roi"]
    cv2.rectangle(frame, (int(x1 * W), int(y1 * H)), (int(x2 * W), int(y2 * H)), (255, 200, 0), 2)
    out = ROOT / "camera_test.jpg"
    cv2.imwrite(str(out), frame)
    print(f"Đã lưu {out} (khung xanh = vùng tìm biển báo: biển bên lề phải phải nằm trong khung này)")


if __name__ == "__main__":
    main()
