"""Soát lại kết quả của model biển báo bằng chính hình ảnh trên biển (OpenCV thuần, chưa tới 5 ms).

Bộ dữ liệu gốc của model gán nhầm nhãn có hệ thống ở một số lớp, nên model đọc sai mà độ tin cậy vẫn 0.95 -
đọc nhiều khung cũng không lộ ra. Đã xem lại ảnh của cả 82 lớp; những lớp lẫn hai loại biển được tách ở đây:
  - 60 ghi là 80, 40 ghi là 10      -> nhìn nét chữ số (8 có hai lỗ, 6 và 4 có một lỗ, 1 không có lỗ)
  - cấm rẽ phải ghi là cấm rẽ trái  -> nhìn hướng mũi tên (cả loại dành cho ô tô)
  - biển tròn cấm ô tô rẽ phải ghi là "đường hẹp hai bên", tam giác vàng ngoặt phải ghi là "cấm rẽ phải",
    mũi tên xanh ghi là "hết mọi lệnh cấm" -> nhìn màu nền
Lớp nào cả lớp mang tên sai thì sửa trong data/signs_vi.yaml (aliases)."""
from __future__ import annotations

import re
from dataclasses import replace

import cv2
import numpy as np

MIN_PX = 18                                             # biển nhỏ hơn thì nét chữ đã nhoè, không kết luận
MIN_PX_6 = 30                                           # số 8 nhoè trông như số 6 -> đòi biển to hơn
_H = 120


def _holes(digit: np.ndarray) -> list[tuple[float, float]]:
    """Các lỗ kín trong chữ số: (diện tích / khung chữ, vị trí tâm theo chiều cao 0..1)."""
    h, w = digit.shape
    pad = cv2.copyMakeBorder(digit, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    n, _, st, ce = cv2.connectedComponentsWithStats((pad == 0).astype(np.uint8), connectivity=4)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        if x == 0 or y == 0 or x + bw == w + 2 or y + bh == h + 2:
            continue                                    # nền ngoài, không phải lỗ
        if area >= 0.012 * h * w:
            out.append((area / (h * w), (ce[i][1] - 1) / h))
    return out


def _open_right(digit: np.ndarray) -> bool:
    """Nửa trên hở về bên phải (số 6), khác với số 8 bị nhoè mất lỗ trên."""
    h, w = digit.shape
    gap = [int(np.argmax(r[::-1] > 0)) if r.any() else w for r in digit[int(.22 * h):int(.48 * h)]]
    return bool(gap) and max(gap) >= 0.3 * w


def _first_digit(binary: np.ndarray, clear: bool = True) -> int | None:
    n, lab, st, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    parts = [i for i in range(1, n) if .24 * _H <= st[i][3] <= .72 * _H and st[i][2] <= .5 * _H
             and st[i][4] >= .012 * _H * _H]
    if len(parts) != 2:
        return None
    a, b = sorted(parts, key=lambda i: st[i][0])
    if abs(st[a][3] - st[b][3]) > .3 * max(st[a][3], st[b][3]):
        return None
    crop = [(lab[st[i][1]:st[i][1] + st[i][3], st[i][0]:st[i][0] + st[i][2]] == i).astype(np.uint8) for i in (a, b)]
    zero = _holes(crop[1])
    if len(zero) != 1 or zero[0][0] < .08 or not .35 < zero[0][1] < .65:
        return None                                     # chữ số sau phải là số 0 rõ ràng
    d, holes = crop[0], _holes(crop[0])
    h, w = d.shape
    if len(holes) == 2 and min(p for _, p in holes) < .45 and max(p for _, p in holes) > .55:
        return 8
    if len(holes) == 1:
        pos = holes[0][1]
        if pos > .56 and _open_right(d):
            return 6 if clear else None
        # số 4: đáy chỉ còn chân bên phải, và nét chéo để trống mép trái phía trên (số 9 có nét cong ở đó)
        if (.25 < pos < .62 and d[int(.85 * h):, :int(.4 * w)].mean() < .12
                and d[int(.12 * h):int(.36 * h), :max(1, int(.16 * w))].mean() < .1):
            return 4
    if not holes and w < .5 * h:
        return 1
    return None


def read_first_digit(crop: np.ndarray) -> int | None:
    """Chữ số đầu của biển tốc độ hai chữ số (8, 6, 4, 1) hoặc None khi không chắc."""
    if crop is None or crop.size == 0 or min(crop.shape[:2]) < MIN_PX:
        return None
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    g = cv2.resize(g, (_H, _H), interpolation=cv2.INTER_CUBIC)
    mask = np.zeros((_H, _H), np.uint8)
    cv2.circle(mask, (_H // 2, _H // 2), int(.39 * _H), 255, -1)      # bỏ vành đỏ
    t, _ = cv2.threshold(g[mask > 0].reshape(-1, 1), 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    lo = float(np.percentile(g[mask > 0], 3))
    votes = []
    for k in (1.0, .8, .6, 1.15):                       # vài mức ngưỡng: chữ dính nhau / đứt nét vẫn đọc được
        b = ((g < lo + (t - lo) * k) & (mask > 0)).astype(np.uint8)
        d = _first_digit(b, min(crop.shape[:2]) >= MIN_PX_6)
        if d is not None:
            votes.append(d)
    return votes[0] if votes and len(set(votes)) == 1 else None


def _speed(d, info, crop):
    digit = read_first_digit(crop)
    if digit in (8, 6, 4):
        if digit * 10 != info.value:
            return _relabel(d, re.sub(rf"(?<!\d){info.value}(?!\d)", str(digit * 10), d.label))
    elif info.value == 10 and digit != 1:
        return None        # "10 km/h" phải nhìn ra số 1: trong dữ liệu gốc gần như mọi ảnh nhãn 10 đều là biển 40
    return d


def _dark(crop: np.ndarray) -> np.ndarray:
    """Nét đen trong lòng biển 64x64 (0..1). Lấy kênh sáng nhất nên gạch đỏ không bị tính là nét."""
    g = cv2.resize(crop, (64, 64), interpolation=cv2.INTER_AREA if min(crop.shape[:2]) > 64 else cv2.INTER_CUBIC)
    g = g.astype(np.float32).max(2)
    yy, xx = np.mgrid[:64, :64]
    m = (xx - 31.5) ** 2 + (yy - 31.5) ** 2 < 24 ** 2
    lo, hi = np.percentile(g[m], [4, 85])
    return np.clip((lo + .5 * (hi - lo) - g) / (.35 * (hi - lo) + 1e-3), 0, 1) * m


def _left_arrow_template() -> np.ndarray:
    t = np.zeros((64, 64), np.float32)
    cv2.line(t, (40, 46), (40, 24), 1, 6)
    cv2.line(t, (40, 24), (26, 24), 1, 6)
    cv2.fillPoly(t, [np.array([[16, 24], [27, 16], [27, 32]])], 1)
    t = cv2.GaussianBlur(t, (0, 0), 2)
    return t - t[:, ::-1]


_ARROW = _left_arrow_template()


def arrow_side(crop: np.ndarray) -> float:
    """Biển cấm rẽ: > 0 là mũi tên rẽ trái, < 0 là rẽ phải."""
    d = _dark(crop)
    return float((d * _ARROW).sum() / (np.sqrt((d ** 2).sum() * (_ARROW ** 2).sum()) + 1e-6))


def stem_left(crop: np.ndarray) -> float:
    """Biển cấm rẽ có hình ô tô: > 0 là thân mũi tên nằm bên trái (rẽ phải)."""
    d = _dark(crop)[27:44]
    return float(d[:, 15:25].max(1).mean() - d[:, 39:49].max(1).mean())


def _colors(crop: np.ndarray) -> tuple[float, float, float]:
    """Tỉ lệ điểm vàng, điểm xanh dương và độ sáng giữa biển."""
    hsv = cv2.cvtColor(cv2.resize(crop, (48, 48), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    h, s, v = hsv[12:40, 10:38].reshape(-1, 3).T
    return (float(((s > 70) & (h >= 9) & (h <= 36)).mean()), float(((s > 70) & (h >= 95) & (h <= 130)).mean()),
            float(np.percentile(v, 60)))


def _shape(d, info, crop):
    if info.code == "P.123a" and arrow_side(crop) < -.15:
        return _relabel(d, "No Right Turn")
    if info.code == "P.103c" and stem_left(crop) > .2:
        return _relabel(d, "P.103b")
    if info.code in ("P.123b", "W.203a", "DP.135"):
        yellow, blue, bright = _colors(crop)
        if info.code == "P.123b" and yellow > .45:
            return _relabel(d, "Sharp Right Turn")
        if info.code == "W.203a" and yellow < .1 and bright > 90:
            return _relabel(d, "P.103b")
        if info.code == "DP.135" and blue > .65 and bright > 120:
            return _relabel(d, "Turn Left")
    return d


def _relabel(d, label: str):
    return replace(d, label=label, conf=max(d.conf, .9), extra={**d.extra, "model_label": d.label})


_yy, _xx = np.mgrid[:40, :40]
_DISC = (_xx - 19.5) ** 2 + (_yy - 19.5) ** 2 < 18.5 ** 2


def color_fits(info, crop: np.ndarray) -> bool:
    """Màu trái hẳn với loại biển thì là nhận nhầm: biển cấm / tốc độ / cảnh báo mà nền toàn xanh dương, hoặc
    biển hiệu lệnh mà không có xanh. Ảnh gần như không màu (đêm, ngược sáng) thì không kết luận."""
    hsv = cv2.cvtColor(cv2.resize(crop, (40, 40), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    h, s, v = hsv[_DISC].T                 # bỏ bốn góc: trời xanh sau biển tròn không được tính
    col = (s > 80) & (v > 45)
    red = float((col & ((h <= 12) | (h >= 160))).mean())
    blue = float((col & (h >= 96) & (h <= 128)).mean())
    if info.type in ("speed_limit", "prohibitory", "warning") and not info.code.startswith(("P.130", "P.131")):
        return not (blue > .08 and red < .04)
    if info.type == "mandatory" and info.code.startswith("R.30"):
        return not (red > .15 and blue < .05)
    return True


def check_signs(dets: list, frame: np.ndarray, catalog) -> list:
    """Trả về danh sách biển đã soát. Nhìn không rõ thì giữ nguyên kết quả của model (trừ biển 10 km/h)."""
    out = []
    for d in dets:
        info = catalog.lookup(d.label)
        whole = frame[max(0, int(d.y1)):int(np.ceil(d.y2)), max(0, int(d.x1)):int(np.ceil(d.x2))]
        if whole.size and not color_fits(info, whole):
            continue
        speed = info.type == "speed_limit" and info.value and info.value < 100
        if speed or info.code in ("P.123a", "P.123b", "P.103c", "W.203a", "DP.135"):
            crop = whole
            if speed:
                d = _speed(d, info, crop)
            elif crop.size and min(crop.shape[:2]) >= MIN_PX:
                d = _shape(d, info, crop)
        if d is not None:
            out.append(d)
    return out
