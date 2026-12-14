"""Kho giọng đọc tạo sẵn: giọng Piper tự nhiên cho máy KHÔNG chạy được Piper (Raspberry Pi OS 32-bit).

Trên PC, tools/build_voice_pack.py đọc sẵn mọi cụm trong phrases() bằng Piper -> models/voices/vi_pack.zip.
Trên Pi, VoicePack tách câu cần nói thành ít cụm nhất có trong kho rồi nối lại (không cần mạng, gần như không tốn
CPU). Phần không có trong kho – thường là tên đường lạ – được giao cho bộ đọc dự phòng (espeak-ng).
"""
from __future__ import annotations

import json
import re
import unicodedata
import wave
import zipfile
from pathlib import Path

import numpy as np

from .vi_text import distance_phrase, duration_phrase, lower_first, number_to_words

RATE = 22050
GAP_S = {"": 0.03, ",": 0.14, ".": 0.30}      # nghỉ giữa hai cụm theo dấu câu đứng giữa chúng
_WORD = re.compile(r"\d+|[^\W\d_]+|[.,;:!?–-]")


def tokens(text: str) -> tuple[list[str], list[str]]:
    """Câu -> (các từ chữ thường, dấu nghỉ đứng sau mỗi từ). Số viết bằng chữ số được đổi thành chữ."""
    words: list[str] = []
    marks: list[str] = []
    for t in _WORD.findall(unicodedata.normalize("NFC", text or "").lower()):
        if t[0].isdigit():
            new = number_to_words(int(t)).split() if len(t) <= 9 else list(t)
            words += new
            marks += [""] * len(new)
        elif t[0].isalpha():
            words.append(t)
            marks.append("")
        elif marks and t != "-":
            marks[-1] = "." if t in ".!?" or marks[-1] == "." else ","
    return words, marks


def key_of(text: str) -> str:
    return " ".join(tokens(text)[0])


# ---------------- danh sách cụm cần đọc sẵn ----------------
# Tên đường hay gặp ở các thành phố Việt Nam; tên khác do bộ đọc dự phòng lo.
STREETS = """Nguyễn Huệ|Lê Lợi|Đồng Khởi|Hai Bà Trưng|Điện Biên Phủ|Võ Thị Sáu|Nguyễn Thị Minh Khai|Cách Mạng Tháng Tám
Nam Kỳ Khởi Nghĩa|Pasteur|Lê Duẩn|Tôn Đức Thắng|Nguyễn Trãi|Trần Hưng Đạo|Lý Tự Trọng|Lê Thánh Tôn|Hàm Nghi|Phạm Ngũ Lão
Nguyễn Đình Chiểu|Võ Văn Tần|Nguyễn Văn Cừ|An Dương Vương|Hùng Vương|Ba Tháng Hai|Lý Thường Kiệt|Lạc Long Quân|Âu Cơ
Trường Chinh|Cộng Hòa|Hoàng Văn Thụ|Phan Đăng Lưu|Phan Xích Long|Nguyễn Kiệm|Nguyễn Oanh|Quang Trung|Phan Văn Trị|Lê Quang Định
Lê Đức Thọ|Phạm Văn Đồng|Võ Nguyên Giáp|Xa lộ Hà Nội|Mai Chí Thọ|Võ Văn Kiệt|Nguyễn Hữu Cảnh|Nguyễn Hữu Thọ|Nguyễn Văn Linh
Huỳnh Tấn Phát|Nguyễn Tất Thành|Khánh Hội|Hoàng Diệu|Tôn Thất Thuyết|Đoàn Văn Bơ|Phan Châu Trinh|Phan Chu Trinh|Phan Bội Châu
Bạch Đằng|Xô Viết Nghệ Tĩnh|Nơ Trang Long|Đinh Bộ Lĩnh|Ung Văn Khiêm|Nguyễn Gia Trí|Nguyễn Xí|Phan Huy Ích|Tân Sơn|Tân Kỳ Tân Quý
Lũy Bán Bích|Hòa Bình|Kinh Dương Vương|Hồng Bàng|Hậu Giang|Tên Lửa|Tỉnh lộ 10|Quốc lộ 1|Quốc lộ 1A|Quốc lộ 13|Quốc lộ 22|Quốc lộ 50
Quốc lộ 51|Đại lộ Bình Dương|Nguyễn Ảnh Thủ|Tô Ký|Lê Văn Khương|Hà Huy Giáp|Lê Văn Việt|Hoàng Diệu 2|Võ Văn Ngân|Đặng Văn Bi
Kha Vạn Cân|Tô Ngọc Vân|Tô Vĩnh Diện|Đỗ Xuân Hợp|Nguyễn Duy Trinh|Lương Định Của|Trần Não|Nguyễn Thị Định|Đồng Văn Cống|Thảo Điền
Trần Quang Khải|Trần Quốc Toản|Trần Quốc Thảo|Trần Phú|Trần Nhân Tông|Trần Khát Chân|Trần Duy Hưng|Trần Thái Tông|Trần Đại Nghĩa
Lê Hồng Phong|Lê Văn Sỹ|Lê Văn Lương|Lê Trọng Tấn|Lê Lai|Lê Hoàn|Lê Thánh Tông|Lê Quý Đôn|Lê Đại Hành|Lê Văn Duyệt|Lê Văn Thọ
Nguyễn Văn Trỗi|Nguyễn Văn Đậu|Nguyễn Văn Lượng|Nguyễn Văn Nghi|Nguyễn Văn Bảo|Nguyễn Thái Sơn|Nguyễn Thái Học|Nguyễn Thái Bình
Nguyễn Công Trứ|Nguyễn Bỉnh Khiêm|Nguyễn Du|Nguyễn Chí Thanh|Nguyễn Tri Phương|Nguyễn Thiện Thuật|Nguyễn Cư Trinh|Nguyễn Xiển
Nguyễn Trọng Tuyển|Nguyễn Thượng Hiền|Nguyễn Khuyến|Nguyễn Lương Bằng|Nguyễn Văn Quá|Nguyễn Trung Trực|Nguyễn Hữu Tiến|Nguyễn Ánh
Ngô Quyền|Ngô Gia Tự|Ngô Tất Tố|Ngô Đức Kế|Đinh Tiên Hoàng|Lý Thái Tổ|Lý Chính Thắng|Lý Nam Đế|Bà Triệu|Bà Huyện Thanh Quan
Tôn Thất Tùng|Cao Thắng|Cao Bá Quát|Bùi Viện|Bùi Thị Xuân|Bùi Đình Túy|Bùi Hữu Nghĩa|Đào Duy Anh|Đào Tấn|Đào Duy Từ|Đống Đa
Hồ Tùng Mậu|Hồ Văn Huê|Hồ Học Lãm|Hoàng Hoa Thám|Hoàng Quốc Việt|Hoàng Sa|Trường Sa|Huỳnh Văn Bánh|Huỳnh Thúc Kháng|Phùng Hưng
Phan Đình Phùng|Phan Đình Giót|Phạm Ngọc Thạch|Phạm Văn Hai|Phạm Hùng|Phạm Thế Hiển|Phạm Văn Chiêu|Dương Bá Trạc|Dương Quảng Hàm
Tạ Quang Bửu|Tân Hòa Đông|Tân Phú|Trịnh Đình Trọng|Trương Định|Trương Công Định|Thống Nhất|Tây Sơn|Thái Hà|Thái Phiên|Thành Thái
Tố Hữu|Giải Phóng|Giảng Võ|Kim Mã|Cầu Giấy|Xuân Thủy|Láng|Láng Hạ|Đại Cồ Việt|Khuất Duy Tiến|Vành đai 2|Vành đai 3|Vành đai 4
Ngã tư Sở|Minh Khai|Hai Mươi Chín Tháng Ba|Ba Mươi Tháng Tư|Hai Tháng Chín|Chu Văn An|Chế Lan Viên|Châu Văn Liêm|Ký Con|Calmette
Yersin|Alexandre de Rhodes|Công xã Paris|Song Hành|Tản Đà|Thuận Kiều|Tùng Thiện Vương|Út Tịch|Yên Thế|Bình Long|Bình Quới
Cống Quỳnh|Đề Thám|Cô Giang|Cô Bắc|Đặng Văn Ngữ|Đặng Thai Mai|Đặng Thùy Trâm|Đông Du|Mạc Đĩnh Chi|Mạc Thị Bưởi|Sư Vạn Hạnh
Cao tốc Thành phố Hồ Chí Minh Long Thành Dầu Giây|Cao tốc Bắc Nam"""


def street_names() -> list[str]:
    return [s.strip() for line in STREETS.splitlines() for s in line.split("|") if s.strip()]


def _distances_near() -> list[str]:
    return list(dict.fromkeys(distance_phrase(m) for m in [*range(10, 100, 10), *range(100, 1000, 50),
                                                           *range(1000, 2100, 100)]))


def _nav_instructions() -> list[str]:
    """Mọi câu chỉ đường của OSRM, có và không có tên đường (tên đường để trống, ghép sau)."""
    from .osm_nav import TURN_TEXT, osrm_instruction

    out = []
    types = ["turn", "depart", "arrive", "roundabout", "exit roundabout", "roundabout turn", "merge", "on ramp",
             "off ramp", "fork", "end of road", "new name", "continue"]
    for typ in types:
        for mod in TURN_TEXT:
            for extra in ([{"exit": n} for n in (None, *range(1, 9))] if typ == "roundabout" else
                          [{"bearing_after": b} for b in range(0, 360, 45)] if typ == "depart" else [{}]):
                for name in ("", "@"):
                    s = osrm_instruction({"maneuver": {"type": typ, "modifier": mod, **extra}, "name": name})[0]
                    out.append(s.replace("@", "").strip())
    return list(dict.fromkeys(out))


def phrases(signs_yaml=None, labels=()) -> list[str]:
    """Mọi cụm mà phần mềm có thể nói. Lấy từ chính các hàm tạo câu -> đổi câu ở đâu thì kho đổi theo
    (tests/test_voice_pack.py báo khi có câu chưa có trong kho)."""
    from . import alerts, road_alerts
    from .config import resolve_path
    from .pointdb import POINT_TYPES, AlertPoint
    from .signs import SignCatalog

    out: list[str] = [
        *alerts.PREWARM, *alerts.PREWARM_COLLISION,
        "Xin chào, đây là thiết bị hỗ trợ lái xe.", "Bắt đầu dẫn đường. Quãng đường", "Bạn sắp đến nơi",
        "Đã cập nhật lộ trình mới.", "Điểm đến sẽ ở bên phải", "Điểm đến sẽ ở bên trái", "nữa là đến nơi", "Phía trước",
        "Đi tiếp tới điểm đến",
    ]
    speeds = range(5, 125, 5)
    for v in speeds:
        out += [alerts.overspeed_text(2, v), alerts.overspeed_text(3, v)]

    near = _distances_near()
    out += [f"Phía trước {d}" for d in near] + [f"Sau {d}," for d in near]
    out += [f"Còn {d} nữa là đến nơi" for d in near]
    out += [f"{d}," for d in near]
    out += [f"{distance_phrase(m * 100)}," for m in range(1, 100)]                 # quãng đường tới 10 km: lẻ 0,1 km
    out += [f"{number_to_words(n)} ki lô mét," for n in range(10, 100)]
    out += [f"lẻ {number_to_words(n)} ki lô mét," for n in range(1, 10)]
    out += [f"{number_to_words(n * 100)} ki lô mét," for n in range(1, 10)]
    out += [number_to_words(n * 100) for n in range(1, 10)] + ["một nghìn", "một nghìn không trăm"]
    out += [f"khoảng {duration_phrase(60 * m)}" for m in range(1, 60)]
    out += [f"khoảng {number_to_words(h)} giờ" for h in range(1, 25)]
    out += [f"{number_to_words(m)} phút" for m in range(1, 60)]
    out += [number_to_words(n) for n in range(0, 100)]

    cat = SignCatalog(signs_yaml or resolve_path("data/signs_vi.yaml"))
    infos = [cat.lookup(x) for x in [*labels, *(e["code"] for e in cat.entries.values())]]
    out += [s for i in infos if (s := i.speech())]
    for v in speeds:
        out.append(cat.lookup(f"Speed limit {v}km/h").speech())

    def point(t, name="", value=None, code=""):
        return road_alerts.point_phrase(AlertPoint(type=t, lat=0.0, lon=0.0, name=name, value=value, code=code))

    for t in POINT_TYPES:
        out.append(point(t))
        out.append(f"Đã lưu {lower_first(POINT_TYPES[t])}")
        if t in ("speed_limit", "speed_camera"):
            out += [point(t, value=v) for v in speeds]
    out += [point(i.type, name=i.name, code=i.code) for i in infos if i.type in ("prohibitory", "warning", "mandatory")]

    out += _nav_instructions()
    out += street_names() + ["đường", "đường số", "đường tỉnh", "quốc lộ", "tỉnh lộ", "hẻm", "ngõ", "phố", "đại lộ",
                             "cầu", "cầu vượt", "hầm", "cao tốc"]
    uniq: dict[str, str] = {}
    for s in out:
        if s and key_of(s):
            uniq.setdefault(key_of(s), s)
    return list(uniq.values())


# ---------------- âm thanh ----------------
def ulaw_encode(x: np.ndarray) -> bytes:
    """PCM float -1..1 -> µ-law 8 bit (nhỏ bằng nửa WAV, giải mã chỉ bằng một phép tra bảng)."""
    y = np.sign(x) * np.log1p(255.0 * np.abs(np.clip(x, -1, 1))) / np.log(256.0)
    return np.round((y + 1.0) * 127.5).astype(np.uint8).tobytes()


_ULAW = None


def ulaw_decode(data: bytes) -> np.ndarray:
    global _ULAW
    if _ULAW is None:
        y = np.arange(256, dtype=np.float32) / 127.5 - 1.0
        _ULAW = (np.sign(y) * (np.power(256.0, np.abs(y)) - 1.0) / 255.0).astype(np.float32)
        _ULAW[127:129] = 0.0                # hai mức sát 0 -> im lặng hẳn, không xì nền
    return _ULAW[np.frombuffer(data, np.uint8)]


def level(x: np.ndarray, rms: float = 0.13, peak: float = 0.95) -> np.ndarray:
    """Cân âm lượng theo phần có tiếng để các cụm nối nhau nghe đều, và đủ to khi xe chạy."""
    voiced = x[np.abs(x) > 0.02]
    if not voiced.size:
        return x
    return np.clip(x * (rms / float(np.sqrt(np.mean(voiced ** 2)))), -peak, peak).astype(np.float32)


def trim(x: np.ndarray, thr: float = 0.008, pad_s: float = 0.09, rate: int = RATE) -> np.ndarray:
    """Cắt im lặng hai đầu. Chừa 90 ms: âm đầu "b", "đ" rất nhỏ, cắt sát thì "biển" nghe thành "điển"."""
    loud = np.flatnonzero(np.abs(x) > thr)
    if not loud.size:
        return x
    pad = int(pad_s * rate)
    y = x[max(0, loud[0] - pad):loud[-1] + pad].copy()
    n = min(int(0.008 * rate), len(y) // 2)
    if n:
        y[:n] *= np.linspace(0, 1, n)       # vuốt hai đầu: nối không bị "tách"
        y[-n:] *= np.linspace(1, 0, n)
    return y


def read_wav(path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        rate, ch, sw = wf.getframerate(), wf.getnchannels(), wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"WAV {8 * sw} bit chưa hỗ trợ")
    x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(1)
    if rate != RATE:
        x = np.interp(np.arange(0, len(x), rate / RATE), np.arange(len(x)), x).astype(np.float32)
    return x


def write_wav(path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


class VoicePack:
    def __init__(self, path):
        self.zip = zipfile.ZipFile(Path(path))
        meta = json.loads(self.zip.read("index.json").decode("utf-8"))
        if meta.get("rate") != RATE:
            raise ValueError("kho giọng khác tần số lấy mẫu")
        self.index: dict[str, str] = meta["clips"]
        self.version: str = meta.get("version", "")
        self._max = max((k.count(" ") + 1 for k in self.index), default=0)

    def clip(self, key: str) -> np.ndarray:
        return ulaw_decode(self.zip.read(self.index[key]))

    def split(self, words: list[str]) -> list[tuple[int, int, bool]]:
        """Chia câu thành [(đầu, cuối, có trong kho)]: ít từ phải đọc dự phòng nhất, rồi ít mối nối nhất."""
        n = len(words)
        best: list[tuple] = [(0, 0, None)] * (n + 1)       # (từ thiếu, số cụm, (cuối cụm, có trong kho))
        for i in range(n - 1, -1, -1):
            miss, parts, nxt = best[i + 1]
            joined = nxt is not None and not nxt[1]        # các từ thiếu liền nhau là một cụm
            choice = (miss + 1, parts + (0 if joined else 1), (nxt[0] if joined else i + 1, False))
            for j in range(min(n, i + self._max), i, -1):
                if " ".join(words[i:j]) in self.index:
                    cand = (best[j][0], best[j][1] + 1, (j, True))
                    if cand[:2] < choice[:2]:
                        choice = cand
            best[i] = choice
        out, i = [], 0
        while i < n:
            j, ok = best[i][2]
            out.append((i, j, ok))
            i = j
        return out


class PackEngine:
    """Bộ đọc cho Speaker: ghép cụm có sẵn, phần lạ nhờ `fallback` (espeak-ng) đọc."""

    def __init__(self, pack_path, fallback=None, volume: float = 1.0):
        self.pack = VoicePack(pack_path)
        self.fallback = fallback
        self.volume = float(volume)
        self.name = "giọng có sẵn" + (f" + {fallback.name}" if fallback else "")
        self.cache_tag = f"pack-{self.pack.version}-{self.volume}-{getattr(fallback, 'name', '')}"

    def render(self, text: str, path: Path) -> bool:
        words, marks = tokens(text)
        parts = self.pack.split(words)
        missing = sum(b - a for a, b, ok in parts if not ok)
        if not words or missing * 2 > len(words):          # câu gần như lạ hoàn toàn: một giọng cho dễ nghe
            return bool(self.fallback and self.fallback.render(text, path))
        chunks = []
        for a, b, ok in parts:
            if ok:
                x = self.pack.clip(" ".join(words[a:b]))
            elif self.fallback:
                tmp = path.with_suffix(".part.wav")
                try:
                    self.fallback.render(" ".join(words[a:b]), tmp)
                    x = trim(level(read_wav(tmp)))
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                continue
            chunks.append(x)
            chunks.append(np.zeros(int(GAP_S[marks[b - 1]] * RATE), np.float32))
        if not chunks:
            return False
        tmp = path.with_suffix(".tmp")
        # 60 ms im lặng đầu câu: loa Bluetooth / HDMI hay nuốt mất âm đầu
        write_wav(tmp, np.concatenate([np.zeros(int(0.06 * RATE), np.float32), *chunks]) * self.volume)
        tmp.replace(path)
        return True
