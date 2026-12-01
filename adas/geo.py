"""Hàm hình học địa lý: khoảng cách, polyline của Google, chiếu điểm lên tuyến."""
from __future__ import annotations

import math
from typing import Iterable, Sequence

EARTH_R = 6371008.8  # m

LatLon = tuple[float, float]


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def angle_diff(a: float, b: float) -> float:
    """Hiệu hai góc (độ) chuẩn hoá về (-180, 180]: a - b."""
    d = (a - b + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def destination_point(lat: float, lon: float, brg_deg: float, dist_m: float) -> LatLon:
    """Điểm cách (lat, lon) một đoạn dist_m theo hướng brg_deg (công thức cầu)."""
    d = dist_m / EARTH_R
    t = math.radians(brg_deg)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(t))
    l2 = l1 + math.atan2(math.sin(t) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), (math.degrees(l2) + 540.0) % 360.0 - 180.0


def relative_position(lat: float, lon: float, heading: float, plat: float, plon: float):
    """Vị trí điểm P so với xe đang ở (lat, lon) theo hướng heading.

    Trả về (khoảng cách, góc lệch so với hướng đi [-180, 180], dọc tuyến, ngang tuyến).
    dọc > 0: P ở phía trước; ngang > 0: P ở bên phải.
    """
    d = haversine_m(lat, lon, plat, plon)
    rel = angle_diff(bearing_deg(lat, lon, plat, plon), heading) if d > 0.01 else 0.0
    r = math.radians(rel)
    return d, rel, d * math.cos(r), d * math.sin(r)


def circular_mean_deg(values: Sequence[float], weights: Sequence[float] | None = None) -> float:
    weights = weights or [1.0] * len(values)
    s = sum(w * math.sin(math.radians(v)) for v, w in zip(values, weights))
    c = sum(w * math.cos(math.radians(v)) for v, w in zip(values, weights))
    return (math.degrees(math.atan2(s, c)) + 360.0) % 360.0


def decode_polyline(encoded: str, precision: int = 5) -> list[LatLon]:
    """Giải mã 'Encoded Polyline Algorithm Format' của Google."""
    coords: list[LatLon] = []
    index = lat = lng = 0
    factor = 10 ** precision
    length = len(encoded)
    while index < length:
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else (result >> 1))
        lat += vals[0]
        lng += vals[1]
        coords.append((lat / factor, lng / factor))
    return coords


def encode_polyline(points: Iterable[LatLon], precision: int = 5) -> str:
    factor = 10 ** precision
    out = []
    prev_lat = prev_lng = 0
    for lat, lng in points:
        ilat, ilng = int(round(lat * factor)), int(round(lng * factor))
        for v in (ilat - prev_lat, ilng - prev_lng):
            v = ~(v << 1) if v < 0 else (v << 1)
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev_lat, prev_lng = ilat, ilng
    return "".join(out)


class LocalProjector:
    """Phép chiếu phẳng (equirectangular) quanh một điểm gốc.

    Sai số < 0.1% trong bán kính vài km, đủ cho việc chiếu vị trí xe lên tuyến.
    """

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.ky = math.pi * EARTH_R / 180.0
        self.kx = self.ky * math.cos(math.radians(lat0))

    def to_xy(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky


def project_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float):
    """Chiếu điểm P lên đoạn AB. Trả về (t∈[0,1], khoảng cách, qx, qy)."""
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 <= 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    qx, qy = ax + t * dx, ay + t * dy
    return t, math.hypot(px - qx, py - qy), qx, qy


def cumulative_distances(points: Sequence[LatLon]) -> list[float]:
    cum = [0.0]
    for (a, b), (c, d) in zip(points[:-1], points[1:]):
        cum.append(cum[-1] + haversine_m(a, b, c, d))
    return cum


def interpolate_along(points: Sequence[LatLon], cum: Sequence[float], s: float) -> tuple[LatLon, float]:
    """Điểm nằm cách đầu tuyến s mét và hướng (bearing) tại đó."""
    if not points:
        raise ValueError("empty polyline")
    if len(points) == 1 or s <= 0:
        brg = bearing_deg(*points[0], *points[min(1, len(points) - 1)]) if len(points) > 1 else 0.0
        return points[0], brg
    if s >= cum[-1]:
        return points[-1], bearing_deg(*points[-2], *points[-1])
    lo, hi = 0, len(cum) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if cum[mid] <= s:
            lo = mid
        else:
            hi = mid
    seg = cum[hi] - cum[lo]
    t = 0.0 if seg <= 0 else (s - cum[lo]) / seg
    (la, oa), (lb, ob) = points[lo], points[hi]
    return (la + t * (lb - la), oa + t * (ob - oa)), bearing_deg(la, oa, lb, ob)
