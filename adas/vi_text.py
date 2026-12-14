"""Tạo câu nói tiếng Việt: đọc số thành chữ, cụm khoảng cách, bỏ dấu.

Đọc số thành chữ giúp mọi bộ TTS (Piper, espeak-ng) phát âm đúng
"ba trăm mét" thay vì đọc từng chữ số.
"""
from __future__ import annotations

import re
import unicodedata

_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _read_tens_units(n: int, has_hundreds: bool) -> str:
    tens, units = divmod(n, 10)
    words: list[str] = []
    if tens == 0:
        if units == 0:
            return ""
        if has_hundreds:
            words.append("lẻ")
        words.append(_DIGITS[units])
        return " ".join(words)
    if tens == 1:
        words.append("mười")
    else:
        words.extend([_DIGITS[tens], "mươi"])
    if units == 0:
        return " ".join(words)
    if units == 1 and tens > 1:
        words.append("mốt")
    elif units == 4 and tens > 1:
        words.append("tư")
    elif units == 5:
        words.append("lăm")
    else:
        words.append(_DIGITS[units])
    return " ".join(words)


def _read_under_1000(n: int, full: bool) -> str:
    hundreds, rest = divmod(n, 100)
    parts: list[str] = []
    if hundreds or full:
        parts.append(f"{_DIGITS[hundreds]} trăm")
    tail = _read_tens_units(rest, has_hundreds=bool(hundreds) or full)
    if tail:
        parts.append(tail)
    return " ".join(parts)


def number_to_words(n: int) -> str:
    """Đọc số nguyên (0 – 999 999 999) thành chữ tiếng Việt."""
    n = int(n)
    if n < 0:
        return "âm " + number_to_words(-n)
    if n < 10:
        return _DIGITS[n]
    units = [(10 ** 9, "tỷ"), (10 ** 6, "triệu"), (10 ** 3, "nghìn")]
    parts: list[str] = []
    started = False
    for base, name in units:
        q, n = divmod(n, base)
        if q:
            parts.append(f"{_read_under_1000(q, full=started)} {name}")
            started = True
    if n:
        parts.append(_read_under_1000(n, full=started))
    return " ".join(parts).strip()


def distance_phrase(meters: float) -> str:
    """'ba trăm mét', 'một phẩy hai ki lô mét'."""
    m = max(0.0, float(meters))
    if m < 100:
        v = int(round(m / 10.0) * 10) or 10
        return f"{number_to_words(v)} mét"
    if m < 1000:
        v = int(round(m / 50.0) * 50)
        if v >= 1000:
            return "một ki lô mét"
        return f"{number_to_words(v)} mét"
    km = round(m / 1000.0, 1)
    if km >= 10:                       # đường dài: "mười hai ki lô mét" dễ nghe hơn "mười hai phẩy ba"
        return f"{number_to_words(int(km + 0.5))} ki lô mét"
    whole = int(km)
    frac = int(round((km - whole) * 10))
    if frac == 0:
        return f"{number_to_words(whole)} ki lô mét"
    return f"{number_to_words(whole)} phẩy {number_to_words(frac)} ki lô mét"


def distance_short(meters: float) -> str:
    """Hiển thị gọn trên màn hình: '350 m', '1,2 km'."""
    m = max(0.0, float(meters))
    if m < 1000:
        return f"{int(round(m / 10.0) * 10)} m"
    return f"{m / 1000.0:.1f} km".replace(".", ",")


def duration_phrase(seconds: float) -> str:
    minutes = max(1, int(round(seconds / 60.0)))
    if minutes < 60:
        return f"{number_to_words(minutes)} phút"
    h, mi = divmod(minutes, 60)
    return f"{number_to_words(h)} giờ" + (f" {number_to_words(mi)} phút" if mi else "")


def speed_phrase(kmh: float) -> str:
    return f"{number_to_words(int(round(kmh)))} ki lô mét trên giờ"


def first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0].strip() if (text or "").strip() else ""


def lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def fold(text: str) -> str:
    """Bỏ dấu, chữ thường: 'Cấm Đỗ Xe' -> 'cam do xe'."""
    text = (text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = re.sub(r"[^a-zA-Z0-9]+", " ", text).lower()
    return re.sub(r"\s+", " ", text).strip()
