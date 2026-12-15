"""Tra cứu ý nghĩa biển báo (QCVN 41:2019/BGTVT) và xác nhận biển qua nhiều khung.

Tên lớp của model biển báo tuỳ bộ dữ liệu (P.102, 'P-127-50', 'No entry',
'speed_limit_60'...). SignCatalog chuẩn hoá và tra theo thứ tự:
  1. khớp đúng mã / bí danh   2. khớp tiền tố mã dài nhất (P.127-50 -> P.127)
  3. luật từ khoá               4. không rõ -> hiển thị tên lớp gốc
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .detector import Detection
from .vi_text import fold


def norm_code(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(name))


@dataclass
class SignInfo:
    code: str
    name: str
    type: str = "unknown"          # prohibitory | warning | mandatory | info | speed_limit | end_limit | unknown
    speak: str | None = None
    value: int | None = None       # tốc độ (km/h) với biển hạn chế tốc độ
    raw_label: str = ""

    @property
    def key(self) -> str:
        return f"{self.code}:{self.value}" if self.value else self.code

    def speech(self) -> str | None:
        from .vi_text import number_to_words
        if self.type == "speed_limit":
            if self.value:
                return f"Tốc độ tối đa {number_to_words(self.value)} ki lô mét trên giờ"
            return self.speak or "Biển hạn chế tốc độ"
        return self.speak

    def to_dict(self) -> dict:
        return {"code": self.code, "name": self.name, "type": self.type, "value": self.value,
                "label": self.raw_label}


def _parse_speed(label: str, code: str) -> int | None:
    nums = [int(x) for x in re.findall(r"\d+", label)]
    code_nums = re.findall(r"\d+", code)
    if code_nums and int(code_nums[0]) in nums:
        nums.remove(int(code_nums[0]))
    cands = [n for n in nums if 5 <= n <= 150 and n % 5 == 0]
    return cands[-1] if cands else None


class SignCatalog:
    def __init__(self, path: str | Path | None = None, data: dict | None = None):
        if data is None:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        self.entries: dict[str, dict] = {}
        for code, info in (data.get("signs") or {}).items():
            info = dict(info or {})
            info.setdefault("type", "unknown")
            self.entries[norm_code(code)] = {"code": code, **info}
        self.aliases = {fold(k): v for k, v in (data.get("aliases") or {}).items()}
        self.keywords = [(([fold(m) for m in rule["match"]]), rule["code"])
                         for rule in (data.get("keywords") or [])]
        self._cache: dict[str, SignInfo] = {}

    def _from_entry(self, entry: dict, label: str) -> SignInfo:
        info = SignInfo(code=entry["code"], name=entry.get("name", entry["code"]),
                        type=entry.get("type", "unknown"), speak=entry.get("speak"), raw_label=label)
        if info.speak is None and info.type in ("prohibitory", "info"):
            info.speak = f"Biển {info.name[:1].lower()}{info.name[1:]}"
        elif info.speak is None and info.type == "warning":
            info.speak = f"Chú ý, {info.name[:1].lower()}{info.name[1:]}"
        elif info.speak is None and info.type in ("mandatory", "end_limit"):
            info.speak = info.name
        if info.type == "speed_limit":
            info.value = entry.get("value") or _parse_speed(label, entry["code"])
        return info

    def lookup(self, label: str) -> SignInfo:
        if label in self._cache:
            return self._cache[label]
        info = self._lookup(label)
        self._cache[label] = info
        return info

    def _lookup(self, label: str) -> SignInfo:
        n = norm_code(label)
        if n in self.entries:
            return self._from_entry(self.entries[n], label)
        f = fold(label)
        if f in self.aliases and norm_code(self.aliases[f]) in self.entries:
            return self._from_entry(self.entries[norm_code(self.aliases[f])], label)
        # tiền tố mã dài nhất: 'p12750' -> 'p127'
        best = None
        for k in self.entries:
            if len(k) >= 3 and n.startswith(k) and k[0].isalpha() and any(ch.isdigit() for ch in k):
                if best is None or len(k) > len(best):
                    best = k
        if best:
            return self._from_entry(self.entries[best], label)
        for words, code in self.keywords:
            if any(w and (f" {w} " in f" {f} ") for w in words):
                entry = self.entries.get(norm_code(code))
                if entry:
                    return self._from_entry(entry, label)
        return SignInfo(code=label, name=label, raw_label=label)


def lookalike_group(info: SignInfo) -> str | None:
    """Nhóm biển trông gần giống nhau, model hay đọc lẫn khi biển nhỏ / mờ."""
    if info.type == "speed_limit":
        return "speed"
    if info.code.startswith(("P.130", "P.131")):
        return "parking"
    if info.code.startswith(("P.123", "P.124")):
        return "turn"
    return None


def _iou(a: Detection, b: Detection) -> float:
    w = min(a.x2, b.x2) - max(a.x1, b.x1)
    h = min(a.y2, b.y2) - max(a.y1, b.y1)
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / (a.w * a.h + b.w * b.h - w * h)


@dataclass
class _SignTrack:
    info: SignInfo
    hits: deque = field(default_factory=deque)      # (số thứ tự lần suy luận, độ tin cậy)
    last_seen: float = 0.0
    last_conf: float = 0.0
    box: tuple | None = None
    confirmed: bool = False
    matched: bool = False        # nhận bằng cách so với hình biển chuẩn (sign_match) – chắc hơn model


class SignTracker:
    """Một biển chỉ được xác nhận khi xuất hiện >= confirm_hits trong confirm_window lần suy luận.

    Cùng một biển mà lúc đọc 60 lúc đọc 80 (hoặc lúc cấm đỗ, lúc cấm dừng và đỗ): chỉ xác nhận loại có tổng độ
    tin cậy trội hẳn (>= lookalike_ratio lần), còn ngang nhau thì chờ thêm khung chứ không đọc bừa."""

    lookalike_ratio = 1.5
    min_mean_conf = 0.5

    def __init__(self, catalog: SignCatalog, confirm_hits: int = 3, confirm_window: int = 5,
                 hold_s: float = 6.0, repeat_s: float = 30.0, low_speed_kmh: int = 30,
                 low_speed_min_conf: float = 0.8, instant_conf: float | None = None):
        self.catalog = catalog
        # máy chậm (Pi 4: vài giây mới có 1 lần suy luận biển): một lần model rất chắc là đủ, không chờ lần sau
        self.instant_conf = instant_conf
        self.low_speed_kmh, self.low_speed_min_conf = low_speed_kmh, low_speed_min_conf
        self.confirm_hits, self.confirm_window = confirm_hits, confirm_window
        self.hold_s, self.repeat_s = hold_s, repeat_s
        self.frame_no = 0
        self.tracks: dict[str, _SignTrack] = {}
        self.announced: dict[str, float] = {}
        self.speed_limit: int | None = None
        self.speed_limit_ts: float = 0.0

    def update(self, dets: list[Detection], ts: float | None = None, advance: bool = True) -> list[SignInfo]:
        """advance=False: kết quả của bộ so mẫu (chạy dày hơn model nhiều lần) – chỉ cộng thêm lần thấy, không
        làm trôi cửa sổ "2 trong 3 lần" đang tính cho model."""
        ts = time.monotonic() if ts is None else ts
        if advance:
            self.frame_no += 1
        seen: dict[str, tuple[SignInfo, Detection]] = {}
        kept: list[Detection] = []
        for d in sorted(dets, key=lambda d: -d.conf):
            if any(_iou(d, k) > 0.6 for k in kept):
                continue                     # một biển bị gán 2 loại trong cùng khung -> giữ loại chắc hơn
            kept.append(d)
        for d in kept:
            info = self.catalog.lookup(d.label)
            if "matched" not in d.extra and self._known_by_match(d, info, ts):
                continue                     # biển này bộ so mẫu đã đọc rồi, model gọi tên khác thì bỏ
            if (info.type == "speed_limit" and info.value and info.value < self.low_speed_kmh
                    and d.conf < self.low_speed_min_conf):
                continue                     # 10 / 20 km/h: chỉ nhận khi model rất chắc (hay nhầm với biển cấm)
            if info.key not in seen or d.conf > seen[info.key][1].conf:
                seen[info.key] = (info, d)
        newly: list[SignInfo] = []
        for key, (info, d) in seen.items():
            tr = self.tracks.get(key)
            if tr is None or ts - tr.last_seen > self.hold_s:
                tr = self.tracks[key] = _SignTrack(info=info)
            tr.hits.append((self.frame_no, d.conf))
            tr.last_seen, tr.last_conf, tr.box = ts, d.conf, (d.x1, d.y1, d.x2, d.y2)
            tr.matched = tr.matched or "matched" in d.extra
        for key, (info, d) in seen.items():
            tr = self.tracks[key]
            # ngưỡng của model có thể để thấp cho hiện tên sớm; muốn đọc lên thì các lần thấy vẫn phải đủ chắc
            enough = len(self._recent(tr)) >= self.confirm_hits and \
                sum(c for _, c in tr.hits) >= self.min_mean_conf * self.confirm_hits
            if self.instant_conf and "matched" not in d.extra and d.conf >= self.instant_conf:
                enough = True
            if not tr.confirmed and enough and not self._disputed(key, tr, seen):
                tr.confirmed = True
                self._apply_rules(info, ts)
                last = self.announced.get(key, -1e9)
                if ts - last >= self.repeat_s:
                    self.announced[key] = ts
                    newly.append(info)
        for key in [k for k, t in self.tracks.items() if ts - t.last_seen > self.hold_s]:
            del self.tracks[key]
        return newly

    def _known_by_match(self, d: Detection, info: SignInfo, ts: float) -> bool:
        for t in self.tracks.values():
            if t.matched and t.box and t.info.key != info.key and ts - t.last_seen < 3.0:
                if _iou(d, Detection(*t.box, 1.0, -1, "")) > 0.4:
                    return True
        return False

    def _recent(self, tr: _SignTrack) -> deque:
        while tr.hits and tr.hits[0][0] <= self.frame_no - self.confirm_window:
            tr.hits.popleft()
        return tr.hits

    def _disputed(self, key: str, tr: _SignTrack, seen: dict) -> bool:
        group = lookalike_group(tr.info)
        if group is None:
            return False
        score = sum(c for _, c in tr.hits)
        for k, other in self.tracks.items():
            # hai biển cùng hiện trong một khung (ở hai chỗ) là hai biển thật, vd 80 ô tô / 60 xe tải
            if k == key or k in seen or lookalike_group(other.info) != group:
                continue
            if score < self.lookalike_ratio * sum(c for _, c in self._recent(other)):
                return True
        return False

    def _apply_rules(self, info: SignInfo, ts: float) -> None:
        if info.type == "speed_limit" and info.value:
            self.speed_limit, self.speed_limit_ts = info.value, ts
        elif info.type == "end_limit":
            self.speed_limit = None

    def active(self) -> list[dict]:
        out = []
        for tr in self.tracks.values():
            if tr.confirmed:
                d = tr.info.to_dict()
                d["conf"] = round(tr.last_conf, 2)
                out.append(d)
        return out

    def boxes(self, ts: float, max_age_s: float = 0.6) -> list[tuple[tuple, SignInfo, bool, float]]:
        return [(t.box, t.info, t.confirmed, t.last_conf) for t in self.tracks.values()
                if t.box and ts - t.last_seen <= max_age_s]
