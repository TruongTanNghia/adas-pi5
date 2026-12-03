"""Chỉ đường OpenStreetMap (không cần key): chuẩn hoá địa chỉ, câu hướng dẫn tiếng Việt, OSRM -> Route,
Navigator tự chọn OSM khi không có Google key. Không gọi mạng."""
import time

from adas.config import load_config
from adas.geo import encode_polyline, interpolate_along
from adas.gps import GpsFix
from adas.navigation import Navigator, route_from_osrm
from adas.osm_nav import OsrmClient, normalize_query, osrm_instruction, parse_latlon, short_place


def test_normalize_query_vietnam_addresses():
    assert normalize_query("Chợ Bến Thành, Quận 1, TP.HCM") == "Chợ Bến Thành, Thành phố Hồ Chí Minh"
    assert normalize_query("Bến xe Miền Đông,  Quận Bình Thạnh, tphcm") == "Bến xe Miền Đông, Thành phố Hồ Chí Minh"
    assert normalize_query("Công viên Quang Trung, Q.12, HCM") == "Công viên Quang Trung, Thành phố Hồ Chí Minh"
    assert normalize_query("Hồ Gươm, HN") == "Hồ Gươm, Hà Nội"
    assert normalize_query("Chợ Đà Lạt, TP. Đà Lạt") == "Chợ Đà Lạt, Thành phố Đà Lạt"
    assert normalize_query("Quận 1") == "Quận 1"                    # chỉ có tên quận -> giữ nguyên


def test_parse_latlon_and_short_place():
    assert parse_latlon("10.7725, 106.698") == (10.7725, 106.698)
    assert parse_latlon(" 21.03 105.85 ") == (21.03, 105.85)
    assert parse_latlon("Chợ Bến Thành") is None and parse_latlon("95, 106") is None
    assert short_place("Chợ Bến Thành, Công trường Quách Thị Trang, Khu phố 1, Phường Bến Thành, "
                       "Thành phố Hồ Chí Minh, 71009, Việt Nam") == "Chợ Bến Thành, Phường Bến Thành"
    assert short_place("Hồ Gươm, Hà Nội") == "Hồ Gươm, Hà Nội"


def step(typ, mod=None, name="", **m):
    return {"maneuver": {"type": typ, "modifier": mod, **m}, "name": name}


def test_osrm_instructions_vietnamese():
    assert osrm_instruction(step("depart", "left", "Lê Lợi", bearing_after=310)) == \
        ("Đi về hướng tây bắc trên Lê Lợi", "DEPART")
    assert osrm_instruction(step("turn", "right", "Lê Lợi")) == ("Rẽ phải vào Lê Lợi", "TURN_RIGHT")
    assert osrm_instruction(step("turn", "left")) == ("Rẽ trái", "TURN_LEFT")
    assert osrm_instruction(step("turn", "uturn", "Hai Bà Trưng")) == ("Quay đầu vào Hai Bà Trưng", "UTURN_LEFT")
    assert osrm_instruction(step("end of road", "left", "Nam Kỳ Khởi Nghĩa")) == \
        ("Đến cuối đường, rẽ trái vào Nam Kỳ Khởi Nghĩa", "TURN_LEFT")
    assert osrm_instruction(step("roundabout", "right", "Lê Duẩn", exit=3)) == \
        ("Vào vòng xuyến, đi theo lối ra thứ ba vào Lê Duẩn", "ROUNDABOUT_RIGHT")
    assert osrm_instruction(step("roundabout", "left", exit=1))[0] == "Vào vòng xuyến, đi theo lối ra thứ nhất"
    assert osrm_instruction(step("fork", "slight left", "Phan Thúc Duyện")) == \
        ("Đi theo nhánh bên trái vào Phan Thúc Duyện", "FORK_LEFT")
    assert osrm_instruction(step("new name", "straight", "Cầu Kiệu")) == ("Đi tiếp vào Cầu Kiệu", "NAME_CHANGE")
    assert osrm_instruction(step("continue", "straight")) == ("Tiếp tục đi thẳng", "STRAIGHT")
    assert osrm_instruction(step("continue", "left", "Lý Tự Trọng")) == \
        ("Rẽ trái để đi tiếp trên Lý Tự Trọng", "TURN_LEFT")
    assert osrm_instruction(step("off ramp", "slight right", "Võ Văn Kiệt"))[1] == "RAMP_RIGHT"


def osrm_response():
    """Tuyến giả 3 đoạn quanh Nhà thờ Đức Bà: đi thẳng -> vòng xuyến (+ bước 'exit roundabout') -> rẽ phải -> đến."""
    a, b, c, d, e = (10.7790, 106.6990), (10.7800, 106.7000), (10.7802, 106.7003), (10.7810, 106.7010), (10.7800, 106.7025)
    st = [
        {"maneuver": {"type": "depart", "bearing_after": 45}, "name": "Công xã Paris", "distance": 155, "duration": 20,
         "geometry": encode_polyline([a, b])},
        {"maneuver": {"type": "roundabout", "modifier": "right", "exit": 2}, "name": "Lê Duẩn", "distance": 40,
         "duration": 6, "geometry": encode_polyline([b, c])},
        {"maneuver": {"type": "exit roundabout", "modifier": "right"}, "name": "Lê Duẩn", "distance": 115,
         "duration": 12, "geometry": encode_polyline([c, d])},
        {"maneuver": {"type": "turn", "modifier": "right"}, "name": "Pasteur", "distance": 190, "duration": 25,
         "geometry": encode_polyline([d, e])},
        {"maneuver": {"type": "arrive"}, "name": "Pasteur", "distance": 0, "duration": 0,
         "geometry": encode_polyline([e, e])},
    ]
    return {"code": "Ok", "routes": [{"distance": 500, "duration": 63, "geometry": encode_polyline([a, b, c, d, e]),
                                       "legs": [{"steps": st}]}]}


def test_route_from_osrm_merges_roundabout_exit_and_drops_arrive():
    r = route_from_osrm(osrm_response(), "Chợ Bến Thành")
    assert [s.maneuver for s in r.steps] == ["DEPART", "ROUNDABOUT_RIGHT", "TURN_RIGHT"]
    assert r.steps[1].instruction == "Vào vòng xuyến, đi theo lối ra thứ hai vào Lê Duẩn"
    assert r.steps[1].distance_m == 155 and len(r.steps[1].points) == 3    # gộp đoạn ra khỏi vòng xuyến
    assert r.distance_m == 500 and r.duration_s == 63 and r.destination == "Chợ Bến Thành"
    assert len(r.points) == 5 and abs(r.step_end_cum[-1] - r.length_m) < 1e-6


def test_osrm_url_with_heading():
    c = OsrmClient("https://osrm.example/", "driving")
    u = c.url((10.5, 106.5), (10.6, 106.7), heading=361.4)
    assert u.startswith("https://osrm.example/route/v1/driving/106.500000,10.500000;106.700000,10.600000?")
    assert "steps=true" in u and "geometries=polyline" in u and u.endswith("&bearings=1,60;")
    assert "bearings" not in c.url((10.5, 106.5), (10.6, 106.7))


class FakeGps:
    source = "fake"

    def __init__(self):
        self.fix = GpsFix(lat=10.7790, lon=106.6990, speed_kmh=0, heading=0, valid=True, ts=time.monotonic())

    def latest(self):
        return self.fix


class FakeAlerts:
    def __init__(self):
        self.said = []

    def notify(self, key, text, **kw):
        self.said.append(text)
        return True


def test_navigator_uses_osm_without_google_key():
    cfg = load_config(None)["navigation"]
    cfg["routes_api_key"] = ""
    gps, alerts = FakeGps(), FakeAlerts()
    nav = Navigator(cfg, gps, alerts)
    assert nav.provider == "osm" and nav.client is None
    searches, routes = [], []

    class Geo:
        def search(self, q, near=None):
            searches.append((q, near))
            return 10.7800, 106.7025, "Chợ Bến Thành, Phường Bến Thành"

    class Osrm:
        def compute(self, origin, dest, heading=None):
            routes.append((origin, dest))
            return osrm_response()

    nav.geocoder, nav.osm = Geo(), Osrm()
    res = nav.set_destination("Chợ Bến Thành, Quận 1, TP.HCM")
    assert res["ok"], res
    assert searches == [("Chợ Bến Thành, Quận 1, TP.HCM", (10.7790, 106.6990))]   # tìm quanh vị trí xe
    assert routes[0][1] == (10.7800, 106.7025)
    assert res["route"]["destination"] == "Chợ Bến Thành, Phường Bến Thành"        # tên đã tìm được, để kiểm tra
    assert nav.snapshot()["provider"] == "osm"
    assert "Đi về hướng đông bắc trên Công xã Paris" in alerts.said

    # chạy theo tuyến: đọc câu vòng xuyến / rẽ phải
    route = nav.route
    s = 0.0
    while s <= route.length_m:
        (lat, lon), brg = interpolate_along(route.points, route.cum, s)
        gps.fix = GpsFix(lat=lat, lon=lon, speed_kmh=36, heading=brg, valid=True, ts=time.monotonic())
        nav.tick()
        s += 5
    said = "\n".join(alerts.said)
    assert "vào vòng xuyến, đi theo lối ra thứ hai vào Lê Duẩn" in said
    assert "Rẽ phải vào Pasteur" in alerts.said
    assert alerts.said[-1] == "Bạn đã đến nơi."

    # nhập thẳng tọa độ -> không cần tìm địa điểm
    assert nav.set_destination("10.7800, 106.7025")["ok"] and len(searches) == 1


def test_navigator_osm_reroute_reuses_coordinates():
    cfg = load_config(None)["navigation"]
    cfg["routes_api_key"] = ""
    gps, alerts = FakeGps(), FakeAlerts()
    nav = Navigator(cfg, gps, alerts)
    searches, routes = [], []

    class Geo:
        def search(self, q, near=None):
            searches.append(q)
            return 10.7800, 106.7025, "Chợ Bến Thành, Phường Bến Thành"

    class Osrm:
        def compute(self, origin, dest, heading=None):
            routes.append(dest)
            return osrm_response()

    nav.geocoder, nav.osm = Geo(), Osrm()
    assert nav.set_destination("Chợ Bến Thành")["ok"]
    gps.fix = GpsFix(lat=10.7830, lon=106.6990, speed_kmh=30, heading=0, valid=True, ts=time.monotonic())  # lệch ~400 m
    for _ in range(cfg["offroute_fixes"] + 1):
        nav.tick()
    time.sleep(0.3)
    assert any("lệch lộ trình" in t for t in alerts.said)
    assert routes == [(10.7800, 106.7025), (10.7800, 106.7025)] and searches == ["Chợ Bến Thành"]


def test_navigator_google_key_still_preferred():
    cfg = load_config(None)["navigation"]
    cfg["routes_api_key"] = "KEY"
    nav = Navigator(cfg, FakeGps(), FakeAlerts())
    assert nav.provider == "google" and nav.osm is None
    cfg["provider"] = "osm"
    assert Navigator(cfg, FakeGps(), FakeAlerts()).provider == "osm"
