"""Gom mọi sự kiện (va chạm, biển báo, đèn đỏ, quá tốc độ, dẫn đường) -> giọng nói + nhật ký UI.

Mỗi loại cảnh báo có thời gian chờ (cooldown) riêng để không nói liên tục.
Ưu tiên: 0 nguy hiểm | 1 cảnh báo va chạm | 2 đèn đỏ/quá tốc độ/sắp rẽ | 3 chỉ đường | 4 biển báo
"""
from __future__ import annotations

import threading
import time
from collections import deque

from .risk import LEVEL_DANGER, LEVEL_WARN, Hazard
from .vi_text import number_to_words

WARN_TEXT = {
    "pedestrian": "Chú ý, có người đi bộ phía trước",
    "two_wheeler": "Chú ý, có xe máy phía trước",
    "vehicle": "Giữ khoảng cách với xe phía trước",
    "animal": "Chú ý, có động vật trên đường",
}

PREWARM = list(WARN_TEXT.values()) + [
    "Nguy hiểm! Phanh ngay!", "Đèn đỏ phía trước", "Đèn xanh, có thể đi",
    "Bạn đã đến nơi.", "Bạn đã đi lệch lộ trình. Đang tính lại đường.", "Hệ thống hỗ trợ lái xe đã sẵn sàng",
]


class AlertManager:
    def __init__(self, cfg: dict, speaker=None, risk_cfg: dict | None = None):
        self.cfg = cfg
        self.risk_cfg = risk_cfg or {}
        self.speaker = speaker
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self.log: deque = deque(maxlen=20)
        self._over_since: float | None = None

    def notify(self, key: str, text: str, level: str = "info", priority: int = 5,
               cooldown_s: float = 5.0, ttl_s: float = 4.0, speak: bool = True, beep: bool = False,
               now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            if cooldown_s > 0 and now - self._last.get(key, -1e9) < cooldown_s:
                return False
            self._last[key] = now
            self.log.appendleft({"ts": time.time(), "level": level, "text": text})
        if speak and self.speaker is not None:
            self.speaker.say(text, priority=priority, ttl=ttl_s, beep=beep)
        return True

    def recent(self, n: int = 6) -> list[dict]:
        with self._lock:
            return list(self.log)[:n]

    # -------- va chạm --------
    def on_hazards(self, hazards: list[Hazard], top_level: int, speed_kmh: float | None, now=None):
        if top_level < LEVEL_WARN:
            return
        # xe đứng yên (đèn đỏ, kẹt xe) -> không đọc cảnh báo, chỉ hiển thị
        if speed_kmh is not None and speed_kmh < self.risk_cfg.get("min_active_speed_kmh", 5.0):
            return
        h = hazards[0]
        if top_level >= LEVEL_DANGER:
            self.notify("danger", "Nguy hiểm! Phanh ngay!", level="danger", priority=0,
                        cooldown_s=self.cfg["danger_cooldown_s"], ttl_s=2.0, beep=True, now=now)
        else:
            text = WARN_TEXT.get(h.group, "Chú ý phía trước")
            self.notify(f"warn:{h.group}", text, level="warn", priority=1,
                        cooldown_s=self.cfg["warn_cooldown_s"], ttl_s=2.5, now=now)

    # -------- biển báo --------
    def on_sign(self, info, speak_unknown=False, now=None):
        text = info.speech()
        if not text and not speak_unknown:
            self.notify(f"sign:{info.key}", f"Biển: {info.name}", level="sign", speak=False,
                        cooldown_s=10, now=now)
            return
        self.notify(f"sign:{info.key}", text or f"Biển báo {info.name}", level="sign", priority=4,
                    cooldown_s=10, ttl_s=5.0, now=now)

    # -------- đèn tín hiệu --------
    def on_light_change(self, new: str | None, prev: str | None, speed_kmh: float | None, now=None):
        min_spd = self.cfg["red_light_min_speed_kmh"]
        if new == "red" and (speed_kmh is None or speed_kmh >= min_spd):
            self.notify("light:red", "Đèn đỏ phía trước", level="warn", priority=2,
                        cooldown_s=self.cfg["red_light_cooldown_s"], ttl_s=3.0, now=now)
        elif new == "green" and prev == "red" and speed_kmh is not None and speed_kmh < 3:
            self.notify("light:green", "Đèn xanh, có thể đi", level="info", priority=3,
                        cooldown_s=8, ttl_s=3.0, now=now)

    # -------- quá tốc độ --------
    def check_overspeed(self, speed_kmh: float | None, limit: int | None, now=None) -> bool:
        now = time.monotonic() if now is None else now
        if speed_kmh is None or not limit:
            self._over_since = None
            return False
        over = speed_kmh > limit + self.cfg["overspeed_tolerance_kmh"]
        if not over:
            self._over_since = None
            return False
        if self._over_since is None:
            self._over_since = now
        if now - self._over_since >= 2.0:
            self.notify("overspeed",
                        f"Bạn đang chạy quá tốc độ. Tốc độ tối đa {number_to_words(limit)} ki lô mét trên giờ",
                        level="warn", priority=2, cooldown_s=self.cfg["overspeed_cooldown_s"], ttl_s=4.0, now=now)
        return True
