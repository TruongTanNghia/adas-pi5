"""Nạp biển tốc độ (maxspeed) và camera tốc độ (highway=speed_camera) từ OpenStreetMap cho một tỉnh/thành.

    python tools/import_osm.py --area "Hồ Chí Minh"                 # theo ranh giới tỉnh/thành (admin_level=4)
    python tools/import_osm.py --area "Hà Nội" --save hanoi.json     # lưu phản hồi Overpass để nạp lại offline
    python tools/import_osm.py --bbox 10.76,106.68,10.80,106.72      # khung nam,tây,bắc,đông
    python tools/import_osm.py --from-file hanoi.json                # nạp từ file đã lưu (không cần mạng)
    python tools/import_osm.py --area "Đà Nẵng" --dry-run            # chỉ đếm, không ghi CSDL

Nhập lại nhiều lần không bị trùng (mỗi điểm có ext_id theo id OSM). Tỉnh/thành lớn có thể mất vài phút;
Overpass công cộng giới hạn tần suất – nếu báo lỗi 429/504 hãy chờ rồi thử lại hoặc chia nhỏ bằng --bbox.
Dữ liệu © OpenStreetMap contributors (ODbL). Độ phủ maxspeed ở Việt Nam còn thưa – kết hợp với camera tự học.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.config import load_config, resolve_path  # noqa: E402
from adas.osm_import import OVERPASS_URL, build_query, elements_to_points, fetch  # noqa: E402
from adas.pointdb import PointDB  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--area", help='tên tỉnh/thành trong OSM, ví dụ "Hồ Chí Minh", "Hà Nội", "Đà Nẵng"')
    src.add_argument("--bbox", help="nam,tây,bắc,đông")
    src.add_argument("--from-file", help="file JSON Overpass đã lưu")
    ap.add_argument("--db", help="CSDL đích (mặc định road_alerts.db trong config.yaml)")
    ap.add_argument("--spacing", type=float, default=400.0, help="khoảng cách lặp điểm tốc độ dọc đường (m)")
    ap.add_argument("--save", help="lưu phản hồi Overpass ra file JSON")
    ap.add_argument("--endpoint", default=OVERPASS_URL)
    ap.add_argument("--clear-osm", action="store_true", help="xoá các điểm nguồn OSM cũ trước khi nạp")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if a.from_file:
        data = json.loads(Path(a.from_file).read_text(encoding="utf-8"))
    else:
        bbox = tuple(float(x) for x in a.bbox.split(",")) if a.bbox else None
        q = build_query(area=a.area, bbox=bbox)
        print("Đang hỏi Overpass… (tỉnh/thành lớn có thể mất vài phút)")
        data = fetch(q, a.endpoint)
        if a.save:
            Path(a.save).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            print(f"Đã lưu phản hồi: {a.save}")
    els = data.get("elements") or []
    pts = elements_to_points(data, a.spacing)
    n_way = sum(1 for e in els if e.get("type") == "way")
    n_cam = sum(1 for p in pts if p.type == "speed_camera")
    print(f"OSM: {len(els)} phần tử ({n_way} đường có maxspeed) -> {len(pts) - n_cam} điểm tốc độ, {n_cam} camera")
    if not els and a.area:
        print("Không có dữ liệu – kiểm tra tên tỉnh/thành (thử bỏ chữ 'Thành phố'/'Tỉnh') hoặc dùng --bbox.")
    if a.dry_run:
        return
    cfg = load_config(ROOT / "config.yaml")
    db = PointDB(resolve_path(a.db or cfg["road_alerts"]["db"]))
    if a.clear_osm:
        print(f"Đã xoá {db.delete_where(source='osm')} điểm OSM cũ")
    res = db.import_points(pts)
    print(f"CSDL {db.path}: +{res['added']} mới, {res['updated']} cập nhật, {res['skipped']} bỏ qua – tổng {db.count()} điểm")


if __name__ == "__main__":
    main()
