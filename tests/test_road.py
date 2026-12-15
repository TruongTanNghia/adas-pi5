"""Test phần cảnh báo giao thông kiểu Vietmap:  pytest -q tests/test_road.py

- SpeedLimitResolver: thứ tự ưu tiên camera > CSDL > mặc định TT 38/2024, khu dân cư, rẽ, hết hạn chế
- Truy vấn hành lang ±30° / 500 m theo hướng đi
- Gộp điểm tự học trong bán kính 30 m
- Quá tốc độ 3 mức, nhập/xuất CSV-GeoJSON, OSM, API web, mô phỏng toàn tuyến demo
"""
import json
import sys
import time
from pathlib import Path

import pytest

from adas.alerts import AlertManager
from adas.config import DEFAULTS, load_config
from adas.geo import angle_diff, destination_point, haversine_m, relative_position
from adas.gps import GpsFix
from adas.osm_import import build_query, elements_to_points, parse_direction, parse_maxspeed
from adas.pointdb import AlertPoint, PointDB, confidence_for
from adas.road_alerts import RoadAlertEngine, estimate_sign_position, point_phrase, sign_to_point
from adas.signs import SignCatalog
from adas.speed_limit import SpeedLimitResolver, SpeedRules

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

O = (10.7769, 106.7009)       # gốc toạ độ test (Q.1)


def at(dist_m, brg, origin=O):
    return destination_point(*origin, brg, dist_m)


@pytest.fixture
def rules():
    return SpeedRules.load(ROOT / "data/speed_rules_vn.yaml")


def resolver(rules, **kw):
    cfg = dict(DEFAULTS["speed_limit"], **kw)
    return SpeedLimitResolver(cfg, rules)


# ======================= geo =======================
def test_geo_helpers():
    assert angle_diff(10, 350) == 20 and angle_diff(350, 10) == -20 and angle_diff(180, 0) == 180
    p = at(300, 45)
    assert abs(haversine_m(*O, *p) - 300) < 0.5
    d, rel, along, cross = relative_position(*O, 0.0, *p)       # xe hướng Bắc, điểm hướng 45°
    assert abs(rel - 45) < 0.5 and abs(along - cross) < 1 and along > 0 and cross > 0


# ======================= SpeedLimitResolver =======================
@pytest.mark.parametrize("vehicle,road,residential,expect", [
    ("car", "undivided", True, 50), ("car", "divided", True, 60),
    ("car", "undivided", False, 80), ("car", "divided", False, 90),
    ("motorbike", "undivided", True, 50), ("motorbike", "undivided", False, 60),
    ("motorbike", "divided", False, 70), ("heavy", "divided", False, 80), ("heavy", "undivided", False, 70),
    ("trailer", "undivided", False, 50), ("moped", "divided", False, 40), ("moped", "divided", True, 40),
])
def test_default_limits_tt38(rules, vehicle, road, residential, expect):
    assert rules.default(vehicle, road, residential) == expect
    r = resolver(rules, vehicle=vehicle, road_type=road, start_in_residential=residential)
    cur = r.current()
    assert cur.value == expect and cur.source == "default" and "TT 38/2024" in cur.label


def test_resolver_priority_camera_db_default(rules):
    r = resolver(rules)
    assert r.current().value == 50 and r.current().source == "default"
    assert "khu đông dân cư" in r.current().detail and "hai chiều" in r.current().detail
    # đi qua điểm CSDL biển 60
    r.update(100.0)
    assert r.on_speed_sign(60, source="db", origin="osm", point_id=7)
    cur = r.current()
    assert (cur.value, cur.source, cur.point_id) == (60, "db", 7) and "OpenStreetMap" in cur.label
    # camera vừa xác nhận biển 40 -> thắng CSDL
    r.update(150.0)
    r.on_speed_sign(40, source="camera")
    assert r.current().value == 40 and r.current().source == "camera" and "P.127" in r.current().label
    # điểm CSDL cách biển camera < 150 m (cùng cột biển, dữ liệu cũ 60) -> camera vẫn thắng
    r.update(200.0)
    assert not r.on_speed_sign(60, source="db", origin="osm", point_id=8)
    assert r.current().value == 40 and r.current().source == "camera"
    # điểm CSDL xa hơn 150 m sau biển camera -> biển mới hơn, thay thế
    r.update(400.0)
    assert r.on_speed_sign(70, source="db", origin="camera", point_id=9, confirmations=3)
    cur = r.current()
    assert cur.value == 70 and cur.source == "db" and "camera tự học" in cur.label and "3 lần" in cur.detail


def test_resolver_end_zone_turn_hold(rules):
    r = resolver(rules)
    r.on_speed_sign(40, source="camera")
    assert r.on_speed_end(source="camera")                 # DP.127
    assert r.current().source == "default" and r.current().value == 50
    # R.421 hết khu đông dân cư -> mặc định ngoài KDC
    zones = []
    r.on_zone_change = zones.append
    r.update(1000.0)
    assert r.on_zone(False, source="camera") and r.current().value == 80 and zones == [False]
    assert not r.on_zone(False)                            # không đổi -> không gọi lại
    # đổi khu dân cư bỏ giới hạn biển cũ, nhưng giữ biển cùng cột (vừa thấy < 150 m)
    r.on_speed_sign(70, source="db", origin="osm", point_id=1)
    r.update(1500.0)
    r.on_speed_sign(60, source="camera")
    r.update(1520.0)
    r.on_zone(True, source="camera")                       # R.420 cùng cột với P.127 60
    assert r.current().value == 60 and r.current().source == "camera"
    r.update(1800.0)
    r.on_zone(False)
    assert r.current().source == "default" and r.current().value == 80
    # rẽ sang đường khác (đổi hướng 90° trong vài chục mét) -> bỏ giới hạn biển
    r.on_speed_sign(60, source="camera")
    odo = 1800.0
    for _ in range(5):
        odo += 5
        assert not r.update(odo, 90.0, 40)
    assert r.current().value == 60
    turned = []
    for h in (120.0, 160.0, 180.0):
        odo += 5
        turned.append(r.update(odo, h, 40))
    assert turned == [False, True, False] and r.current().source == "default"
    # giữ tối đa max_hold_m
    r.on_speed_sign(60, source="camera")
    r.update(odo + 2999, 180.0, 40)
    assert r.current().source == "camera"
    r.update(odo + 3001, 180.0, 40)
    assert r.current().source == "default"


def test_resolver_moped_cap_and_options(rules):
    r = resolver(rules, vehicle="moped")
    r.on_speed_sign(60, source="camera")
    cur = r.current()
    assert cur.value == 40 and "tối đa 40" in cur.detail
    r.set_options(vehicle="car", road_type="divided", residential=False)
    assert r.current().value == 60                         # biển camera vẫn còn hiệu lực
    r.on_speed_end()
    assert r.current().value == 90 and r.options() == {"vehicle": "car", "road_type": "divided", "residential": False}


# ======================= CSDL: truy vấn hành lang =======================
def make_db(points):
    db = PointDB(":memory:")
    for p in points:
        db.add(p, dedupe_m=0)
    return db


def test_corridor_query():
    heading = 90.0                                          # xe đi về hướng Đông
    pts = {
        "ahead": AlertPoint("speed_camera", *at(300, 90), heading=90),
        "ahead_side": AlertPoint("speed_limit", *at(200, 110), heading=95, value=50),     # lệch 20° – trong
        "ahead_both_dirs": AlertPoint("school", *at(450, 85), heading=None),
        "outside_angle": AlertPoint("speed_camera", *at(250, 130), heading=90),            # lệch 40°
        "behind": AlertPoint("speed_camera", *at(100, 270), heading=90),
        "too_far": AlertPoint("speed_camera", *at(520, 90), heading=90),
        "opposite_dir": AlertPoint("speed_camera", *at(150, 90), heading=270),            # áp dụng chiều ngược
        "cross_dir": AlertPoint("traffic_camera", *at(150, 90), heading=180),
    }
    for name, p in pts.items():
        p.name = name
    db = make_db(pts.values())
    res = db.corridor(*O, heading, radius_m=500, half_angle_deg=30, heading_tol_deg=45)
    assert [a.point.name for a in res] == ["ahead_side", "ahead", "ahead_both_dirs"]  # gần nhất trước
    assert all(a.along_m > 0 and abs(a.rel_deg) <= 30 for a in res)
    assert abs(res[1].dist_m - 300) < 1
    # lọc theo loại và độ tin cậy
    assert [a.point.name for a in db.corridor(*O, heading, types=["school"])] == ["ahead_both_dirs"]
    db.add(AlertPoint("speed_camera", *at(100, 90), heading=90, source="camera", name="weak"), dedupe_m=0)
    names = [a.point.name for a in db.corridor(*O, heading, min_confidence=0.6)]
    assert "weak" not in names and "ahead" in names


def test_corridor_wraps_north():
    db = make_db([AlertPoint("speed_camera", *at(200, 355), heading=5)])
    assert len(db.corridor(*O, 2.0)) == 1                   # 355° và 5° cùng hướng Bắc


# ======================= CSDL: gộp điểm tự học =======================
def test_learn_merge_within_30m():
    db = PointDB(":memory:")
    p1, st = db.learn("speed_limit", *at(100, 90), heading=90, value=50, code="P.127")
    assert st == "new" and p1.confirmations == 1 and p1.confidence == 0.5 and p1.source == "camera"
    # lần 2: lệch 20 m, hướng lệch 10° -> gộp, vị trí trung bình
    p2, st = db.learn("speed_limit", *at(120, 90), heading=100, value=50, code="P.127")
    assert st == "merged" and p2.id == p1.id and p2.confirmations == 2 and p2.confidence == 0.75
    assert abs(haversine_m(*O, p2.lat, p2.lon) - 110) < 1 and abs(p2.heading - 95) < 0.5
    # lần 3: vị trí trung bình theo trọng số 2:1
    p3, st = db.learn("speed_limit", *at(125, 90), heading=95, value=50, code="P.127")
    assert st == "merged" and p3.confirmations == 3 and p3.confidence == 0.875
    assert abs(haversine_m(*O, p3.lat, p3.lon) - (110 * 2 + 125) / 3) < 1
    # xa hơn 30 m -> điểm mới
    _, st = db.learn("speed_limit", *at(170, 90), heading=90, value=50, code="P.127")
    assert st == "new"
    # cùng chỗ nhưng chiều ngược lại -> điểm mới (biển cho chiều kia)
    _, st = db.learn("speed_limit", *at(115, 90), heading=270, value=50, code="P.127")
    assert st == "new"
    # cùng chỗ, khác loại biển -> điểm mới
    _, st = db.learn("prohibitory", *at(115, 90), heading=90, code="P.102")
    assert st == "new"
    # biển đổi giá trị -> tin quan sát mới nhất, đặt lại độ tin cậy
    p4, st = db.learn("speed_limit", *at(112, 90), heading=90, value=60, code="P.127")
    assert st == "value_changed" and p4.id == p1.id and p4.value == 60 and p4.confirmations == 1
    assert db.count() == 4
    assert confidence_for("osm", 2) == 0.875 and confidence_for("manual", 1) == 0.9


def test_learn_confirms_osm_point():
    db = make_db([AlertPoint("speed_limit", *at(100, 90), heading=90, value=50, code="P.127", source="osm")])
    p, st = db.learn("speed_limit", *at(110, 90), heading=90, value=50, code="P.127")
    assert st == "merged" and p.source == "osm" and p.confirmations == 2 and p.confidence == 0.875


# ======================= nhập / xuất =======================
def test_csv_geojson_roundtrip(tmp_path):
    db = make_db([
        AlertPoint("speed_camera", *at(100, 90), heading=90, value=60, name="Cầu Sài Gòn", source="manual"),
        AlertPoint("speed_limit", *at(300, 0), heading=None, value=50, code="P.127", source="osm", ext_id="osm:way/1:f:0"),
        AlertPoint("black_spot", *at(500, 180), source="import"),
    ])
    for ext in ("csv", "geojson"):
        f = tmp_path / f"pts.{ext}"
        assert db.export(f) == 3
        db2 = PointDB(":memory:")
        assert db2.import_file(f) == {"added": 3, "updated": 0, "skipped": 0}
        a, b = db.all(), db2.all()
        for x, y in zip(a, b):
            assert (x.type, x.value, x.heading, x.name, x.source, x.ext_id) == (y.type, y.value, y.heading, y.name, y.source, y.ext_id)
            assert haversine_m(x.lat, x.lon, y.lat, y.lon) < 0.05
        # nhập lại không nhân đôi (ext_id hoặc trùng vị trí/loại/giá trị)
        assert db2.import_file(f) == {"added": 0, "updated": 3, "skipped": 0}
        assert db2.count() == 3
    bad = tmp_path / "bad.csv"
    bad.write_text("type,lat,lon\nspeed_camera,10.7,106.7\nkhong_ro,10.7,106.7\nschool,abc,106.7\n", encoding="utf-8")
    assert PointDB(":memory:").import_csv(bad) == {"added": 1, "updated": 0, "skipped": 2}


def test_db_file_and_meta(tmp_path):
    path = tmp_path / "sub" / "points.db"
    db = PointDB(path)
    db.add(AlertPoint("toll", *at(50, 0)))
    db.set_meta("residential", False)
    db.close()
    db = PointDB(path)
    assert db.count() == 1 and db.get_meta("residential") is False and db.stats()["by_type"] == {"toll": 1}
    with pytest.raises(ValueError):
        db.add(AlertPoint("khong_ton_tai", *O))


# ======================= quá tốc độ 3 mức =======================
class Spk:
    def __init__(self):
        self.said = []

    def say(self, text, priority=5, ttl=5.0, beep=False):
        self.said.append((text, beep))


def test_overspeed_three_levels():
    sp = Spk()
    am = AlertManager(DEFAULTS["alerts"], sp)
    assert am.check_overspeed(51, 50, now=0) == 1 and sp.said == []         # 1–5: chỉ hiện chữ
    assert am.check_overspeed(55, 50, now=1) == 1 and sp.said == []
    assert am.check_overspeed(57, 50, now=2) == 2 and sp.said == []         # >5 nhưng chưa đủ 1,5 s
    assert am.check_overspeed(57, 50, now=3.6) == 2
    assert sp.said == [("Bạn đã chạy quá tốc độ. Tốc độ tối đa năm mươi", False)]
    am.check_overspeed(57, 50, now=10)
    assert len(sp.said) == 1                                                # chống lặp (cooldown 20 s)
    assert am.check_overspeed(62, 50, now=11) == 3                          # >10: lên mức -> đọc ngay + beep
    assert sp.said[-1] == ("Quá tốc độ! Giảm tốc độ ngay. Tốc độ tối đa năm mươi", True)
    assert am.check_overspeed(59.5, 50, now=12) == 3                        # trễ 1 km/h khi hạ mức
    assert am.check_overspeed(58.5, 50, now=13) == 2 and len(sp.said) == 2  # hạ mức: không đọc
    am.check_overspeed(62, 50, now=18.5)
    assert len(sp.said) == 2                                                # lên lại mức 3 nhưng chưa hết 8 s
    am.check_overspeed(62, 50, now=21)
    assert len(sp.said) == 3
    assert am.check_overspeed(49, 50, now=22) == 0 and am.overspeed["level"] == 0
    am.check_overspeed(57, 50, now=23)
    am.check_overspeed(57, 50, now=25)
    assert len(sp.said) == 4                                                # về dưới giới hạn rồi vượt lại
    am.check_overspeed(57, 40, now=26)                                      # giới hạn đổi -> mức 3 ngay
    assert sp.said[-1][0].endswith("bốn mươi") and sp.said[-1][1]
    assert am.check_overspeed(None, 40, now=27) == 0 and am.check_overspeed(60, None, now=28) == 0


# ======================= câu đọc, biển -> điểm =======================
def test_point_phrase_and_sign_mapping():
    cat = SignCatalog(ROOT / "data/signs_vi.yaml")
    assert point_phrase(AlertPoint("speed_camera", *O), 60) == "có camera phạt nguội, tốc độ tối đa sáu mươi"
    assert point_phrase(AlertPoint("speed_camera", *O, value=80), 60).endswith("tám mươi")
    assert point_phrase(AlertPoint("speed_limit", *O, value=40)) == "có biển hạn chế tốc độ bốn mươi"
    assert point_phrase(AlertPoint("prohibitory", *O, code="P.102", name="Cấm đi ngược chiều")) == \
        "có biển cấm đi ngược chiều"
    assert sign_to_point(cat.lookup("P-127-60")) == ("speed_limit", "P.127", 60)
    assert sign_to_point(cat.lookup("DP.127")) == ("speed_end", "DP.127", None)
    assert sign_to_point(cat.lookup("R.420")) == ("residential_start", "R.420", None)
    assert sign_to_point(cat.lookup("R.421")) == ("residential_end", "R.421", None)
    assert sign_to_point(cat.lookup("P.102")) == ("prohibitory", "P.102", None)
    assert sign_to_point(cat.lookup("W.224")) == ("warning", "W.224", None)
    assert sign_to_point(cat.lookup("Other prohibition signs")) is None       # GEN-P: lớp chung, không lưu
    assert sign_to_point(cat.lookup("xyz")) is None


def test_estimate_sign_position():
    # biển cao 48 px trên ảnh 720p (f≈962 px), giữa khung -> cách ~14 m thẳng phía trước
    lat, lon = estimate_sign_position(*O, 90.0, (616, 300, 664, 348), (1280, 720))
    d, rel, *_ = relative_position(*O, 90.0, lat, lon)
    assert 13 < d < 15 and abs(rel) < 0.5
    # lệch phải trên ảnh -> lệch phải ngoài thực tế; không có khung -> mặc định 20 m
    lat, lon = estimate_sign_position(*O, 90.0, (1000, 300, 1048, 348), (1280, 720))
    assert relative_position(*O, 90.0, lat, lon)[1] > 15
    lat, lon = estimate_sign_position(*O, 90.0)
    assert abs(haversine_m(*O, lat, lon) - 20) < 0.5


# ======================= engine: đọc trước, đi qua, tự học =======================
class FakeGps:
    source = "fake"

    def __init__(self):
        self.fix = GpsFix(valid=False)

    def latest(self):
        return self.fix


def engine_with(points, **cfg_over):
    cfg = load_config(None)
    cfg["road_alerts"]["remember_zone"] = False
    for k, v in cfg_over.items():
        cfg["road_alerts"][k] = v
    sp = Spk()
    am = AlertManager(cfg["alerts"], sp)
    db = make_db(points)
    rules = SpeedRules.load(ROOT / "data/speed_rules_vn.yaml")
    res = SpeedLimitResolver(cfg["speed_limit"], rules)
    gps = FakeGps()
    eng = RoadAlertEngine(cfg, db, res, gps, am, SignCatalog(ROOT / "data/signs_vi.yaml"))
    return eng, gps, sp, db


def drive_east(eng, gps, start=0.0, end=800.0, step=4.0, speed=36.0, t0=0.0, origin=O):
    s, t = start, t0
    while s <= end:
        lat, lon = at(s, 90.0, origin) if s > 0 else origin
        gps.fix = GpsFix(lat=lat, lon=lon, speed_kmh=speed, heading=90.0, valid=True, ts=time.monotonic(), hdop=1.0)
        eng.tick(now=t)
        s += step
        t += step / (speed / 3.6)
    return t


def test_engine_announces_500_200_and_updates_limit():
    cam = AlertPoint("speed_camera", *at(600, 90), heading=90, name="cam")
    sign = AlertPoint("speed_limit", *at(560, 90), heading=90, value=60, code="P.127", source="osm")
    other_dir = AlertPoint("speed_camera", *at(400, 90), heading=270)
    eng, gps, sp, _ = engine_with([cam, sign, other_dir])
    t = drive_east(eng, gps, end=540)
    said = [s for s, _ in sp.said]
    # biển 60 và camera cách nhau 40 m -> một câu chung; mốc 500 và 200 m, mỗi mốc một lần
    assert said == ["Phía trước năm trăm mét có camera phạt nguội, tốc độ tối đa sáu mươi",
                    "Phía trước hai trăm mét có camera phạt nguội, tốc độ tối đa sáu mươi"]
    assert eng.resolver.current().value == 50                             # chưa qua biển
    snap = eng.snapshot()
    assert [a["type"] for a in snap["ahead"]] == ["speed_limit", "speed_camera"] and snap["ahead"][0]["dist_m"] < 30
    drive_east(eng, gps, start=544, end=620, t0=t)
    cur = eng.resolver.current()
    assert (cur.value, cur.source) == (60, "db") and eng.snapshot()["limit"]["label"] == "CSDL · OpenStreetMap"
    assert [p["type"] for p in eng.snapshot()["passed"]][:2] == ["speed_camera", "speed_limit"]


def test_engine_first_seen_close_skips_500_band():
    pt = AlertPoint("school", *at(260, 90), heading=90)
    eng, gps, sp, _ = engine_with([pt], radius_m=500)
    drive_east(eng, gps, start=0, end=200)
    assert [s for s, _ in sp.said] == ["Phía trước hai trăm năm mươi mét có trường học, chú ý giảm tốc độ"]


def test_engine_learns_and_prewarns_next_pass():
    eng, gps, sp, db = engine_with([])
    cat = eng.catalog
    # lượt 1: camera thấy biển cấm vượt khi xe ở mét 420 (biển cao 48 px, lệch phải -> cách ~15 m)
    t = drive_east(eng, gps, end=420)
    res = eng.on_camera_sign(cat.lookup("P.125"), (900, 250, 948, 298), (1280, 720), now=t)
    assert res["learned"]["status"] == "new" and res["spoken"]
    assert sp.said[-1][0] == "Biển cấm vượt"
    # cùng lần đi qua, biển bị che rồi hiện lại -> không tính thêm
    assert eng.on_camera_sign(cat.lookup("P.125"), None, None, now=t + 2)["learned"] is None
    learned = db.all()[0]
    assert learned.source == "camera" and learned.heading == 90 and 430 < haversine_m(*O, learned.lat, learned.lon) < 450
    # lượt 2: đi lại từ đầu -> báo trước từ CSDL rồi camera thấy lại: không đọc lặp, +1 lần xác nhận
    sp.said.clear()
    t = drive_east(eng, gps, end=420, t0=t + 60)
    assert [s for s, _ in sp.said] == ["Phía trước bốn trăm năm mươi mét có biển cấm vượt",
                                       "Phía trước hai trăm mét có biển cấm vượt"]
    res = eng.on_camera_sign(cat.lookup("P.125"), (900, 250, 948, 298), (1280, 720), now=t)
    assert not res["spoken"] and res["learned"]["status"] == "merged" and res["learned"]["confirmations"] == 2
    assert db.count() == 1 and len(sp.said) == 2


def test_engine_learns_position_of_the_frame_not_of_the_confirm():
    # máy chậm: khung có biển chụp 2 giây trước lúc xác nhận; ở 36 km/h xe đã đi thêm 20 m
    eng, gps, sp, db = engine_with([])
    t = drive_east(eng, gps, end=420)
    eng.on_camera_sign(eng.catalog.lookup("P.125"), (900, 250, 948, 298), (1280, 720), now=t,
                       seen_ts=time.monotonic() - 2.0)
    learned = db.all()[0]
    assert 410 < haversine_m(*O, learned.lat, learned.lon) < 430      # không lag: 430–450 m (bài trên)


def test_engine_camera_speed_sign_and_zone():
    eng, gps, sp, db = engine_with([AlertPoint("residential_end", *at(300, 90), heading=90)])
    drive_east(eng, gps, end=320)
    assert eng.resolver.current().value == 80 and not eng.resolver.residential    # qua R.421 trong CSDL
    eng.on_camera_sign(eng.catalog.lookup("P.127-60"), None, None)
    cur = eng.resolver.current()
    assert cur.value == 60 and cur.source == "camera"
    assert {p.type for p in db.all()} == {"residential_end", "speed_limit"}       # biển 60 được học


def test_engine_add_here_and_requires_gps():
    eng, gps, sp, db = engine_with([])
    with pytest.raises(RuntimeError):
        eng.add_here()
    gps.fix = GpsFix(lat=O[0], lon=O[1], speed_kmh=30, heading=45.0, valid=True, ts=time.monotonic())
    p = eng.add_here()
    assert p.type == "speed_camera" and p.source == "manual" and p.heading == 45.0 and p.confidence == 0.9
    assert sp.said[-1][0] == "Đã lưu camera phạt nguội"
    assert eng.delete_point(p.id) and db.count() == 0


# ======================= OSM =======================
OSM_SAMPLE = {"elements": [
    {"type": "way", "id": 1, "tags": {"highway": "primary", "maxspeed": "60", "oneway": "yes"},
     "geometry": [{"lat": 10.0, "lon": 106.0}, {"lat": 10.0, "lon": 106.01}]},             # ~1,1 km, hướng Đông
    {"type": "way", "id": 2, "tags": {"highway": "secondary", "maxspeed:forward": "50", "maxspeed:backward": "40"},
     "geometry": [{"lat": 10.0, "lon": 106.0}, {"lat": 10.001, "lon": 106.0}]},
    {"type": "way", "id": 3, "tags": {"highway": "footway", "maxspeed": "10"},
     "geometry": [{"lat": 10.0, "lon": 106.0}, {"lat": 10.001, "lon": 106.0}]},
    {"type": "way", "id": 4, "tags": {"highway": "residential", "maxspeed": "VN:urban"},
     "geometry": [{"lat": 10.0, "lon": 106.0}, {"lat": 10.001, "lon": 106.0}]},
    {"type": "node", "id": 9, "lat": 10.5, "lon": 106.5,
     "tags": {"highway": "speed_camera", "maxspeed": "80", "direction": "NE"}},
]}


def test_osm_parse():
    assert parse_maxspeed("60") == 60 and parse_maxspeed("40 mph") == 64 and parse_maxspeed("50;60") == 50
    assert parse_maxspeed("VN:urban") is None and parse_maxspeed("none") is None and parse_maxspeed(None) is None
    assert parse_direction("NE") == 45 and parse_direction("270") == 270 and parse_direction("forward") is None
    pts = elements_to_points(OSM_SAMPLE, spacing_m=400)
    w1 = [p for p in pts if p.ext_id.startswith("osm:way/1:")]
    assert len(w1) == 3 and all(p.value == 60 and abs(p.heading - 90) < 1 for p in w1)   # 1 chiều: 0, 400, 800 m
    w2 = sorted((p.ext_id, p.value, round(p.heading)) for p in pts if p.ext_id.startswith("osm:way/2:"))
    assert w2 == [("osm:way/2:b:0", 40, 180), ("osm:way/2:f:0", 50, 0)]
    assert not any(p.ext_id.startswith(("osm:way/3", "osm:way/4")) for p in pts)
    cam = [p for p in pts if p.type == "speed_camera"][0]
    assert (cam.value, cam.heading, cam.ext_id, cam.source) == (80, 45.0, "osm:node/9", "osm")
    db = PointDB(":memory:")
    assert db.import_points(pts)["added"] == 6
    assert db.import_points(elements_to_points(OSM_SAMPLE))["updated"] == 6 and db.count() == 6
    q = build_query(area="Hồ Chí Minh")
    assert 'admin_level"="4"' in q and '"name"~"Hồ Chí Minh",i' in q and 'node["highway"="speed_camera"](area.a)' in q
    assert "(10.7,106.6,10.8,106.8)" in build_query(bbox=(10.7, 106.6, 10.8, 106.8))
    with pytest.raises(ValueError):
        build_query()


# ======================= API web =======================
def test_web_points_api():
    from fastapi.testclient import TestClient

    from adas.state import SharedState
    from adas.web import AppContext, create_app

    eng, gps, sp, db = engine_with([AlertPoint("speed_camera", *at(200, 90), heading=90, value=60)])
    gps.fix = GpsFix(lat=O[0], lon=O[1], speed_kmh=40, heading=90.0, valid=True, ts=time.monotonic())
    eng.tick(now=0.0)

    class Nav:
        def snapshot(self):
            return {"status": "idle"}

    cfg = load_config(None)
    client = TestClient(create_app(AppContext(cfg, SharedState(), gps, Nav(), eng.alerts, road=eng)))
    st = client.get("/api/state").json()
    assert st["speed_limit"] == 50 and st["road"]["limit"]["source"] == "default"
    assert st["road"]["ahead"][0]["type"] == "speed_camera" and 190 < st["road"]["ahead"][0]["dist_m"] < 210
    r = client.post("/api/points/here", json={}).json()
    assert r["ok"] and r["point"]["type"] == "speed_camera" and r["point"]["heading"] == 90.0
    pts = client.get("/api/points", params={"lat": O[0], "lon": O[1], "radius": 500}).json()["points"]
    assert len(pts) == 2
    bbox = f"{O[0] - 0.01},{O[1] - 0.01},{O[0] + 0.01},{O[1] + 0.01}"
    assert len(client.get("/api/points", params={"bbox": bbox}).json()["points"]) == 2
    gj = client.get("/api/points/export.geojson").json()
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == 2
    csv_text = client.get("/api/points/export.csv").content.decode("utf-8-sig")
    assert csv_text.startswith("id,type,code") and csv_text.count("\n") == 3
    assert client.delete(f"/api/points/{r['point']['id']}").json()["ok"]
    assert client.post("/api/points/import", json=gj).json()["updated"] >= 1
    o = client.post("/api/road/options", json={"residential": False, "road_type": "divided"}).json()
    assert o["ok"] and o["limit"]["value"] == 90
    assert client.post("/api/road/options", json={"vehicle": "tau_bay"}).status_code == 400


# ======================= mô phỏng toàn tuyến demo =======================
def test_full_demo_simulation():
    import simulate_drive

    res = simulate_drive.run(passes=2, quiet=True)
    said = res["said"]
    text = "\n".join(said)
    assert "Phía trước hai trăm năm mươi mét có biển hạn chế tốc độ bốn mươi" in said
    assert "Phía trước hai trăm mét có camera phạt nguội, tốc độ tối đa bốn mươi" in said
    assert "Bạn đã chạy quá tốc độ. Tốc độ tối đa bốn mươi" in said
    assert "Quá tốc độ! Giảm tốc độ ngay. Tốc độ tối đa bốn mươi" in said
    assert "có trường học, chú ý giảm tốc độ, có biển hạn chế tốc độ ba mươi" in text
    assert "Camera chiều ngược lại" not in text
    # biển W.224 học ở lượt 1 -> lượt 2 được báo trước, camera thấy lại không đọc lặp
    assert said.count("Chú ý, đường người đi bộ cắt ngang") == 1
    assert "Phía trước hai trăm mét có biển đường người đi bộ cắt ngang" in said
    learned = [p for p in res["db"].all() if p.source == "camera"]
    assert len(learned) == 1 and learned[0].code == "W.224" and learned[0].confirmations == 2
    assert said[-1] == "Bạn đã đến nơi."
