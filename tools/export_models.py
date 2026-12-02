"""Xuất model YOLO sang NCNN (định dạng nhanh nhất trên CPU Raspberry Pi 5).

    python tools/export_models.py                       # yolo26n.pt -> models/yolo26n_ncnn_model
    python tools/export_models.py --model best.pt --name signs --imgsz 640 --half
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
    ap.add_argument("--half", action="store_true", help="lưu trọng số fp16 (file .bin nhỏ một nửa)")
    a = ap.parse_args()

    import tempfile

    from ultralytics import YOLO
    src = Path(a.model)
    if not src.exists() and (ROOT / "models" / a.model).exists():
        src = ROOT / "models" / a.model
    name = (a.name or Path(a.model).stem) + "_ncnn_model"
    dst = ROOT / "models" / name
    # Ultralytics ghi kết quả cạnh file .pt (models/yolo26n_ncnn_model) -> xuất trong thư mục tạm
    # để không ghi đè model NCNN đang dùng khi xuất bản imgsz khác
    with tempfile.TemporaryDirectory() as tmp:
        if src.exists():
            work = Path(tmp) / src.name
            shutil.copy2(src, work)
        else:
            work = Path(a.model)          # tên chuẩn -> Ultralytics tự tải
        out = Path(YOLO(str(work)).export(format="ncnn", imgsz=a.imgsz, half=a.half))
        if dst.exists():
            shutil.rmtree(dst)
        # bỏ script thử do Ultralytics sinh ra (chứa đường dẫn tạm, cần torch) và __pycache__
        shutil.copytree(out, dst, ignore=shutil.ignore_patterns("model_ncnn.py", "__pycache__"))
    print(f"✅ Đã xuất: {dst}  (imgsz={a.imgsz})")


if __name__ == "__main__":
    main()
