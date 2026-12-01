"""Nạp điểm cảnh báo từ OpenStreetMap qua Overpass API.

Lấy về:
  - đường có thẻ maxspeed / maxspeed:forward / maxspeed:backward  -> điểm "speed_limit"
    (điểm ảo ở đầu đường theo từng chiều xe chạy + lặp lại mỗi spacing_m mét để xe vào giữa đường
     vẫn sớm nhận được giới hạn; cùng giá trị với giới hạn hiện tại thì không đọc lại)
  - nút highway=speed_camera                                      -> điểm "speed_camera"

Mỗi điểm có ext_id (osm:way/<id>:<chiều>:<k>, osm:node/<id>) nên nhập lại chỉ cập nhật, không trùng.
Dữ liệu OSM © OpenStreetMap contributors, giấy phép ODbL.
"""
from __future__ import annotations

import logging
import re

from .geo import bearing_deg, cumulative_distances, interpolate_along
from .pointdb import AlertPoint

log = logging.getLogger(__name__)

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_MIRRORS = ["https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
USER_AGENT = "adas-pi5-osm-import/2.0"
SKIP_HIGHWAYS = {"footway", "path", "cycleway", "steps", "pedestrian", "bridleway", "corridor", "proposed",
                 "construction", "platform"}
CARDINAL = {"N": 0, "NNE": 22.5, "NE": 45, "ENE": 67.5, "E": 90, "ESE": 112.5, "SE": 135, "SSE": 157.5,
            "S": 180, "SSW": 202.5, "SW": 225, "WSW": 247.5, "W": 270, "WNW": 292.5, "NW": 315, "NNW": 337.5}


def build_query(area: str | None = None, bbox: tuple[float, float, float, float] | None = None,
                timeout: int = 300) -> str:
    """area: tên tỉnh/thành (khớp một phần, không phân biệt hoa thường), bbox: (nam, tây, bắc, đông)."""
    if bool(area) == bool(bbox):
        raise ValueError("Chọn đúng một trong hai: area hoặc bbox")
    if area:
        safe = re.sub(r'["\\]', "", area)
        head = f'area["boundary"="administrative"]["admin_level"="4"]["name"~"{safe}",i]->.a;\n'
        sel = "(area.a)"
    else:
        s, w, n, e = bbox
        head = ""
        sel = f"({s},{w},{n},{e})"
    return (f"[out:json][timeout:{timeout}];\n{head}(\n"
            f'  way["highway"]["maxspeed"]{sel};\n'
            f'  way["highway"]["maxspeed:forward"]{sel};\n'
            f'  way["highway"]["maxspeed:backward"]{sel};\n'
            f'  node["highway"="speed_camera"]{sel};\n'
            ");\nout tags geom;\n")


def fetch(query: str, url: str = OVERPASS_URL, timeout: float = 360.0, retries: int = 3) -> dict:
    """Gửi truy vấn; máy chủ bận (429/5xx, hết giờ) -> chờ 5, 10, 20 s rồi thử lại, sau đó thử máy chủ dự phòng."""
    import time

    import requests

    errors = []
    for endpoint in [url] + [m for m in OVERPASS_MIRRORS if m != url]:
        wait = 5.0
        for attempt in range(retries):
            try:
                r = requests.post(endpoint, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=timeout)
                if r.status_code == 200:
                    return r.json()
                errors.append(f"{endpoint} {r.status_code}")
                if r.status_code not in (429, 502, 503, 504):
                    raise RuntimeError(f"Overpass lỗi {r.status_code}: {r.text[:300]}")
            except (requests.ConnectionError, requests.Timeout, ValueError) as e:
                errors.append(f"{endpoint} {type(e).__name__}")
            if attempt < retries - 1:
                log.warning("Overpass bận (%s) – thử lại sau %.0f s", errors[-1], wait)
                time.sleep(wait)
                wait *= 2
    raise RuntimeError("Overpass không phản hồi: " + "; ".join(errors[-4:]))


def parse_maxspeed(v) -> int | None:
    """'60' -> 60, '40 mph' -> 64, 'VN:urban' / 'none' / 'walk' -> None, '50;60' -> 50 (giá trị nhỏ hơn)."""
    if v is None:
        return None
    vals = []
    for part in str(v).split(";"):
        m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh)?\s*$", part.strip(), re.I)
        if m:
            n = float(m.group(1)) * (1.609344 if (m.group(2) or "").lower() == "mph" else 1.0)
            if 5 <= n <= 150:
                vals.append(int(round(n)))
    return min(vals) if vals else None


def parse_direction(v) -> float | None:
    if v is None:
        return None
    s = str(v).strip().upper()
    if s in CARDINAL:
        return float(CARDINAL[s])
    try:
        return float(s) % 360.0
    except ValueError:
        return None          # forward/backward... cần biết đường gắn camera -> coi như cả hai chiều


def _way_points(way: dict, value: int, reverse: bool, spacing_m: float, tag: str) -> list[AlertPoint]:
    geom = [(g["lat"], g["lon"]) for g in way.get("geometry") or [] if g]
    if len(geom) < 2:
        return []
    if reverse:
        geom = geom[::-1]
    cum = cumulative_distances(geom)
    out, s, k = [], 0.0, 0
    length = cum[-1]
    while s < length - 20 or k == 0:
        (lat, lon), brg = interpolate_along(geom, cum, min(s, max(0.0, length - 1.0)))
        if k == 0:
            brg = bearing_deg(*geom[0], *geom[1])
        out.append(AlertPoint(type="speed_limit", lat=lat, lon=lon, heading=round(brg, 1), value=value,
                              code="P.127", source="osm", ext_id=f"osm:way/{way['id']}:{tag}:{k}"))
        k += 1
        s += spacing_m
    return out


def elements_to_points(data: dict, spacing_m: float = 400.0) -> list[AlertPoint]:
    pts: list[AlertPoint] = []
    for el in data.get("elements") or []:
        tags = el.get("tags") or {}
        if el.get("type") == "node" and tags.get("highway") == "speed_camera":
            pts.append(AlertPoint(type="speed_camera", lat=float(el["lat"]), lon=float(el["lon"]),
                                  heading=parse_direction(tags.get("direction") or tags.get("camera:direction")),
                                  value=parse_maxspeed(tags.get("maxspeed")), name=tags.get("name"),
                                  source="osm", ext_id=f"osm:node/{el['id']}"))
        elif el.get("type") == "way" and tags.get("highway") not in SKIP_HIGHWAYS:
            oneway = str(tags.get("oneway", "no")).lower()
            both = parse_maxspeed(tags.get("maxspeed"))
            fwd = parse_maxspeed(tags.get("maxspeed:forward")) or both
            bwd = parse_maxspeed(tags.get("maxspeed:backward")) or both
            if oneway == "-1":
                fwd, bwd = None, bwd or both
            elif oneway in ("yes", "true", "1") or tags.get("junction") == "roundabout":
                bwd = None
            if fwd:
                pts += _way_points(el, fwd, False, spacing_m, "f")
            if bwd:
                pts += _way_points(el, bwd, True, spacing_m, "b")
    return pts
