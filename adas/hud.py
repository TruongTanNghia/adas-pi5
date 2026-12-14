"""Vẽ lớp phủ lên video (chữ ASCII không dấu – OpenCV không vẽ được tiếng Việt có dấu;
giao diện web hiển thị tiếng Việt đầy đủ)."""
from __future__ import annotations

import cv2
import numpy as np

from .risk import LABEL_ASCII
from .vi_text import fold

LEVEL_COLORS = {0: (90, 200, 90), 1: (0, 215, 255), 2: (0, 140, 255), 3: (40, 40, 240)}
LIGHT_COLORS = {"red": (40, 40, 240), "yellow": (0, 215, 255), "green": (80, 220, 80)}
FONT = cv2.FONT_HERSHEY_SIMPLEX


def _label(img, text, x, y, color, scale=0.5):
    (tw, th), base = cv2.getTextSize(text, FONT, scale, 1)
    y = max(th + 4, int(y))
    cv2.rectangle(img, (int(x), y - th - 4), (int(x) + tw + 6, y + base - 2), color, -1)
    cv2.putText(img, text, (int(x) + 3, y - 3), FONT, scale, (20, 20, 20), 1, cv2.LINE_AA)


_font = None
_text_cache: dict = {}


def _vi_text(text: str, size: int, color) -> np.ndarray | None:
    """Ảnh chữ tiếng Việt có dấu (Pillow + phông DejaVu có sẵn trên Raspberry Pi OS). Không có thì trả None."""
    global _font
    key = (text, size, color)
    if key in _text_cache:
        return _text_cache[key]
    if _font is False:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
        for name in ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "arialbd.ttf"):
            try:
                font = ImageFont.truetype(name, size)
                break
            except OSError:
                continue
        else:
            raise OSError("không có phông chữ")
    except Exception:
        _font = False
        return None
    box = font.getbbox(text)
    im = Image.new("RGB", (box[2] + 16, size + 14), tuple(int(c) for c in color[::-1]))
    ImageDraw.Draw(im).text((8, 4), text, font=font, fill=(15, 15, 15))
    if len(_text_cache) > 60:
        _text_cache.clear()
    _text_cache[key] = np.asarray(im)[:, :, ::-1]
    return _text_cache[key]


def _sign_label(img, text: str, box, color) -> None:
    """Tên biển chữ to, ngay trên khung biển (không đủ chỗ thì đặt bên dưới), luôn nằm trọn trong hình."""
    H, W = img.shape[:2]
    x1, y1, _, y2 = map(int, box)
    tag = _vi_text(text, max(20, W // 38), color)
    if tag is None:
        _label(img, fold(text).upper(), x1, y1, color, 0.9)
        return
    h, w = min(tag.shape[0], H), min(tag.shape[1], W)
    x = max(0, min(x1, W - w))
    y = y1 - h - 2 if y1 - h - 2 >= 0 else min(y2 + 2, H - h)
    img[y:y + h, x:x + w] = tag[:h, :w]


def draw_hud(img: np.ndarray, *, zone_px, tracks, sign_boxes, sign_roi_px, lights, top_level: int,
             fps: float, infer_ms: dict, blink: bool) -> np.ndarray:
    H, W = img.shape[:2]
    # vùng làn phía trước (chỉ khi bật cảnh báo va chạm)
    if zone_px is not None:
        pts = np.array(zone_px, dtype=np.int32)
        cv2.polylines(img, [pts], True, LEVEL_COLORS.get(max(top_level, 0), (200, 200, 200)), 2, cv2.LINE_AA)
    if sign_roi_px:
        x1, y1, x2, y2 = map(int, sign_roi_px)
        cv2.rectangle(img, (x1, y1), (x2, y2), (160, 160, 160), 1)

    for tr in tracks:
        d = tr.det
        color = LEVEL_COLORS.get(tr.level, (200, 200, 200))
        thick = 3 if tr.level >= 2 else 2
        cv2.rectangle(img, (int(d.x1), int(d.y1)), (int(d.x2), int(d.y2)), color, thick)
        name = LABEL_ASCII.get(d.label, d.label)
        txt = name
        if tr.distance_m is not None and tr.distance_m < 200:
            txt += f" {tr.distance_m:.0f}m"
        if tr.ttc_s is not None and tr.ttc_s < 10:
            txt += f" TTC {tr.ttc_s:.1f}s"
        _label(img, txt, d.x1, d.y1, color)

    # tên biển hiện ngay từ lần thấy đầu tiên: xám = đang xem thêm cho chắc, xanh lá = đã xác nhận (và đọc lên)
    for box, info, confirmed, conf in sign_boxes:
        x1, y1, x2, y2 = map(int, box)
        color = (90, 230, 90) if confirmed else (190, 190, 190)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 4 if confirmed else 2)
        name = f"Tốc độ tối đa {info.value}" if info.type == "speed_limit" and info.value else info.name
        _sign_label(img, f"{name}  {conf * 100:.0f}%", box, color)

    for box, color_name in lights:
        x1, y1, x2, y2 = map(int, box)
        c = LIGHT_COLORS.get(color_name, (200, 200, 200))
        cv2.rectangle(img, (x1, y1), (x2, y2), c, 2)
        _label(img, color_name.upper(), x1, y1, c, 0.45)

    if top_level >= 3 and blink:
        cv2.rectangle(img, (0, 0), (W - 1, H - 1), LEVEL_COLORS[3], 14)

    # số lần nhận diện mỗi giây (video gửi lên giao diện chạy riêng, mượt hơn con số này)
    info = f"AI {fps:4.1f}/s | " + " ".join(f"{k}:{v:.0f}ms" for k, v in infer_ms.items())
    cv2.putText(img, info, (10, H - 12), FONT, 0.55, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, info, (10, H - 12), FONT, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    return img
