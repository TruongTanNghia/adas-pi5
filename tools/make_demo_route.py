"""Tạo tuyến demo (định dạng giống phản hồi Routes API) để test dẫn đường không cần API key.

Tọa độ dưới đây là GẦN ĐÚNG (Q.1, TP.HCM). Muốn tuyến chính xác: gọi Routes API thật
một lần rồi lưu phản hồi JSON vào data/demo_route.json.

    python tools/make_demo_route.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.geo import cumulative_distances, encode_polyline  # noqa: E402


def line(a, b, n=6):
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


STEPS = [
    ("DEPART", "Đi về hướng đông nam trên Đồng Khởi", line((10.77985, 106.69900), (10.77640, 106.70280), 8), 90),
    ("TURN_RIGHT", "Rẽ phải vào Lê Lợi", line((10.77640, 106.70280), (10.77260, 106.69860), 8), 100),
    ("TURN_LEFT", "Rẽ trái vào Phan Châu Trinh\nĐiểm đến sẽ ở bên phải", line((10.77260, 106.69860), (10.77180, 106.69945), 3), 30),
]


def main():
    steps, all_pts, total_d, total_t = [], [], 0.0, 0
    for man, text, pts, dur in STEPS:
        d = cumulative_distances(pts)[-1]
        total_d += d
        total_t += dur
        all_pts += pts if not all_pts else pts[1:]
        steps.append({
            "distanceMeters": round(d),
            "staticDuration": f"{dur}s",
            "polyline": {"encodedPolyline": encode_polyline(pts)},
            "startLocation": {"latLng": {"latitude": pts[0][0], "longitude": pts[0][1]}},
            "endLocation": {"latLng": {"latitude": pts[-1][0], "longitude": pts[-1][1]}},
            "navigationInstruction": {"maneuver": man, "instructions": text},
        })
    data = {
        "_label": "Chợ Bến Thành (tuyến demo)",
        "routes": [{
            "distanceMeters": round(total_d),
            "duration": f"{total_t}s",
            "polyline": {"encodedPolyline": encode_polyline(all_pts)},
            "legs": [{"steps": steps}],
        }],
    }
    out = ROOT / "data" / "demo_route.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Đã ghi {out} – {total_d:.0f} m, {len(steps)} bước")


if __name__ == "__main__":
    main()
