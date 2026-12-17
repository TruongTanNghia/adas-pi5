"""Tìm đèn giao thông bằng OpenCV, không cần model AI – chạy được mọi khung kể cả trên Pi 4.

Đèn đang sáng là một đốm tròn, rất sáng, đúng màu đỏ / vàng / xanh, nằm trong vỏ đèn màu tối
(thường dựng đứng: 3 đèn chồng nhau; có nơi nằm ngang). Các bước:

1. Chỉ xét nửa trên khung hình (đèn treo cao hơn đường chân trời).
2. Tìm lõi sáng chói (đèn LED đang sáng thường chói gần trắng trên ảnh, màu chỉ còn ở quầng quanh lõi).
3. Mỗi lõi: cỡ vừa phải, gần tròn; màu lấy theo quầng quanh lõi (đỏ / vàng / xanh, phải đủ nhiều và
   gần như một màu) – loại đèn đường, đèn pha, bầu trời trắng.
   Tâm đốm phải chói gần trắng (nguồn sáng thật) – loại tường, tranh sơn, mũ, áo màu dưới nắng.
4. Vỏ đèn: dải dọc (hoặc ngang) quanh đốm phải phần lớn là màu tối – loại được biển báo viền đỏ,
   đèn hậu ô tô trên thân xe sáng màu, tán lá xanh, bầu trời.

Bộ này không thay hoàn toàn model AI: có thể nhầm với đèn quảng cáo hay đèn hậu trong đêm. Kết quả
vẫn qua bộ bầu chọn nhiều khung (LightStateTracker) như kết quả của model.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

# lớp model đối tượng mà đèn giao thông không thể nằm bên trong (áo đỏ, mũ bảo hiểm, đèn hậu xe...)
LIGHT_BLOCKERS = ("person", "bicycle", "car", "motorcycle", "bus", "truck")

# khoảng màu H (OpenCV 0..179) của đèn đang sáng
HUES = {
    "red": ((0, 10), (160, 179)),
    "yellow": ((14, 34),),
    "green": ((45, 100),),         # đèn LED xanh ở VN ngả xanh lơ
}


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


@dataclass
class LightBlob:
    box: tuple[float, float, float, float]      # khung đốm sáng trên khung hình gốc
    color: str
    score: float
    dark: float = 0.0                           # tỉ lệ tối của vỏ đèn quanh đốm

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


class CvLightDetector:
    def __init__(self, roi=(0.0, 0.0, 1.0, 0.5), work_width: int = 1280, min_diam_px: float = 4.0,
                 max_diam_frac: float = 0.04, core_val: int = 215, min_colored: float = 0.15,
                 min_dark: float = 0.35, min_score: float = 0.3, need_sibling: bool = False,
                 min_halo_sat: float = 140):
        self.roi = roi
        self.work_width = work_width
        self.min_diam = min_diam_px               # đường kính lõi sáng nhỏ nhất (điểm ảnh ở ảnh làm việc)
        self.max_diam_frac = max_diam_frac        # lớn nhất, theo bề ngang ảnh làm việc
        self.core_val = core_val
        self.min_colored = min_colored            # tỉ lệ điểm có màu đèn trong quầng quanh lõi
        self.min_dark = min_dark
        self.min_score = min_score
        self.need_sibling = need_sibling          # phải có bóng đèn tắt (đĩa tối) ngay cạnh đốm sáng
        self.min_halo_sat = min_halo_sat
        self.last_ms = 0.0

    def __call__(self, frame: np.ndarray) -> list[LightBlob]:
        import time
        t0 = time.perf_counter()
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = (int(self.roi[0] * W), int(self.roi[1] * H), int(self.roi[2] * W), int(self.roi[3] * H))
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return []
        k = min(1.0, self.work_width / crop.shape[1])
        small = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else crop
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        h, s, v = cv2.split(hsv)
        Hs, Ws = v.shape
        # lõi đèn: rất sáng (LED chói thường gần trắng, màu chỉ còn ở quầng quanh lõi)
        core = (v >= self.core_val).astype(np.uint8)
        # tâm chói: gần trắng (LED chói) hoặc rất đậm màu (LED đỏ) – nguồn sáng thật; sơn, vải dưới nắng thì không
        hot = (v >= 240) & ((s <= 70) | (s >= 180))
        dark_ii = cv2.integral((v < 100).astype(np.uint8))
        colored = (s >= 70) & (v >= 100)
        hue_id = np.full(h.shape, -1, np.int8)    # 0 đỏ, 1 vàng, 2 xanh, -1 không phải màu đèn
        for i, ranges in enumerate(HUES.values()):
            for lo, hi in ranges:
                hue_id[colored & (h >= lo) & (h <= hi)] = i
        names = list(HUES)
        max_d = self.max_diam_frac * Ws
        n, lab, stats, _ = cv2.connectedComponentsWithStats(core, connectivity=8)
        out = []
        for i in range(1, n):
            bx, by, bw, bh, area = stats[i]
            d = (bw + bh) / 2.0
            if d < self.min_diam or d > max_d:
                continue
            aspect = bw / bh
            if not 0.5 <= aspect <= 2.0:
                continue
            fill = area / float(bw * bh)
            if fill < 0.35:
                continue
            m = lab[by:by + bh, bx:bx + bw] == i
            if int((hot[by:by + bh, bx:bx + bw] & m).sum()) < max(2, 0.05 * area):
                continue
            # lõi + quầng mỏng quanh lõi (~0,25 đường kính): màu đèn nằm ở lõi (đèn đỏ chói) hoặc ở quầng (LED trắng chói)
            r = max(2, int(round(0.25 * d)))
            X0, Y0, X1, Y1 = max(0, bx - r), max(0, by - r), min(Ws, bx + bw + r), min(Hs, by + bh + r)
            blob = lab[Y0:Y1, X0:X1] == i
            ring = cv2.dilate(blob.astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8)).astype(bool)
            ids = hue_id[Y0:Y1, X0:X1][ring]
            votes = np.bincount(ids[ids >= 0], minlength=3)
            frac = votes.sum() / max(1, int(ring.sum()))
            if frac < self.min_colored:
                continue
            best = int(votes.argmax())
            purity = votes[best] / max(1, votes.sum())
            if purity < 0.6:
                continue
            # quầng đèn LED đậm màu; tường, tranh sơn, mũ, áo dưới nắng nhạt hơn
            ring_s = s[Y0:Y1, X0:X1][ring & (hue_id[Y0:Y1, X0:X1] == best)]
            if ring_s.size == 0 or np.percentile(ring_s, 75) < self.min_halo_sat:
                continue
            dark_frac = self._housing_dark(dark_ii, bx, by, bw, bh, (Hs, Ws))
            if dark_frac < self.min_dark:
                continue
            if self.need_sibling and not self._has_sibling(v, bx, by, bw, bh):
                continue
            score = min(1.0, frac / 0.3) * purity * min(1.0, dark_frac / 0.7) * min(1.0, fill / 0.6)
            if score < self.min_score:
                continue
            X = x1 + bx / k
            Y = y1 + by / k
            out.append(LightBlob((X, Y, X + bw / k, Y + bh / k), names[best], float(score), float(dark_frac)))
        out.sort(key=lambda b: -b.score)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return out

    @staticmethod
    def _has_sibling(v, bx, by, bw, bh) -> bool:
        """Đèn giao thông luôn có bóng khác ngay cạnh (trên/dưới hoặc trái/phải, cách ~1,1–1,4 đường kính):
        lúc này đang tắt nên là đĩa tối. Áo đỏ, bảng hiệu, đèn trang trí thường không có."""
        Hs, Ws = v.shape
        d = max(bw, bh)
        cx, cy = bx + bw / 2.0, by + bh / 2.0
        lamp = float(v[by:by + bh, bx:bx + bw].mean())
        r = max(1, int(0.3 * d))
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            for step in (1.1, 1.25, 1.4):
                sx, sy = int(cx + dx * step * d), int(cy + dy * step * d)
                if r <= sx < Ws - r and r <= sy < Hs - r:
                    m = float(v[sy - r:sy + r + 1, sx - r:sx + r + 1].mean())
                    if m < 95 and m < 0.45 * lamp:
                        return True
        return False

    @staticmethod
    def _housing_dark(ii, bx, by, bw, bh, shape) -> float:
        """Tỉ lệ điểm tối trong vỏ đèn quanh đốm (bỏ phần đốm): thử vỏ dựng đứng và nằm ngang, lấy cái tốt hơn."""
        Hs, Ws = shape[:2]
        d = max(bw, bh)

        def frac(x0, y0, x1, y1):
            x0, y0 = max(0, int(x0)), max(0, int(y0))
            x1, y1 = min(Ws, int(x1)), min(Hs, int(y1))
            if x1 <= x0 or y1 <= y0:
                return 0.0
            total = (x1 - x0) * (y1 - y0)
            dark = ii[y1, x1] - ii[y0, x1] - ii[y1, x0] + ii[y0, x0]
            # trừ phần đốm sáng (không tối) khỏi mẫu số
            blob = bw * bh
            return float(dark) / max(1.0, total - blob)

        cx, cy = bx + bw / 2.0, by + bh / 2.0
        half_w = 0.8 * d                          # vỏ rộng hơn đèn một chút
        # đứng: đèn sáng có thể ở trên, giữa hoặc dưới -> lấy dải cao 2 đường kính về mỗi phía
        vert = max(frac(cx - half_w, cy - 2.4 * d, cx + half_w, cy + 0.8 * d),
                   frac(cx - half_w, cy - 0.8 * d, cx + half_w, cy + 2.4 * d),
                   frac(cx - half_w, cy - 1.6 * d, cx + half_w, cy + 1.6 * d))
        horz = max(frac(cx - 2.4 * d, cy - half_w, cx + 0.8 * d, cy + half_w),
                   frac(cx - 0.8 * d, cy - half_w, cx + 2.4 * d, cy + half_w),
                   frac(cx - 1.6 * d, cy - half_w, cx + 1.6 * d, cy + half_w))
        return min(1.0, max(vert, horz))


class LightFinder:
    """Màu đèn giao thông mỗi khung, kết hợp model AI và OpenCV.

    - Model AI (YOLO, lớp "traffic light") thấy cột đèn ở khung nào thì nhớ khung bao đó vài giây; mọi
      khung sau OpenCV đọc màu ngay trong khung bao (kể cả khung model không chạy – Pi 4 chia lượt).
    - Chưa có khung bao nào gần đây: OpenCV tự tìm, nhưng chỉ nhận đốm điểm cao, ở giữa tầm nhìn và
      lặp lại cùng chỗ, cùng màu qua `persist` khung liên tiếp (ảnh phố đông có nhiều thứ sáng màu).
      Khi tự tìm chỉ báo đỏ / vàng; đèn xanh vẫn vẽ lên video nhưng không làm thiết bị đọc "có thể đi".
    - Ban đêm (cảnh tối) không tự tìm: mọi thứ quanh đèn hậu, chữ neon, đèn đường đều tối nên không còn
      phân biệt được vỏ đèn – thử trên video chạy đêm trong phố, tự tìm báo nhầm 250/1116 khung. Ban đêm
      chỉ đọc màu trong khung bao model AI đã thấy.
    """

    def __init__(self, cfg: dict):
        oc = cfg.get("opencv") or {}
        self.enabled = bool(oc.get("enabled", True))
        self.standalone = bool(oc.get("standalone", True))
        self.hold_s = float(oc.get("hold_s", 2.5))
        self.min_score = float(oc.get("min_score", 0.6))
        self.persist = int(oc.get("persist", 3))
        # cảnh tối: độ sáng trung vị (V 0..255) dưới night_v -> đêm; trên night_v + 10 -> ngày (tránh bật tắt liên tục)
        self.night_v = float(oc.get("night_v", 50))
        self.night_standalone = bool(oc.get("night_standalone", False))
        self.night = False
        self.center_band = cfg.get("center_band", [0.15, 0.85])
        self.min_h = float(cfg.get("min_height_frac", 0.025))
        # tự tìm: chỉ đèn đủ gần (đốm từ 8 px ở khung 1280 – khoảng 30 m trở lại) và có bóng tắt bên cạnh
        self.cv = CvLightDetector(roi=tuple(oc.get("roi", [0.0, 0.0, 1.0, 0.5])),
                                  min_diam_px=float(oc.get("min_diam_px", 8.0)), need_sibling=True)
        self.box_cv = CvLightDetector(roi=(0.0, 0.0, 1.0, 1.0), min_diam_px=2.0, max_diam_frac=0.7,
                                      min_dark=0.2, min_score=0.15)
        self._yolo: list[tuple[tuple, float]] = []      # (khung bao, lúc thấy)
        self._extra: list[tuple[tuple, float]] = []     # cột đèn model biển báo thấy (giữ riêng, không bị thay)
        self._cands: list[dict] = []                    # ứng viên OpenCV tự tìm, đang đếm số khung liên tiếp
        self._blockers: tuple[list, float] = ([], 0.0)  # khung người / xe gần nhất và lúc thấy
        self.last_ms = 0.0

    # ---------------- đọc màu trong một khung bao ----------------
    def _color_in(self, frame, box) -> str:
        from .traffic_light import classify_light_color
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = box
        pw, ph = 0.25 * (x2 - x1), 0.1 * (y2 - y1)
        crop = frame[max(0, int(y1 - ph)):min(H, int(y2 + ph)), max(0, int(x1 - pw)):min(W, int(x2 + pw))]
        if crop.size == 0:
            return "unknown"
        blobs = self.box_cv(crop)
        if blobs:
            return blobs[0].color
        color, _ = classify_light_color(crop)          # cách cũ: tỉ lệ điểm sáng đúng màu
        return color

    def update(self, frame, ts: float, yolo_boxes=None, blockers=None, extra_boxes=None):
        """yolo_boxes: list khung bao "traffic light" nếu model vừa chạy ở khung này, None nếu không chạy.
        blockers: khung bao người / xe model vừa thấy (None nếu không chạy) – OpenCV tự tìm bỏ đốm nằm trong đó.
        extra_boxes: cột đèn model khác (model biển báo) vừa thấy – thêm vào, không thay khung của model chính.
        Trả về (danh sách (khung, màu) để vẽ, màu đèn chính | None, có_kết_quả_mới)."""
        import time
        t0 = time.perf_counter()
        H, W = frame.shape[:2]
        lo, hi = self.center_band
        if yolo_boxes is not None:
            self._yolo = [(b, ts) for b in yolo_boxes]
        for b in extra_boxes or ():
            self._extra = [(o, t) for o, t in self._extra if _iou(o, b) < 0.3] + [(tuple(b), ts)]
        self._yolo = [(b, t) for b, t in self._yolo if ts - t <= self.hold_s]
        self._extra = [(b, t) for b, t in self._extra if ts - t <= self.hold_s]
        boxes_held = self._yolo + [(b, t) for b, t in self._extra if all(_iou(b, o) < 0.3 for o, _ in self._yolo)]
        if blockers is not None:
            self._blockers = (list(blockers), ts)
        elif ts - self._blockers[1] > 0.6:             # người, xe di chuyển: chỉ nhớ khoảng nửa giây
            self._blockers = ([], ts)
        if not self.enabled:                            # chỉ dùng model: có kết quả mới khi model chạy
            if yolo_boxes is None:
                return None, None, False
            from .traffic_light import classify_light_color
            out = []
            for b in yolo_boxes:
                c, _ = classify_light_color(frame[max(0, int(b[1])):int(b[3]), max(0, int(b[0])):int(b[2])])
                out.append((b, c))
            return out, self._main(out, W, H), True
        if boxes_held:
            out = [(b, self._color_in(frame, b)) for b, _ in boxes_held]
            self.last_ms = (time.perf_counter() - t0) * 1000.0
            return out, self._main(out, W, H), True
        if not self.standalone:
            return [], None, True
        if not self.night_standalone and self._is_night(frame):
            self._cands = []
            self.last_ms = (time.perf_counter() - t0) * 1000.0
            return [], None, True
        blk = self._blockers[0]
        found = [b for b in self.cv(frame) if b.score >= self.min_score
                 and lo * W <= (b.box[0] + b.box[2]) / 2 <= hi * W
                 and not self._inside_any(b, blk)]
        tol = 0.04 * W
        keep = []
        for b in found:
            cx, cy = (b.box[0] + b.box[2]) / 2, (b.box[1] + b.box[3]) / 2
            prev = next((c for c in self._cands if c["color"] == b.color
                         and abs(c["cx"] - cx) <= tol and abs(c["cy"] - cy) <= tol), None)
            n = prev["n"] + 1 if prev else 1
            keep.append({"cx": cx, "cy": cy, "color": b.color, "n": n, "blob": b})
        self._cands = keep
        ok = sorted((c for c in keep if c["n"] >= self.persist), key=lambda c: -c["blob"].score)
        out = [(self._housing_box(c["blob"]), c["color"]) for c in ok[:3]]
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        # tự tìm chỉ báo đỏ / vàng: câu "Đèn xanh, có thể đi" chỉ đọc khi model AI đã thấy đúng cột đèn
        main = next((c for _, c in out if c != "green"), None)
        return out, main, True

    @staticmethod
    def _inside_any(b: LightBlob, boxes) -> bool:
        cx, cy = (b.box[0] + b.box[2]) / 2, (b.box[1] + b.box[3]) / 2
        return any(x1 <= cx <= x2 and y1 <= cy <= y2 for x1, y1, x2, y2 in boxes)

    def _is_night(self, frame) -> bool:
        small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
        med = float(np.median(small.max(axis=2)))          # V của HSV = max(B, G, R)
        if self.night:
            self.night = med < self.night_v + 10
        else:
            self.night = med < self.night_v
        return self.night

    def _main(self, boxes, W, H):
        lo, hi = self.center_band
        best, best_h = None, 0.0
        for (x1, y1, x2, y2), color in boxes:
            h, cx = y2 - y1, (x1 + x2) / 2
            if color in HUES and h >= self.min_h * H and lo * W <= cx <= hi * W and h > best_h:
                best, best_h = color, h
        return best

    @staticmethod
    def _housing_box(b: LightBlob):
        """Khung vẽ trên video: cỡ cả cột đèn ước theo đốm sáng."""
        x1, y1, x2, y2 = b.box
        d = max(x2 - x1, y2 - y1)
        cx = (x1 + x2) / 2
        return (cx - 0.8 * d, y1 - 0.4 * d, cx + 0.8 * d, y2 + 0.4 * d)
