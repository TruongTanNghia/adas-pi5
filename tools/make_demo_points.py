"""Sinh điểm cảnh báo mẫu dọc tuyến demo (data/demo_route.json) -> data/demo_points.geojson.

Vị trí tính bằng nội suy trên polyline tuyến demo rồi dời sang lề phải (như cột biển thật),
nên luôn khớp tuyến kể cả khi sửa tools/make_demo_route.py.

    python tools/make_demo_points.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.geo import destination_point, interpolate_along  # noqa: E402
from adas.navigation import route_from_api  # noqa: E402
from adas.pointdb import AlertPoint, PointDB  # noqa: E402

# (quãng đường từ đầu tuyến m, loại, giá trị, mã, tên, lệch ngang m (+ phải), ngược chiều?)
SAMPLES = [
    # Đồng Khởi (0–565 m, hướng đông nam)
    (230, "speed_limit", 40, "P.127", None, 8, False),
    (450, "speed_camera", None, None, "Camera phạt nguội Đồng Khởi", 8, False),
    (440, "speed_camera", None, None, "Camera chiều ngược lại (không được báo)", -10, True),
    # rẽ phải vào Lê Lợi (565–1189 m) -> giới hạn biển 40 hết hiệu lực, về mặc định
    (690, "school", None, None, None, 10, False),
    (705, "speed_limit", 30, "P.127", None, 8, False),
    (900, "speed_end", None, "DP.127", None, 8, False),
    (1150, "traffic_camera", None, None, "Camera giám sát nút giao", 8, False),
    # Phan Châu Trinh (1189–1318 m)
    (1260, "prohibitory", None, "P.131a", "Cấm đỗ xe", 6, False),
]


def main():
    data = json.loads((ROOT / "data/demo_route.json").read_text(encoding="utf-8"))
    route = route_from_api(data, "demo")
    pts = []
    for i, (s, typ, value, code, name, side_m, reverse) in enumerate(SAMPLES, 1):
        (lat, lon), brg = interpolate_along(route.points, route.cum, s)
        lat, lon = destination_point(lat, lon, (brg + 90) % 360, side_m)
        heading = (brg + 180) % 360 if reverse else brg
        pts.append(AlertPoint(type=typ, lat=lat, lon=lon, heading=round(heading, 1), value=value, code=code,
                              name=name, source="demo", ext_id=f"demo:{i}", created_at="2026-12-01T00:00:00",
                              updated_at="2026-12-01T00:00:00"))
    out = ROOT / "data" / "demo_points.geojson"
    PointDB().export_geojson(out, pts)
    print(f"Đã ghi {out} – {len(pts)} điểm (tuyến dài {route.length_m:.0f} m)")


if __name__ == "__main__":
    main()
