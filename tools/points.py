"""Quản lý CSDL điểm cảnh báo (data/points.db).

    python tools/points.py stats
    python tools/points.py export diem.geojson            # hoặc .csv (mở được bằng Excel)
    python tools/points.py import diem.csv                 # CSV/GeoJSON; nhập lại không trùng
    python tools/points.py add --type speed_camera --lat 10.7769 --lon 106.7009 --heading 135 --value 60
    python tools/points.py list --near 10.7769,106.7009 --radius 1000
    python tools/points.py list --type speed_camera --source camera
    python tools/points.py delete 42
    python tools/points.py prune --source camera --max-conf 0.5     # xoá biển tự học mới thấy 1 lần
    python tools/points.py prune --source camera                    # xoá HẾT biển camera tự học (học lại từ đầu)

Cột CSV: id,type,code,name,lat,lon,heading,value,source,confirmations,confidence,created_at,updated_at,ext_id
  type    : speed_limit | speed_end | speed_camera | traffic_camera | prohibitory | mandatory | warning |
            school | black_spot | residential_start | residential_end | railway | toll
  heading : hướng áp dụng (độ, 0 = Bắc, 90 = Đông); để trống = cả hai chiều
  source  : camera | manual | osm | import | demo
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.config import load_config, resolve_path  # noqa: E402
from adas.geo import haversine_m  # noqa: E402
from adas.pointdb import POINT_TYPES, SOURCES, AlertPoint, PointDB  # noqa: E402


def show(points, origin=None):
    for p in points:
        d = f"{haversine_m(*origin, p.lat, p.lon):7.0f} m " if origin else ""
        hd = "  –" if p.heading is None else f"{p.heading:3.0f}°"
        print(f"#{p.id:<5} {d}{p.type:<17} {str(p.value or ''):>3} {hd} {p.lat:.6f},{p.lon:.6f} "
              f"{p.source:<7} x{p.confirmations:<3} tin cậy {p.confidence:.2f}  {p.label}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="đường dẫn CSDL (mặc định road_alerts.db trong config.yaml)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stats")
    e = sub.add_parser("export")
    e.add_argument("file")
    i = sub.add_parser("import")
    i.add_argument("file")
    i.add_argument("--source", default="import", choices=SOURCES, help="nguồn cho dòng không ghi nguồn")
    ad = sub.add_parser("add")
    ad.add_argument("--type", required=True, choices=list(POINT_TYPES))
    ad.add_argument("--lat", type=float, required=True)
    ad.add_argument("--lon", type=float, required=True)
    ad.add_argument("--heading", type=float)
    ad.add_argument("--value", type=int)
    ad.add_argument("--code")
    ad.add_argument("--name")
    ls = sub.add_parser("list")
    ls.add_argument("--type", choices=list(POINT_TYPES))
    ls.add_argument("--source", choices=SOURCES)
    ls.add_argument("--near", help="lat,lon")
    ls.add_argument("--radius", type=float, default=1000.0)
    ls.add_argument("--limit", type=int, default=50)
    de = sub.add_parser("delete")
    de.add_argument("ids", type=int, nargs="+")
    pr = sub.add_parser("prune")
    pr.add_argument("--source", choices=SOURCES)
    pr.add_argument("--max-conf", type=float, help="chỉ xoá điểm có độ tin cậy <= giá trị này")
    a = ap.parse_args()

    cfg = load_config(ROOT / "config.yaml")
    db = PointDB(resolve_path(a.db or cfg["road_alerts"]["db"]))
    if a.cmd == "stats":
        st = db.stats()
        print(f"CSDL {db.path}: {st['total']} điểm")
        for k, n in sorted(st["by_type"].items(), key=lambda x: -x[1]):
            print(f"  {POINT_TYPES.get(k, k):<28} {n}")
        print("  theo nguồn:", ", ".join(f"{k} {n}" for k, n in st["by_source"].items()))
    elif a.cmd == "export":
        print(f"Đã xuất {db.export(a.file)} điểm -> {a.file}")
    elif a.cmd == "import":
        res = db.import_file(a.file, a.source)
        print(f"+{res['added']} mới, {res['updated']} cập nhật, {res['skipped']} bỏ qua – tổng {db.count()} điểm")
    elif a.cmd == "add":
        p = db.add(AlertPoint(type=a.type, lat=a.lat, lon=a.lon, heading=a.heading, value=a.value, code=a.code,
                              name=a.name, source="manual"), dedupe_m=0)
        show([p])
    elif a.cmd == "list":
        if a.near:
            o = tuple(float(x) for x in a.near.split(","))
            pts = db.near(*o, a.radius)
        else:
            o, pts = None, db.all([a.type] if a.type else None)
        pts = [p for p in pts if (not a.type or p.type == a.type) and (not a.source or p.source == a.source)]
        show(pts[:a.limit], o)
        print(f"({len(pts)} điểm)")
    elif a.cmd == "delete":
        for pid in a.ids:
            print(f"#{pid}: {'đã xoá' if db.delete(pid) else 'không có'}")
    elif a.cmd == "prune":
        if not a.source and a.max_conf is None:
            sys.exit("Cần --source và/hoặc --max-conf (không xoá toàn bộ CSDL). Ví dụ: prune --source camera")
        print(f"Đã xoá {db.delete_where(a.source, a.max_conf)} điểm")


if __name__ == "__main__":
    main()
