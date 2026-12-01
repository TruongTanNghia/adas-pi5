"""Hiệu chỉnh khoảng cách: nhờ một người đứng thẳng trước camera ở khoảng cách đo bằng thước.

    python tools/calibrate_distance.py --real 10            # chụp từ camera
    python tools/calibrate_distance.py --real 10 --image anh.jpg

In ra distance_scale cần ghi vào config.yaml (risk.distance_scale).
Lặp lại ở 5 m / 10 m / 20 m rồi lấy trung bình cho chính xác.
Ảnh kết quả lưu ở calib.jpg – kiểm tra luôn vùng làn (ego_zone) có khớp làn xe không.
"""
import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.camera import open_source  # noqa: E402
from adas.config import load_config  # noqa: E402
from adas.detector import YoloDetector  # noqa: E402
from adas.risk import estimate_distance, focal_px  # noqa: E402
from adas.sensor import fov_of  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", type=float, required=True, help="khoảng cách thật (m) từ camera tới người")
    ap.add_argument("--height", type=float, default=None, help="chiều cao người (m), mặc định theo config")
    ap.add_argument("--image")
    a = ap.parse_args()
    cfg = load_config(ROOT / "config.yaml")
    if a.image:
        img = cv2.imread(a.image)
    else:
        src = open_source(cfg["camera"])
        for _ in range(10):
            ok, img, _ = src.read()
        src.release()
    H, W = img.shape[:2]
    o = cfg["models"]["objects"]
    det = YoloDetector(o["path"], o["imgsz"], 0.4)
    people = [d for d in det(img) if d.label == "person"]
    if not people:
        print("Không thấy người trong ảnh")
        return
    p = max(people, key=lambda d: d.h)
    real_h = a.height or cfg["risk"]["real_height_m"]["person"]
    est = estimate_distance(p.h, real_h, focal_px(H, fov_of(cfg["camera"])[1]), 1.0)
    scale = a.real / est
    print(f"Khung người cao {p.h:.0f}px -> ước lượng {est:.2f} m (thật {a.real} m)")
    print(f"👉 Ghi vào config.yaml:  risk.distance_scale: {scale:.3f}")
    zone = np.array([(fx * W, fy * H) for fx, fy in cfg["risk"]["ego_zone"]], np.int32)
    cv2.polylines(img, [zone], True, (0, 255, 255), 2)
    cv2.rectangle(img, (int(p.x1), int(p.y1)), (int(p.x2), int(p.y2)), (0, 255, 0), 2)
    cv2.imwrite("calib.jpg", img)
    print("Đã lưu calib.jpg")


if __name__ == "__main__":
    main()
