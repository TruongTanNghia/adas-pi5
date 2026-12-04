"""Gom mọi sự kiện (quá tốc độ, điểm cảnh báo phía trước, biển báo, đèn đỏ, va chạm, dẫn đường)
-> giọng nói + nhật ký UI.

Mỗi loại cảnh báo có thời gian chờ (cooldown) riêng để không nói liên tục.
Ưu tiên (số nhỏ đọc trước, mức 0 cắt ngang câu đang đọc):
  0 va chạm nguy hiểm | 1 quá tốc độ >10 km/h, cảnh báo va chạm | 2 quá tốc độ >5 km/h, điểm cảnh báo 200 m,
  đèn đỏ, sắp rẽ | 3 điểm cảnh báo 500 m, chỉ đường | 4 biển báo camera thấy | 5 thông tin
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
DANGER_TEXT = {"pedestrian": "Nguy hiểm! Có người phía trước, phanh ngay!"}
DANGER_DEFAULT = "Nguy hiểm! Phanh ngay!"

OVERSPEED_DEFAULTS = {
    "show_kmh": 1.0,          # vượt 1–5 km/h: chỉ hiện chữ
    "voice_kmh": 5.0,         # vượt > 5 km/h: đọc cảnh báo
    "beep_kmh": 10.0,         # vượt > 10 km/h: beep + đọc
    "hysteresis_kmh": 1.0,    # hạ mức chỉ khi đã giảm thêm 1 km/h (tránh nhấp nháy quanh ngưỡng)
    "hold_s": 1.5,            # phải vượt liên tục bấy lâu mới đọc (lọc nhiễu tốc độ GPS)
    "voice_cooldown_s": 20.0, # nhắc lại mức "đọc" sau 20 s nếu vẫn quá tốc độ
    "beep_cooldown_s": 8.0,   # nhắc lại mức "beep" sau 8 s
}


def overspeed_text(level: int, limit: int) -> str:
    if level >= 3:
        return f"Quá tốc độ! Giảm tốc độ ngay. Tốc độ tối đa {number_to_words(limit)}"
    return f"Bạn đã chạy quá tốc độ. Tốc độ tối đa {number_to_words(limit)}"


PREWARM = [
    "Hệ thống cảnh báo giao thông đã sẵn sàng", "Đèn đỏ phía trước", "Đèn xanh, có thể đi",
    "Bạn đã đến nơi.", "Bạn đã đi lệch lộ trình. Đang tính lại đường.",
] + [overspeed_text(lv, v) for v in (40, 50, 60, 80) for lv in (2, 3)]
PREWARM_COLLISION = list(WARN_TEXT.values()) + list(DANGER_TEXT.values()) + [DANGER_DEFAULT]


class AlertManager:
    def __init__(self, cfg: dict, speaker=None, risk_cfg: dict | None = None):
        self.cfg = cfg
        self.risk_cfg = risk_cfg or {}
        self.speaker = speaker
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self.log: deque = deque(maxlen=20)
        self.os_cfg = {**OVERSPEED_DEFAULTS, **(cfg.get("overspeed") or {})}
        self.overspeed = {"level": 0, "over_kmh": 0.0, "limit": None}
        self._os_level = 0
        self._os_since: float | None = None
        self._os_spoken_level = 0
        self._os_spoken_at = -1e9
        self._os_limit: int | None = None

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
            self.notify("danger", DANGER_TEXT.get(h.group, DANGER_DEFAULT), level="danger", priority=0,
                        cooldown_s=self.cfg["danger_cooldown_s"], ttl_s=2.0, beep=True, now=now)
        else:
            text = WARN_TEXT.get(h.group, "Chú ý phía trước")
            self.notify(f"warn:{h.group}", text, level="warn", priority=1,
                        cooldown_s=self.cfg["warn_cooldown_s"], ttl_s=2.5, now=now)

    # -------- biển báo --------
    def on_sign(self, info, speak_unknown=False, speak=True, now=None):
        """speak=False: biển đã được báo trước từ CSDL -> chỉ ghi nhật ký, không đọc lại."""
        text = info.speech()
        if not speak or (not text and not speak_unknown):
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

    # -------- quá tốc độ: 3 mức --------
    def _raw_level(self, over: float) -> int:
        c = self.os_cfg
        if over > c["beep_kmh"]:
            return 3
        if over > c["voice_kmh"]:
            return 2
        if over >= c["show_kmh"]:
            return 1
        return 0

    def check_overspeed(self, speed_kmh: float | None, limit: int | None, now=None) -> int:
        """Trả về mức quá tốc độ: 0 không | 1 hiện chữ | 2 đọc cảnh báo | 3 beep + đọc.

        Chống lặp: chỉ đọc khi lên mức cao hơn mức đã đọc, hoặc hết cooldown của mức hiện tại;
        giới hạn tốc độ đổi -> được đọc lại ngay; về dưới giới hạn -> đặt lại.
        """
        now = time.monotonic() if now is None else now
        c = self.os_cfg
        if speed_kmh is None or not limit:
            self._os_level, self._os_since, self._os_spoken_level = 0, None, 0
            self.overspeed = {"level": 0, "over_kmh": 0.0, "limit": limit}
            return 0
        if limit != self._os_limit:
            self._os_limit, self._os_spoken_level = limit, 0
        over = speed_kmh - limit
        lvl = self._raw_level(over)
        if lvl < self._os_level:      # trễ khi hạ mức
            lvl = min(self._os_level, self._raw_level(over + c["hysteresis_kmh"]))
        self._os_level = lvl
        self.overspeed = {"level": lvl, "over_kmh": round(max(0.0, over), 1), "limit": limit}
        if lvl < 2:
            self._os_since = None
            if lvl == 0:
                self._os_spoken_level = 0
            return lvl
        if self._os_since is None:
            self._os_since = now
        if now - self._os_since < c["hold_s"]:
            return lvl
        cooldown = c["beep_cooldown_s"] if lvl >= 3 else c["voice_cooldown_s"]
        if lvl > self._os_spoken_level or now - self._os_spoken_at >= cooldown:
            self._os_spoken_level, self._os_spoken_at = lvl, now
            self.notify("overspeed", overspeed_text(lvl, limit), level="danger" if lvl >= 3 else "warn",
                        priority=1 if lvl >= 3 else 2, cooldown_s=0, ttl_s=4.0, beep=lvl >= 3, now=now)
        return lvl
