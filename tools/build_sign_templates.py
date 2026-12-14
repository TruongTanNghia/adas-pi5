#!/usr/bin/env python3
"""Tạo data/sign_templates.npz từ thư mục hình biển chuẩn (PNG nền trong suốt).

    python tools/build_sign_templates.py thu_muc_hinh/

Tên file: <nhãn>~<gì cũng được>.png, nhãn là mã trong data/signs_vi.yaml, ví dụ P123b~1.png; biển tốc độ: P127_60~1.png.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.sign_match import rectify  # noqa: E402
from adas.signs import SignCatalog  # noqa: E402

MIRROR = {"P123b": "P123a", "W201b": "W201a"}       # kho hình thiếu bản rẽ trái -> lật gương bản rẽ phải


def mirror(im: np.ndarray, label: str) -> np.ndarray:
    """Lật gương; biển cấm thì chỉ lật nét đen, gạch đỏ vẫn chéo từ trên trái xuống dưới phải như biển thật."""
    if not label.startswith("P"):
        return im[:, ::-1].copy()
    bgr = im[:, :, :3].astype(int)
    black = (bgr.max(2) < 110) & (im[:, :, 3] > 128)
    k = im.shape[1] // 9 | 1                        # lấp chỗ mũi tên bị gạch đỏ che trong hình gốc
    black = cv2.morphologyEx(black.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)).astype(bool)
    red = (bgr[:, :, 2] > 150) & (bgr[:, :, 0] < 110) & (bgr[:, :, 1] < 110)
    out = im.copy()
    out[cv2.dilate(black.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & ~red, :3] = 255
    out[black[:, ::-1] & ~red, :3] = 0
    return out


def load(path: Path) -> np.ndarray:
    im = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_UNCHANGED)
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
    if im.shape[2] == 3:
        im = np.dstack([im, np.full(im.shape[:2], 255, np.uint8)])
    return cv2.copyMakeBorder(im, 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))


def main():
    cat = SignCatalog(ROOT / "data" / "signs_vi.yaml")
    labels, kinds, patches = [], [], []
    for p in sorted(Path(sys.argv[1]).glob("*.png")):
        name = p.stem.split("~")[0]
        im = load(p)
        for label, pic in [(name, im)] + ([(MIRROR[name], mirror(im, name))] if name in MIRROR else []):
            if cat.lookup(label.replace("_", "-")).type == "unknown":
                print("bỏ qua (không có trong danh mục):", p.name)
                continue
            a = pic[:, :, 3]
            cs, _ = cv2.findContours((a > 128).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            r = rectify(pic[:, :, :3], cv2.convexHull(max(cs, key=cv2.contourArea)))
            if not r:
                print("không nắn được:", p.name)
                continue
            labels.append(label.replace("_", "-"))
            kinds.append(r[0])
            patches.append(r[1])
    out = ROOT / "data" / "sign_templates.npz"
    np.savez_compressed(out, labels=np.array(labels), kinds=np.array(kinds), patches=np.stack(patches))
    print(f"{len(labels)} mẫu, {len(set(labels))} loại -> {out} ({out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
