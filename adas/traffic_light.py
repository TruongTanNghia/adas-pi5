"""Nhận màu đèn giao thông từ ảnh cắt (HSV) + xác nhận qua nhiều khung."""
from __future__ import annotations

from collections import Counter, deque

import cv2
import numpy as np


def classify_light_color(crop: np.ndarray) -> tuple[str, float]:
    """Trả về ('red'|'yellow'|'green'|'unknown', tỉ lệ điểm ảnh sáng đúng màu)."""
    if crop is None or crop.size == 0 or crop.shape[0] < 4 or crop.shape[1] < 2:
        return "unknown", 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    bright = (v >= 120) & (s >= 90)
    masks = {
        "red": bright & ((h <= 10) | (h >= 160)),
        "yellow": bright & (h >= 15) & (h <= 35),
        "green": bright & (h >= 40) & (h <= 95),
    }
    total = float(h.size)
    scores = {k: float(m.sum()) / total for k, m in masks.items()}
    best = max(scores, key=scores.get)
    if scores[best] < 0.03:
        return "unknown", scores[best]
    return best, scores[best]


class LightStateTracker:
    """Bầu chọn đa số trong N khung gần nhất để tránh nhấp nháy."""

    def __init__(self, confirm_frames: int = 3):
        self.hist: deque[str] = deque(maxlen=max(1, confirm_frames) * 2 - 1)
        self.state: str | None = None

    def update(self, color: str | None) -> tuple[str | None, str | None]:
        """Trả về (trạng thái hiện tại, trạng thái trước nếu vừa đổi)."""
        self.hist.append(color or "none")
        cnt = Counter(self.hist).most_common(1)[0]
        new = None if cnt[0] in ("none", "unknown") else cnt[0]
        if cnt[1] < (self.hist.maxlen // 2 + 1):
            return self.state, None
        if new != self.state:
            prev, self.state = self.state, new
            return self.state, prev or "none"
        return self.state, None
