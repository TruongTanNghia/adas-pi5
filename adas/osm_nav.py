"""Chỉ đường miễn phí, không cần API key – dữ liệu OpenStreetMap.

- Tìm địa điểm: Nominatim (tối đa 1 yêu cầu/giây). Ưu tiên tìm quanh vị trí xe, rồi mới tìm cả nước.
- Tìm đường: OSRM (máy chủ công cộng router.project-osrm.org, hồ sơ ô tô).
- Câu hướng dẫn tiếng Việt tự sinh từ loại thao tác của OSRM; mã thao tác đặt theo kiểu Google
  (TURN_LEFT, ROUNDABOUT_RIGHT…) để giao diện và giọng đọc dùng chung với Google Routes.

Dữ liệu © OpenStreetMap contributors (ODbL). Máy chủ công cộng chỉ dành cho lưu lượng nhỏ – một thiết bị là đủ.
"""
from __future__ import annotations

import re
import threading
import time

from .geo import LatLon
from .vi_text import number_to_words

USER_AGENT = "adas-pi5/1.0 (in-car traffic warning device)"

COMPASS = ["bắc", "đông bắc", "đông", "đông nam", "nam", "tây nam", "tây", "tây bắc"]
TURN_TEXT = {
    "uturn": "quay đầu", "sharp right": "rẽ gắt sang phải", "right": "rẽ phải", "slight right": "chếch sang phải",
    "straight": "đi thẳng", "slight left": "chếch sang trái", "left": "rẽ trái", "sharp left": "rẽ gắt sang trái",
}
TURN_CODE = {
    "uturn": "UTURN_LEFT", "sharp right": "TURN_SHARP_RIGHT", "right": "TURN_RIGHT", "slight right": "TURN_SLIGHT_RIGHT",
    "straight": "STRAIGHT", "slight left": "TURN_SLIGHT_LEFT", "left": "TURN_LEFT", "sharp left": "TURN_SHARP_LEFT",
}


def compass(bearing) -> str:
    return COMPASS[int(((bearing or 0) % 360 + 22.5) // 45) % 8]


def ordinal(n: int) -> str:
    return {1: "thứ nhất", 4: "thứ tư"}.get(n, f"thứ {number_to_words(n)}")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def osrm_instruction(step: dict) -> tuple[str, str]:
    """(câu hướng dẫn tiếng Việt, mã thao tác kiểu Google) cho một bước OSRM. Thao tác nằm ở ĐẦU bước."""
    m = step.get("maneuver") or {}
    typ, mod = m.get("type", "turn"), m.get("modifier") or "straight"
    name = step.get("name") or step.get("ref") or ""
    onto = f" vào {name}" if name else ""
    turn = TURN_TEXT.get(mod, "đi tiếp")
    side = "LEFT" if "left" in mod else "RIGHT"
    if typ == "depart":
        return f"Đi về hướng {compass(m.get('bearing_after'))}" + (f" trên {name}" if name else ""), "DEPART"
    if typ == "arrive":
        return "Đến nơi", "DESTINATION"
    if typ in ("roundabout", "rotary"):
        ex = m.get("exit")
        return "Vào vòng xuyến" + (f", đi theo lối ra {ordinal(ex)}" if ex else "") + onto, f"ROUNDABOUT_{side}"
    if typ in ("exit roundabout", "exit rotary"):
        return f"Ra khỏi vòng xuyến{onto}", f"ROUNDABOUT_{side}"
    if typ == "roundabout turn":
        return f"Tại vòng xuyến, {turn}{onto}", TURN_CODE.get(mod, "STRAIGHT")
    if typ == "merge":
        return f"Nhập làn{onto}", "MERGE"
    if typ == "on ramp":
        return "Đi vào đường dẫn" + (f" lên {name}" if name else ""), f"RAMP_{side}"
    if typ == "off ramp":
        return "Đi theo lối ra" + (f" về {name}" if name else ""), f"RAMP_{side}"
    if typ == "fork":
        return f"Đi theo nhánh {'bên trái' if side == 'LEFT' else 'bên phải'}{onto}", f"FORK_{side}"
    if typ == "end of road":
        return f"Đến cuối đường, {turn}{onto}", TURN_CODE.get(mod, "STRAIGHT")
    if typ == "new name":
        return f"Đi tiếp vào {name}" if name else "Đi tiếp", "NAME_CHANGE"
    if typ in ("continue", "notification", "use lane"):
        if mod == "straight":
            return "Tiếp tục đi thẳng" + (f" trên {name}" if name else ""), "STRAIGHT"
        return _cap(turn) + (f" để đi tiếp trên {name}" if name else ""), TURN_CODE.get(mod, "STRAIGHT")
    # "turn" và loại chưa biết
    return _cap(turn) + onto, TURN_CODE.get(mod, "STRAIGHT")


# ---------------- tọa độ / địa chỉ ----------------
_LATLON = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,; ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def parse_latlon(text) -> LatLon | None:
    """'10.7725, 106.698' -> (10.7725, 106.698); không phải tọa độ -> None."""
    m = _LATLON.match(str(text or ""))
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


_ABBR = [
    (re.compile(r"\bTP\.?\s*HCM\b|\bTPHCM\b|\bHCM\b", re.I), "Thành phố Hồ Chí Minh"),
    (re.compile(r"\bTP\.\s*|\bTP\s+(?=\w)", re.I), "Thành phố "),
    (re.compile(r"\bHN\b"), "Hà Nội"),
    (re.compile(r"\bP\.\s*(?=\w)"), "Phường "),
]
# Từ 01/07/2025 Việt Nam bỏ cấp quận/huyện; bản đồ OSM đã cập nhật nên "Quận 1" làm tìm sai -> bỏ đi
_DISTRICT = re.compile(r"^(?:quận|huyện)\s+\S|^q\.?\s*\d+$", re.I)


def normalize_query(text: str) -> str:
    s = " ".join(str(text).split())
    for rx, rep in _ABBR:
        s = rx.sub(rep, s)
    parts = [p.strip() for p in s.split(",") if p.strip()]
    kept = [p for p in parts if not _DISTRICT.match(p)] or parts
    return ", ".join(kept)


def short_place(display_name: str) -> str:
    """Rút gọn display_name của Nominatim thành "tên, phường/xã" để hiện và kiểm tra điểm đến."""
    parts = [p.strip() for p in display_name.split(",") if p.strip()]
    if not parts:
        return display_name
    ward = next((p for p in parts[1:] if re.match(r"(?i)(phường|xã|đặc khu|thị trấn)\s", p)), None)
    return f"{parts[0]}, {ward}" if ward else ", ".join(parts[:2])


class NominatimGeocoder:
    def __init__(self, base_url="https://nominatim.openstreetmap.org", radius_km=30.0, timeout=10.0):
        self.base = base_url.rstrip("/")
        self.radius_deg = float(radius_km) / 111.0
        self.timeout = timeout
        self._lock = threading.Lock()
        self._last = 0.0

    def _get(self, query: str, near: LatLon | None) -> tuple[float, float, str] | None:
        import requests

        params = {"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "vn", "accept-language": "vi"}
        if near:
            d = self.radius_deg
            params.update(viewbox=f"{near[1] - d},{near[0] + d},{near[1] + d},{near[0] - d}", bounded=1)
        with self._lock:                                   # chính sách Nominatim: tối đa 1 yêu cầu/giây
            wait = 1.1 - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = requests.get(f"{self.base}/search", params=params, headers={"User-Agent": USER_AGENT},
                                 timeout=self.timeout)
            finally:
                self._last = time.monotonic()
        if r.status_code != 200:
            raise RuntimeError(f"Tìm địa điểm lỗi {r.status_code} (Nominatim)")
        data = r.json() or []
        if not data:
            return None
        x = data[0]
        return float(x["lat"]), float(x["lon"]), short_place(x.get("display_name", query))

    def search(self, query: str, near: LatLon | None = None) -> tuple[float, float, str]:
        """Thử lần lượt: quanh vị trí xe -> cả nước -> chỉ phần đầu (tên địa điểm)."""
        q = normalize_query(query)
        first = q.split(",")[0].strip()
        tries = ([(q, near)] if near else []) + [(q, None)]
        if first and first != q:
            tries.append((first, near))
        for text, box in tries:
            hit = self._get(text, box)
            if hit:
                return hit
        raise RuntimeError(f"Không tìm thấy “{query}” trên bản đồ OpenStreetMap – thử ghi tên địa điểm ngắn gọn hơn")


class OsrmClient:
    def __init__(self, base_url="https://router.project-osrm.org", profile="driving", timeout=10.0):
        self.base, self.profile, self.timeout = base_url.rstrip("/"), profile, timeout

    def url(self, origin: LatLon, dest: LatLon, heading: float | None = None) -> str:
        coords = f"{origin[1]:.6f},{origin[0]:.6f};{dest[1]:.6f},{dest[0]:.6f}"
        q = "overview=full&geometries=polyline&steps=true"
        if heading is not None:                            # đi đúng chiều xe đang chạy, tránh bắt quay đầu
            q += f"&bearings={int(round(heading)) % 360},60;"
        return f"{self.base}/route/v1/{self.profile}/{coords}?{q}"

    def _fetch(self, url: str) -> dict:
        import requests

        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=self.timeout)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code != 200 or data.get("code") != "Ok":
            raise RuntimeError(f"Không tìm được đường (OSRM: {data.get('message') or data.get('code') or r.status_code})")
        return data

    def compute(self, origin: LatLon, dest: LatLon, heading: float | None = None) -> dict:
        try:
            return self._fetch(self.url(origin, dest, heading))
        except RuntimeError:
            if heading is None:
                raise
            return self._fetch(self.url(origin, dest))     # hướng GPS sai lệch -> bỏ ràng buộc hướng
