"""Bộ bám đối tượng (tracker) gọn nhẹ dựa trên IoU.

Không cần thư viện ngoài (ByteTrack/lap) – đủ cho việc ước lượng thời gian
va chạm (TTC) từ tốc độ phình to của khung bao qua các khung hình.
"""
from __future__ import annotations

import itertools
import math
from collections import deque
from dataclasses import dataclass, field

from .detector import Detection


def iou(a: Detection, b: Detection) -> float:
    ix1, iy1 = max(a.x1, b.x1), max(a.y1, b.y1)
    ix2, iy2 = min(a.x2, b.x2), min(a.y2, b.y2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Track:
    id: int
    det: Detection
    group: str
    hits: int = 1
    missed: int = 0
    first_ts: float = 0.0
    last_ts: float = 0.0
    history: deque = field(default_factory=lambda: deque(maxlen=30))  # (ts, sqrt(area), truncated)
    # Kết quả đánh giá rủi ro (risk.py điền vào)
    distance_m: float | None = None
    ttc_s: float | None = None
    in_path: bool = False
    level: int = 0

    @property
    def label(self) -> str:
        return self.det.label


class IouTracker:
    def __init__(self, iou_threshold: float = 0.3, max_missed: int = 5, history_s: float = 1.2):
        self.iou_threshold = iou_threshold
        self.max_missed = max_missed
        self.history_s = history_s
        self.tracks: list[Track] = []
        self._ids = itertools.count(1)

    def update(self, dets: list[Detection], ts: float, groups: dict[str, str],
               frame_shape: tuple[int, int] | None = None) -> list[Track]:
        """Ghép phát hiện mới với track cũ (tham lam theo IoU, cùng nhóm)."""
        H, W = (frame_shape or (0, 0))[:2]
        pairs = []
        for ti, tr in enumerate(self.tracks):
            for di, d in enumerate(dets):
                if groups.get(d.label) != tr.group:
                    continue
                v = iou(tr.det, d)
                if v >= self.iou_threshold:
                    pairs.append((v, ti, di))
        pairs.sort(reverse=True)
        used_t, used_d = set(), set()
        for v, ti, di in pairs:
            if ti in used_t or di in used_d:
                continue
            used_t.add(ti)
            used_d.add(di)
            tr = self.tracks[ti]
            tr.det = dets[di]
            tr.hits += 1
            tr.missed = 0
            tr.last_ts = ts
            self._push_history(tr, ts, W, H)
        for ti, tr in enumerate(self.tracks):
            if ti not in used_t:
                tr.missed += 1
        for di, d in enumerate(dets):
            if di in used_d:
                continue
            g = groups.get(d.label)
            if g is None:
                continue
            tr = Track(id=next(self._ids), det=d, group=g, first_ts=ts, last_ts=ts)
            self._push_history(tr, ts, W, H)
            self.tracks.append(tr)
        self.tracks = [t for t in self.tracks if t.missed <= self.max_missed]
        return [t for t in self.tracks if t.missed == 0]

    def _push_history(self, tr: Track, ts: float, W: int, H: int) -> None:
        d = tr.det
        truncated = bool(W and H and (d.x1 <= 2 or d.y1 <= 2 or d.x2 >= W - 2 or d.y2 >= H - 2))
        tr.history.append((ts, math.sqrt(max(1.0, d.w * d.h)), truncated))
        while tr.history and ts - tr.history[0][0] > self.history_s:
            tr.history.popleft()
