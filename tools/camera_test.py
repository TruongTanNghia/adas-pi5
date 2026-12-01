"""Kiểm tra camera:  python tools/camera_test.py [--source auto|picamera2|rpicam|usb]

Đo FPS thực tế và lưu ảnh camera_test.jpg (xem góc camera, độ nét, vùng làn).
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source")
    ap.add_argument("--seconds", type=float, default=5)
    a = ap.parse_args()
    cfg = load_config(ROOT / "config.yaml")
    src = open_source(cfg["camera"], a.source)
    print("Nguồn:", src.name)
    n, t0, frame = 0, time.time(), None
    while time.time() - t0 < a.seconds:
        ok, f, _ = src.read()
        if ok:
            frame, n = f, n + 1
    src.release()
    print(f"{n / a.seconds:.1f} FPS, khung {frame.shape[1]}x{frame.shape[0]}")
    H, W = frame.shape[:2]
    zone = np.array([(fx * W, fy * H) for fx, fy in cfg["risk"]["ego_zone"]], np.int32)
    cv2.polylines(frame, [zone], True, (0, 255, 255), 2)
    x1, y1, x2, y2 = cfg["models"]["signs"]["roi"]
    cv2.rectangle(frame, (int(x1 * W), int(y1 * H)), (int(x2 * W), int(y2 * H)), (255, 200, 0), 1)
    cv2.imwrite("camera_test.jpg", frame)
    print("Đã lưu camera_test.jpg (vàng = vùng làn phía trước, xanh = vùng tìm biển báo)")


if __name__ == "__main__":
    main()
