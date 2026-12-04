"""Đánh giá nguy cơ va chạm phía trước (Forward Collision Warning).

- Khoảng cách: mô hình camera lỗ kim  d = f_px * H_thực / h_px
- TTC (time-to-collision): từ tốc độ phình của khung bao,
  TTC ≈ 1 / (d ln(s)/dt), s = sqrt(diện tích khung) – không cần biết khoảng cách.
- Vùng làn xe phía trước (ego zone): đa giác lồi theo tỉ lệ khung hình.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .sensor import fov_of
from .tracker import Track

LEVEL_NONE, LEVEL_CAUTION, LEVEL_WARN, LEVEL_DANGER = 0, 1, 2, 3

LABEL_VI = {
    "person": "Người đi bộ", "bicycle": "Xe đạp", "motorcycle": "Xe máy", "car": "Ô tô",
    "bus": "Xe buýt", "truck": "Xe tải", "train": "Tàu hỏa", "dog": "Chó", "cat": "Mèo",
    "horse": "Ngựa", "sheep": "Cừu", "cow": "Bò", "elephant": "Voi", "bear": "Gấu",
    "zebra": "Ngựa vằn", "giraffe": "Hươu cao cổ",
}
LABEL_ASCII = {
    "person": "Nguoi", "bicycle": "Xe dap", "motorcycle": "Xe may", "car": "O to",
    "bus": "Xe buyt", "truck": "Xe tai", "train": "Tau", "dog": "Cho", "cat": "Meo",
    "horse": "Ngua", "sheep": "Cuu", "cow": "Bo",
}


GROUP_VI = {"pedestrian": "người đi bộ", "two_wheeler": "xe máy, xe đạp", "vehicle": "ô tô", "animal": "động vật"}


def watched_groups(risk_cfg: dict) -> dict[str, str]:
    """Nhãn COCO -> nhóm, chỉ giữ các nhóm cần cảnh báo (risk.watch; bỏ trống = tất cả). Tắt -> rỗng."""
    if not risk_cfg.get("enabled", False):
        return {}
    watch = set(risk_cfg.get("watch") or [])
    return {label: g for label, g in dict(risk_cfg["groups"]).items() if not watch or g in watch}


def focal_px(image_h: int, vfov_deg: float) -> float:
    return (image_h / 2.0) / math.tan(math.radians(vfov_deg) / 2.0)


def estimate_distance(box_h_px: float, real_h_m: float, f_px: float, scale: float = 1.0) -> float:
    if box_h_px <= 1:
        return float("inf")
    return scale * f_px * real_h_m / box_h_px


def estimate_ttc(history, min_samples: int = 4, min_span_s: float = 0.25,
                 min_rate: float = 0.04) -> float | None:
    """Hồi quy tuyến tính ln(s) theo t. Trả về TTC (giây) hoặc None nếu không tiến lại gần.

    history: iterable (ts, s, truncated). Bỏ qua mẫu bị cắt mép khung.
    """
    pts = [(t, math.log(s)) for t, s, trunc in history if not trunc and s > 0]
    if len(pts) < min_samples:
        return None
    t0 = pts[0][0]
    xs = [t - t0 for t, _ in pts]
    ys = [y for _, y in pts]
    if xs[-1] - xs[0] < min_span_s:
        return None
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 1e-9:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    if slope <= min_rate:
        return None
    return min(99.0, 1.0 / slope)


def zone_x_range(zone_px: list[tuple[float, float]], y: float) -> tuple[float, float] | None:
    """Giao của đường ngang y với đa giác lồi -> [x_trái, x_phải] hoặc None."""
    xs = []
    n = len(zone_px)
    for i in range(n):
        (x1, y1), (x2, y2) = zone_px[i], zone_px[(i + 1) % n]
        if (y1 <= y <= y2) or (y2 <= y <= y1):
            if abs(y2 - y1) < 1e-9:
                xs.extend([x1, x2])
            else:
                xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    if len(xs) < 2:
        return None
    return min(xs), max(xs)


def path_overlap(box, zone_px, frame_h: int) -> float:
    """Tỉ lệ chiều ngang đáy khung bao nằm trong vùng làn phía trước."""
    x1, _, x2, y2 = box
    y = min(float(y2), frame_h - 1.0)
    rng = zone_x_range(zone_px, y)
    if rng is None or x2 <= x1:
        return 0.0
    xl, xr = rng
    return max(0.0, min(x2, xr) - max(x1, xl)) / (x2 - x1)


@dataclass
class Hazard:
    id: int
    label: str
    label_vi: str
    group: str
    distance_m: float | None
    ttc_s: float | None
    in_path: bool
    level: int
    box: tuple[float, float, float, float]

    def to_dict(self) -> dict:
        return {
            "id": self.id, "label": self.label, "label_vi": self.label_vi, "group": self.group,
            "dist": None if self.distance_m is None or math.isinf(self.distance_m) else round(self.distance_m, 1),
            "ttc": None if self.ttc_s is None else round(self.ttc_s, 1),
            "in_path": self.in_path, "level": self.level,
        }


class RiskAssessor:
    def __init__(self, risk_cfg: dict, cam_cfg: dict):
        self.cfg = risk_cfg
        self.hfov, self.vfov = fov_of(cam_cfg)   # "auto" -> góc nhìn dò từ cảm biến
        self.groups: dict[str, str] = dict(risk_cfg["groups"])
        self.real_h: dict[str, float] = dict(risk_cfg["real_height_m"])
        self.real_w: dict[str, float] = dict(risk_cfg.get("real_width_m", {}))

    def zone_px(self, W: int, H: int) -> list[tuple[float, float]]:
        return [(fx * W, fy * H) for fx, fy in self.cfg["ego_zone"]]

    def distance_for(self, tr: Track, W: int, H: int) -> float | None:
        d = tr.det
        real_h = self.real_h.get(d.label)
        if real_h is None:
            return None
        f_y = focal_px(H, self.vfov)
        dist = estimate_distance(d.h, real_h, f_y, self.cfg.get("distance_scale", 1.0))
        truncated = d.y2 >= H - 2 or d.y1 <= 2
        real_w = self.real_w.get(d.label)
        if truncated and real_w:
            f_x = (W / 2.0) / math.tan(math.radians(self.hfov) / 2.0)
            dist = min(dist, estimate_distance(d.w, real_w, f_x, self.cfg.get("distance_scale", 1.0)))
        return dist

    def assess(self, tracks: list[Track], frame_shape, speed_kmh: float | None):
        H, W = frame_shape[:2]
        zone = self.zone_px(W, H)
        c = self.cfg
        speed_mps = None if speed_kmh is None else max(0.0, speed_kmh) / 3.6
        warn_dist = c["min_warn_dist_m"] if speed_mps is None else max(c["min_warn_dist_m"], speed_mps * c["headway_s"])
        danger_dist = c["min_danger_dist_m"] if speed_mps is None else max(c["min_danger_dist_m"], speed_mps * 0.8)
        min_box = c.get("min_box_px", 12)

        hazards: list[Hazard] = []
        top = LEVEL_NONE
        for tr in tracks:
            d = tr.det
            if d.h < min_box or d.w < min_box / 2:
                continue
            dist = self.distance_for(tr, W, H)
            ttc = estimate_ttc(tr.history)
            overlap = path_overlap((d.x1, d.y1, d.x2, d.y2), zone, H)
            in_path = overlap >= c["in_path_overlap"]
            dist_v = dist if dist is not None else float("inf")
            level = LEVEL_NONE
            if tr.hits >= 2:  # cần ít nhất 2 khung để tránh báo động giả
                if in_path:
                    if (ttc is not None and ttc < c["ttc_danger_s"]) or dist_v < danger_dist:
                        level = LEVEL_DANGER
                    elif (ttc is not None and ttc < c["ttc_warn_s"]) or dist_v < warn_dist:
                        level = LEVEL_WARN
                    elif dist_v < 2 * warn_dist:
                        level = LEVEL_CAUTION
                elif tr.group in ("pedestrian", "animal") and overlap > 0 and dist_v < c["side_caution_m"]:
                    level = LEVEL_CAUTION
            tr.distance_m, tr.ttc_s, tr.in_path, tr.level = dist, ttc, in_path, level
            hazards.append(Hazard(tr.id, d.label, LABEL_VI.get(d.label, d.label), tr.group, dist, ttc,
                                  in_path, level, (d.x1, d.y1, d.x2, d.y2)))
            top = max(top, level)
        hazards.sort(key=lambda h: (-h.level, h.distance_m if h.distance_m is not None else 1e9))
        return hazards, top
