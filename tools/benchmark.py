"""Đo tốc độ suy luận các model trên Pi (tự dùng model theo loại máy – Pi 4: bản 320).

    python tools/benchmark.py                 # ảnh ngẫu nhiên 1280x720
    python tools/benchmark.py --image xe.jpg --n 50
"""
import argparse
import statistics
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.config import load_config  # noqa: E402
from adas.detector import make_detector, resolve_model_path  # noqa: E402


def bench(name, det, img, n):
    for _ in range(3):
        det(img)
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        det(img)
        ts.append((time.perf_counter() - t0) * 1000)
    med = statistics.median(ts)
    print(f"{name:8s} {det.path}\n         imgsz={det.imgsz}  median {med:6.1f} ms  (~{1000 / med:4.1f} FPS)  p90 {sorted(ts)[int(.9 * n) - 1]:.1f} ms")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image")
    ap.add_argument("--n", type=int, default=30)
    a = ap.parse_args()
    cfg = load_config(ROOT / "config.yaml")
    print(f"Máy: {cfg['_board']}")
    img = cv2.imread(a.image) if a.image else np.random.randint(0, 255, (720, 1280, 3), np.uint8)
    o = cfg["models"]["objects"]
    bench("objects", make_detector(o["path"], o["imgsz"], o["conf"]), img, a.n)
    s = cfg["models"]["signs"]
    if resolve_model_path(s["path"]):
        H, W = img.shape[:2]
        x1, y1, x2, y2 = s["roi"]
        crop = img[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
        bench("signs", make_detector(s["path"], s["imgsz"], s["conf"]), crop, a.n)
    try:
        print("Nhiệt độ CPU:", int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000, "°C")
    except OSError:
        pass


if __name__ == "__main__":
    main()
