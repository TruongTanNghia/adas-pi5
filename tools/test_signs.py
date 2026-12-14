"""Thử model biển báo trên một thư mục ảnh – không cần camera, chạy được ngay trên Pi.

    python tools/test_signs.py                          # bộ ảnh mẫu test_images/bien_bao
    python tools/test_signs.py anh_cua_em/              # thư mục ảnh bất kỳ (.jpg / .png)
    python tools/test_signs.py --raw khung_camera/      # ảnh là khung hình camera/dashcam: đưa nguyên ảnh vào
    python tools/test_signs.py --save ket_qua/          # lưu thêm ảnh có vẽ khung biển nhận được
    python tools/test_signs.py --board pi4              # thử cấu hình Pi 4 (model 512x352) trên máy khác

Mặc định mỗi ảnh được đặt vào khung camera 1280x720 với bề ngang 480 px (như ảnh hiện trên điện thoại
cầm cách camera vừa phải), rồi cắt vùng tìm biển (roi) và chạy đúng model, kích thước ảnh vào, ngưỡng như
chương trình chính. Model được train trên ảnh đường phố, biển nhỏ ở lề đường: biển chiếm gần hết khung
hình (cầm ảnh sát camera) thường KHÔNG nhận được.
Với bộ ảnh mẫu, so luôn với biển đúng (ghi trong _manifest.json) và in số ảnh nhận đúng.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.config import load_config, resolve_path  # noqa: E402
from adas.detector import make_detector  # noqa: E402
from adas.sign_check import check_signs  # noqa: E402
from adas.signs import SignCatalog  # noqa: E402


def read_image(path) -> np.ndarray | None:
    """cv2.imread không mở được đường dẫn có dấu tiếng Việt trên Windows -> đọc byte rồi giải mã."""
    try:
        return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    except OSError:
        return None


def camera_view(img: np.ndarray, roi, width: int = 480) -> np.ndarray:
    """Ảnh hiện trên màn hình trước camera: khung 1280x720 nền tối, ảnh rộng `width` px ở góc trên bên phải
    (vùng biển báo VN), rồi cắt vùng roi như chương trình chính."""
    frame = np.full((720, 1280, 3), 45, np.uint8)
    h = min(int(width * img.shape[0] / img.shape[1]), 640)
    w = int(h * img.shape[1] / img.shape[0])
    frame[40:40 + h, 1280 - 80 - w:1280 - 80] = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    x1, y1, x2, y2 = roi
    return frame[int(y1 * 720):int(y2 * 720), int(x1 * 1280):int(x2 * 1280)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", default=str(ROOT / "test_images" / "bien_bao"))
    ap.add_argument("--raw", action="store_true", help="đưa nguyên ảnh vào model (ảnh là khung hình camera)")
    ap.add_argument("--width", type=int, default=480, help="bề ngang ảnh trong khung camera 1280x720 (mặc định 480)")
    ap.add_argument("--board", help="pi4 | pi5 – thử cấu hình của loại máy khác")
    ap.add_argument("--save", help="thư mục lưu ảnh đã vẽ khung")
    a = ap.parse_args()

    if a.board:                                   # config.yaml + board ép buộc (ghi tạm ra file)
        import tempfile

        import yaml

        raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as t:
            yaml.safe_dump({**raw, "board": a.board}, t, allow_unicode=True)
        cfg = load_config(t.name)
        Path(t.name).unlink(missing_ok=True)
    else:
        cfg = load_config(ROOT / "config.yaml")
    s = cfg["models"]["signs"]
    det = make_detector(s["path"], s["imgsz"], s["conf"], separate_process=False)
    cat = SignCatalog(resolve_path(s["catalog"]))
    folder = Path(a.folder)
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not files:
        sys.exit(f"Không có ảnh .jpg/.png trong {folder}")
    mf = folder / "_manifest.json"
    expect = {m["file"]: (m["code"], m.get("value")) for m in json.loads(mf.read_text(encoding="utf-8"))} \
        if mf.exists() else {}
    mode = "nguyên ảnh" if a.raw else f"ảnh rộng {a.width} px trong khung 1280x720, vùng tìm biển {s['roi']}"
    print(f"Máy: {cfg['_board']} · model {s['path']} · ảnh vào {s['imgsz']} · ngưỡng {s['conf']} · {mode}\n")
    if a.save:
        Path(a.save).mkdir(parents=True, exist_ok=True)

    ok = total = 0
    for f in files:
        img = read_image(f)
        if img is None:
            print(f"{f.name:28s} (không đọc được ảnh)")
            continue
        if not a.raw:
            img = camera_view(img, s.get("roi", [0, 0, 1, 1]), a.width)
        found = []
        for d in sorted(check_signs(det(img), img, cat), key=lambda d: -d.conf):
            info = cat.lookup(d.label)
            found.append((info, d))
            if a.save:
                cv2.rectangle(img, (int(d.x1), int(d.y1)), (int(d.x2), int(d.y2)), (0, 255, 0), 2)
                cv2.putText(img, f"{info.code} {d.conf:.2f}", (int(d.x1), max(20, int(d.y1) - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        text = ", ".join(f"{i.name}{' ' + str(i.value) if i.value else ''} ({d.conf:.2f})" for i, d in found) \
            or "KHÔNG nhận được biển nào"
        mark = ""
        if f.name in expect:
            total += 1
            code, value = expect[f.name]
            hit = any(i.code == code and (value is None or i.value == value) for i, _ in found)
            ok += hit
            mark = "ĐÚNG " if hit else f"SAI (đúng là {code}{' ' + str(value) if value else ''}) "
        print(f"{f.name:28s} {mark}{text}")
        if a.save:
            cv2.imencode(".jpg", img)[1].tofile(str(Path(a.save) / f.name))
    if total:
        print(f"\nNhận đúng {ok}/{total} ảnh.")


if __name__ == "__main__":
    main()
