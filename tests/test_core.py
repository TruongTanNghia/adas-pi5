"""Unit test cho các module thuần Python (không cần camera/model):  pytest -q"""
import functools
import json
import operator
from pathlib import Path

import numpy as np
import pytest

from adas.alerts import AlertManager
from adas.config import DEFAULTS, load_config
from adas.detector import Detection
from adas.geo import decode_polyline, encode_polyline, haversine_m, interpolate_along
from adas.gps import GpsFix, SerialGps
from adas.navigation import GoogleRoutesClient, Navigator, RouteProgress, route_from_api
from adas.risk import RiskAssessor, estimate_ttc, focal_px, path_overlap, zone_x_range
from adas.signs import SignCatalog, SignTracker
from adas.tracker import IouTracker
from adas.traffic_light import LightStateTracker, classify_light_color
from adas.vi_text import distance_phrase, fold, number_to_words

ROOT = Path(__file__).resolve().parent.parent


# ---------------- vi_text ----------------
@pytest.mark.parametrize("n,expect", [
    (0, "không"), (5, "năm"), (10, "mười"), (15, "mười lăm"), (21, "hai mươi mốt"),
    (24, "hai mươi tư"), (55, "năm mươi lăm"), (105, "một trăm lẻ năm"), (300, "ba trăm"),
    (1005, "một nghìn không trăm lẻ năm"), (1200, "một nghìn hai trăm"),
])
def test_number_to_words(n, expect):
    assert number_to_words(n) == expect


def test_distance_phrase():
    assert distance_phrase(296) == "ba trăm mét"
    assert distance_phrase(1240) == "một phẩy hai ki lô mét"
    assert distance_phrase(2000) == "hai ki lô mét"
    assert fold("Cấm Đỗ Xe") == "cam do xe"


# ---------------- geo ----------------
def test_polyline_google_example():
    pts = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
    assert pts == [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
    assert decode_polyline(encode_polyline(pts)) == pts


def test_interpolate_along():
    pts = [(10.0, 106.0), (10.0, 106.01)]
    cum = [0.0, haversine_m(*pts[0], *pts[1])]
    (lat, lon), brg = interpolate_along(pts, cum, cum[1] / 2)
    assert abs(lon - 106.005) < 1e-6 and abs(brg - 90) < 1


# ---------------- navigation ----------------
@pytest.fixture
def demo_route():
    data = json.loads((ROOT / "data/demo_route.json").read_text(encoding="utf-8"))
    return route_from_api(data, "demo")


def test_route_parse(demo_route):
    r = demo_route
    assert len(r.steps) == 3 and r.steps[1].maneuver == "TURN_RIGHT"
    assert r.steps[2].instruction == "Rẽ trái vào Phan Châu Trinh"  # chỉ lấy dòng đầu
    assert 1200 < r.length_m < 1450


def test_route_progress(demo_route):
    r = demo_route
    prog = RouteProgress(r)
    # điểm ở 200 m trên bước 0, lệch ngang ~10 m
    (lat, lon), _ = interpolate_along(r.points, r.cum, 200)
    p = prog.locate(lat + 0.00009, lon)
    assert p.step_idx == 0
    assert abs(p.along_m - 200) < 15
    assert 5 < p.offroute_m < 12
    assert abs(p.dist_to_maneuver_m - (r.step_end_cum[0] - p.along_m)) < 1e-6
    # điểm trên bước 1
    (lat, lon), _ = interpolate_along(r.points, r.cum, r.step_end_cum[0] + 100)
    p = prog.locate(lat, lon)
    assert p.step_idx == 1 and p.offroute_m < 1


class FakeGps:
    source = "fake"

    def __init__(self):
        self.fix = GpsFix(valid=False)

    def latest(self):
        return self.fix

    def speed_kmh(self):
        return self.fix.speed_kmh if self.fix.valid else None


class FakeAlerts:
    def __init__(self):
        self.said = []

    def notify(self, key, text, **kw):
        self.said.append(text)
        return True


def drive(nav, gps, route, start=0.0, step=5.0, end=None, speed=36.0, offset=(0.0, 0.0)):
    import time
    s = start
    end = route.length_m if end is None else end
    while s <= end:
        (lat, lon), brg = interpolate_along(route.points, route.cum, s)
        gps.fix = GpsFix(lat=lat + offset[0], lon=lon + offset[1], speed_kmh=speed, heading=brg,
                         valid=True, ts=time.monotonic())
        nav.tick()
        s += step


def test_navigator_announcements():
    cfg = load_config(None)["navigation"]
    cfg["routes_api_key"] = ""
    gps, alerts = FakeGps(), FakeAlerts()
    nav = Navigator(cfg, gps, alerts)
    res = nav.set_destination("demo")
    assert res["ok"]
    route = nav.route
    drive(nav, gps, route)
    said = "\n".join(alerts.said)
    assert "Bắt đầu dẫn đường" in said
    assert "Sau ba trăm mét, rẽ phải vào Lê Lợi" in said
    assert "Sau một trăm mét, rẽ phải vào Lê Lợi" in said
    assert "Rẽ phải vào Lê Lợi" in alerts.said          # câu "rẽ ngay"
    assert "Rẽ trái vào Phan Châu Trinh" in alerts.said
    assert alerts.said[-1] == "Bạn đã đến nơi."
    assert nav.snapshot()["status"] == "arrived"
    # mỗi mốc chỉ đọc một lần
    assert len([t for t in alerts.said if t.startswith("Sau ba trăm mét, rẽ phải")]) == 1


def test_navigator_reroute_triggered():
    cfg = load_config(None)["navigation"]
    gps, alerts = FakeGps(), FakeAlerts()
    nav = Navigator(cfg, gps, alerts)
    calls = []

    class Client:
        def compute(self, origin, dest, heading=None):
            calls.append((origin, dest))
            return json.loads((ROOT / "data/demo_route.json").read_text(encoding="utf-8"))

    nav.client = Client()
    gps.fix = GpsFix(lat=10.77985, lon=106.69900, speed_kmh=30, valid=True, ts=__import__("time").monotonic())
    assert nav.set_destination("Chợ Bến Thành")["ok"]
    # chạy lệch ~110 m về phía bắc
    drive(nav, gps, nav.route, start=50, end=120, step=10, offset=(0.001, 0.0))
    import time
    time.sleep(0.3)
    assert any("lệch lộ trình" in t for t in alerts.said)
    assert len(calls) == 2  # lần đầu + tính lại


def test_routes_request_body():
    c = GoogleRoutesClient("KEY", "TWO_WHEELER")
    b = c.build_body((10.0, 106.0), "Chợ Bến Thành", heading=361.4)
    assert b["destination"] == {"address": "Chợ Bến Thành"}
    assert b["origin"]["location"]["heading"] == 1
    assert b["travelMode"] == "TWO_WHEELER" and b["languageCode"] == "vi"
    b = c.build_body((10.0, 106.0), (10.5, 106.5))
    assert b["destination"]["location"]["latLng"]["latitude"] == 10.5


# ---------------- risk / tracker ----------------
def test_distance_and_ttc():
    f = focal_px(720, 41.0)
    assert 950 < f < 1000
    # người cao 1.65 m, khung 110 px -> ~14.6 m
    assert abs(f * 1.65 / 110 - 14.6) < 0.6
    # vật tiến lại: khoảng cách 20 m, tốc độ tiếp cận 10 m/s -> TTC lúc cuối ~ (20-10*0.8)/10 = 1.2 s
    hist = []
    for i in range(9):
        t = i * 0.1
        d = 20 - 10 * t
        hist.append((t, 1000.0 / d, False))
    ttc = estimate_ttc(hist)
    assert ttc is not None and abs(ttc - 1.6) < 0.5
    # vật đi xa -> None
    assert estimate_ttc([(i * 0.1, 50 - i, False) for i in range(8)]) is None


def test_zone_overlap():
    zone = [(0.15 * 1280, 720), (0.44 * 1280, 396), (0.56 * 1280, 396), (0.85 * 1280, 720)]
    xl, xr = zone_x_range(zone, 720)
    assert abs(xl - 192) < 1 and abs(xr - 1088) < 1
    assert path_overlap((600, 400, 700, 600), zone, 720) == 1.0
    assert path_overlap((0, 400, 100, 700), zone, 720) == 0.0


def test_risk_levels():
    cfg = load_config(None)
    ra = RiskAssessor(cfg["risk"], cfg["camera"])
    tr = IouTracker()
    groups = cfg["risk"]["groups"]
    tracks = []
    # người ở giữa làn, khung lớn dần (tiến lại gần nhanh)
    for i in range(8):
        h = 80 + i * 18
        d = Detection(620, 650 - h, 620 + h * 0.4, 650, 0.9, 0, "person")
        tracks = tr.update([d], i * 0.1, groups, (720, 1280))
    hazards, top = ra.assess(tracks, (720, 1280, 3), speed_kmh=40)
    assert hazards[0].in_path and hazards[0].ttc_s is not None
    assert top == 3
    # cùng người đứng yên, xa (khung nhỏ) -> không cảnh báo
    tr2 = IouTracker()
    for i in range(6):
        d = Detection(620, 500, 640, 550, 0.9, 0, "person")
        t2 = tr2.update([d], i * 0.1, groups, (720, 1280))
    _, top2 = ra.assess(t2, (720, 1280, 3), speed_kmh=40)
    assert top2 <= 1


def test_tracker_keeps_id():
    tr = IouTracker()
    groups = {"car": "vehicle"}
    a = tr.update([Detection(100, 100, 200, 200, 0.9, 2, "car")], 0.0, groups)
    b = tr.update([Detection(105, 102, 206, 204, 0.9, 2, "car")], 0.1, groups)
    assert a[0].id == b[0].id and b[0].hits == 2


# ---------------- signs ----------------
@pytest.fixture
def catalog():
    return SignCatalog(ROOT / "data/signs_vi.yaml")


@pytest.mark.parametrize("label,code,value", [
    ("P.102", "P.102", None), ("p_102", "P.102", None), ("P-127-50", "P.127", 50),
    ("speed_limit_60", "P.127", 60), ("Speed limit (80km/h)", "P.127", 80),
    ("No going opposite (prohibitory)", "P.102", None), ("stop sign", "R.122", None),
    ("No parking / waiting", "P.130", None), ("W.201a", "W.201a", None), ("DP-135", "DP.135", None),
    ("Intersection (danger)", "W.205", None), ("R.301d", "R.301", None),
])
def test_sign_lookup(catalog, label, code, value):
    info = catalog.lookup(label)
    assert info.code == code
    assert info.value == value


def test_sign_speech(catalog):
    assert catalog.lookup("P-127-50").speech() == "Tốc độ tối đa năm mươi ki lô mét trên giờ"
    assert catalog.lookup("P.102").speech() == "Biển cấm đi ngược chiều"
    assert catalog.lookup("W.224").speech() == "Chú ý, đường người đi bộ cắt ngang"
    assert catalog.lookup("xyz_unknown").speech() is None


def test_sign_tracker_confirmation(catalog):
    st = SignTracker(catalog, confirm_hits=3, confirm_window=5, hold_s=6, repeat_s=30)
    det = Detection(10, 10, 40, 40, 0.8, 0, "P-127-60")
    assert st.update([det], 0.0) == []
    assert st.update([], 0.1) == []
    assert st.update([det], 0.2) == []
    new = st.update([det], 0.3)
    assert len(new) == 1 and new[0].value == 60 and st.speed_limit == 60
    assert st.update([det], 0.4) == []          # không đọc lại
    st.update([Detection(10, 10, 40, 40, 0.8, 0, "DP.127")] * 1, 10.0)
    for t in (10.1, 10.2):
        st.update([Detection(10, 10, 40, 40, 0.8, 0, "DP.127")], t)
    assert st.speed_limit is None


# ---------------- GPS NMEA ----------------
def nmea(body: str) -> str:
    cs = functools.reduce(operator.xor, (ord(c) for c in body), 0)
    return f"${body}*{cs:02X}"


def test_nmea_parsing():
    g = SerialGps("/dev/null")
    g.feed(nmea("GPGGA,083559.00,1046.7880,N,10641.9400,E,1,08,0.9,10.0,M,0.0,M,,"))
    g.feed(nmea("GNRMC,083559.00,A,1046.7880,N,10641.9400,E,21.60,135.0,011226,,,A"))
    f = g.latest()
    assert f.valid and abs(f.lat - 10.77980) < 1e-4 and abs(f.lon - 106.699) < 1e-3
    assert abs(f.speed_kmh - 40.0) < 0.1 and f.heading == 135.0 and f.sats == 8
    g.feed(nmea("GNRMC,083600.00,V,,,,,,,011226,,,N"))
    assert not g.latest().valid


# ---------------- traffic light ----------------
def _light(color_bgr):
    img = np.zeros((60, 24, 3), np.uint8)
    img[5:20, 4:20] = color_bgr
    return img


def test_light_color():
    assert classify_light_color(_light((30, 30, 250)))[0] == "red"
    assert classify_light_color(_light((90, 230, 40)))[0] == "green"
    assert classify_light_color(np.zeros((60, 24, 3), np.uint8))[0] == "unknown"
    lt = LightStateTracker(3)
    changes = [lt.update(c)[1] for c in ["red"] * 4 + ["green"] * 4]
    assert lt.state == "green" and "red" in changes


# ---------------- alerts ----------------
class FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, text, **kw):
        self.said.append(text)


def test_alert_cooldown_and_overspeed():
    sp = FakeSpeaker()
    am = AlertManager(DEFAULTS["alerts"], sp, DEFAULTS["risk"])
    assert am.notify("k", "A", cooldown_s=5, now=0)
    assert not am.notify("k", "A", cooldown_s=5, now=3)
    assert am.notify("k", "A", cooldown_s=5, now=6)
    assert am.check_overspeed(52, 50, now=10) == 1      # vượt 1–5 km/h: chỉ hiện chữ
    am.check_overspeed(60, 50, now=11)
    assert not any("quá tốc độ" in s for s in sp.said)  # chưa đủ 1,5 giây
    am.check_overspeed(60, 50, now=13.5)
    assert any("quá tốc độ" in s for s in sp.said)
