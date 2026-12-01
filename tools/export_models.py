"""Xuất model YOLO sang NCNN (định dạng nhanh nhất trên CPU Raspberry Pi 5).

    python tools/export_models.py                       # yolo26n.pt -> models/yolo26n_ncnn_model
    python tools/export_models.py --model best.pt --name signs --imgsz 640
"""
import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    from adas.config import load_config
    cfg = load_config(ROOT / "config.yaml")
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="yolo26n.pt", help="file .pt (tên chuẩn sẽ tự tải)")
    ap.add_argument("--name", default=None, help="tên thư mục đích: <name>_ncnn_model")
    ap.add_argument("--imgsz", type=int, default=cfg["models"]["objects"]["imgsz"])
    a = ap.parse_args()

    from ultralytics import YOLO
    src = Path(a.model)
    if not src.exists() and (ROOT / "models" / a.model).exists():
        src = ROOT / "models" / a.model
    model = YOLO(str(src))
    out = Path(model.export(format="ncnn", imgsz=a.imgsz))
    name = (a.name or Path(a.model).stem) + "_ncnn_model"
    dst = ROOT / "models" / name
    if dst.resolve() != out.resolve():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.move(str(out), dst)
    print(f"✅ Đã xuất: {dst}  (imgsz={a.imgsz})")


if __name__ == "__main__":
    main()
