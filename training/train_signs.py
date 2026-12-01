"""Train model nhận diện biển báo Việt Nam (chạy trên PC có GPU hoặc Google Colab – KHÔNG train trên Pi).

    pip install ultralytics
    python training/train_signs.py --data /duong/dan/data.yaml --epochs 120 --device 0
    python training/train_signs.py --data data.yaml --check-only     # chỉ kiểm tra tên lớp có map được không

Kết quả: models/signs_ncnn_model  -> chép thư mục này sang Pi (cùng vị trí) là xong.
"""
import argparse
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def class_names(data_yaml: Path) -> list[str]:
    d = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    names = d.get("names", [])
    return list(names.values()) if isinstance(names, dict) else list(names)


def check_mapping(names: list[str]) -> None:
    from adas.signs import SignCatalog
    cat = SignCatalog(ROOT / "data/signs_vi.yaml")
    unknown = []
    print(f"\n{'Tên lớp':40s} -> mã / ý nghĩa")
    for n in names:
        info = cat.lookup(n)
        mark = "❓" if info.type == "unknown" else "✅"
        extra = f" ({info.value} km/h)" if info.value else ""
        print(f"{mark} {n:38s} -> {info.code}: {info.name}{extra}")
        if info.type == "unknown":
            unknown.append(n)
    if unknown:
        print("\nCác lớp chưa có trong data/signs_vi.yaml – thêm vào mục 'signs' hoặc 'aliases':")
        for n in unknown:
            print(f'  "{n}": {{name: "...", type: prohibitory}}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="data.yaml (định dạng YOLO, ví dụ export từ Roboflow)")
    ap.add_argument("--model", default="yolo26n.pt", help="yolo26n.pt (nhanh) | yolo26s.pt (chính xác hơn, chậm ~2.5x)")
    ap.add_argument("--epochs", type=int, default=120)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--device", default=None, help="0 = GPU đầu tiên, cpu = CPU")
    ap.add_argument("--name", default="signs_vn")
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()

    data = Path(a.data).resolve()
    names = class_names(data)
    print(f"Bộ dữ liệu có {len(names)} lớp")
    check_mapping(names)
    if a.check_only:
        return

    from ultralytics import YOLO
    model = YOLO(a.model)
    model.train(
        data=str(data), epochs=a.epochs, imgsz=a.imgsz, batch=a.batch, device=a.device, name=a.name,
        patience=30, close_mosaic=10,
        fliplr=0.0,          # QUAN TRỌNG: lật ngang làm lẫn biển rẽ trái/rẽ phải
        degrees=3.0, scale=0.5, translate=0.1,
        hsv_h=0.01, hsv_s=0.6, hsv_v=0.5,   # biển báo phân biệt bằng màu -> hạn chế đổi sắc độ
        mosaic=1.0,
    )
    best = Path(model.trainer.save_dir) / "weights" / "best.pt"
    print("Best:", best)
    out = Path(YOLO(str(best)).export(format="ncnn", imgsz=a.imgsz))
    dst = ROOT / "models" / "signs_ncnn_model"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(out, dst)
    shutil.copy(best, ROOT / "models" / "signs_best.pt")
    print(f"\n✅ Xong. Chép thư mục {dst} sang Pi: ~/adas-pi5/models/signs_ncnn_model")


if __name__ == "__main__":
    main()
