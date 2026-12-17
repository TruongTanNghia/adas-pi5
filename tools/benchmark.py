"""Đo tốc độ suy luận các model trên Pi (tự dùng model theo loại máy – Pi 4: bản 320).

    python tools/benchmark.py                 # ảnh ngẫu nhiên 1280x720
    python tools/benchmark.py --image xe.jpg --n 50
    python tools/benchmark.py --int8          # so bản gốc với bản INT8 (tools/quantize_ncnn.py) trên máy này
    python tools/benchmark.py --int8 --apply  # ... và bật INT8 cho model nào nhanh hơn từ 10% (ghi config.local.yaml)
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

from adas.config import int8_variant, load_config, local_config_path, resolve_path  # noqa: E402
from adas.detector import make_detector, resolve_model_path  # noqa: E402


def bench(name, det, img, n) -> float:
    for _ in range(3):
        det(img)
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        det(img)
        ts.append((time.perf_counter() - t0) * 1000)
    med = statistics.median(ts)
    print(f"{name:8s} {det.path}\n         imgsz={det.imgsz}  median {med:6.1f} ms  (~{1000 / med:4.1f} FPS)  p90 {sorted(ts)[int(.9 * n) - 1]:.1f} ms")
    return med


def compare_int8(cfg, img, n, apply: bool) -> None:
    """Đo bản gốc và bản INT8 của từng model; --apply giữ INT8 cho model không chậm hơn bản gốc
    (độ chính xác gần như nhau, bản INT8 nhẹ hơn), tắt cho model chậm hơn."""
    import yaml
    H, W = img.shape[:2]
    chosen = {}
    for key in ("objects", "signs"):
        m = cfg["models"][key]
        base = m["path"][:-len("_int8_ncnn_model")] + "_ncnn_model" if m["path"].endswith("_int8_ncnn_model") else m["path"]
        q = int8_variant(base)
        if not (resolve_path(q) and (resolve_path(q) / "model.ncnn.param").exists()):
            print(f"{key}: chưa có {q} – tạo bằng python tools/quantize_ncnn.py {base}")
            continue
        x = img
        if key == "signs":
            x1, y1, x2, y2 = m["roi"]
            x = img[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
        t_fp = bench(key, make_detector(base, m["imgsz"], m["conf"]), x, n)
        t_q = bench(key + "-int8", make_detector(q, m["imgsz"], m["conf"]), x, n)
        gain = (t_fp - t_q) / t_fp
        chosen[key] = gain >= 0.0
        print(f"  -> INT8 {'nhanh' if gain >= 0 else 'chậm'} hơn {abs(gain):.0%}: "
              f"{'dùng INT8' if chosen[key] else 'dùng bản gốc (máy này chạy INT8 không lợi)'}\n")
    if apply and chosen:
        lp = local_config_path(resolve_path("config.yaml"))
        local = yaml.safe_load(lp.read_text(encoding="utf-8")) if lp.exists() else {}
        local = local or {}
        for key, on in chosen.items():
            local.setdefault("models", {}).setdefault(key, {})["int8"] = bool(on)
        lp.write_text(yaml.safe_dump(local, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"Đã ghi {lp}: " + ", ".join(f"{k} int8={v}" for k, v in chosen.items()) + " – chạy lại ./run.sh")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--int8", action="store_true", help="so bản gốc với bản INT8")
    ap.add_argument("--apply", action="store_true", help="cùng --int8: bật INT8 cho model nhanh hơn")
    a = ap.parse_args()
    cfg = load_config(ROOT / "config.yaml")
    print(f"Máy: {cfg['_board']}")
    img = cv2.imread(a.image) if a.image else np.random.randint(0, 255, (720, 1280, 3), np.uint8)
    if a.int8:
        compare_int8(cfg, img, a.n, a.apply)
        return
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
