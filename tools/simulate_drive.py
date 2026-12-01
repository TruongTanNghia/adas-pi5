"""Mô phỏng toàn bộ luồng cảnh báo giao thông trên tuyến demo – không cần camera, GPS, loa hay API key.

    python tools/simulate_drive.py               # 2 lượt chạy, in dòng thời gian các câu cảnh báo
    python tools/simulate_drive.py --passes 1 --speed 45

Kịch bản (điểm mẫu: data/demo_points.geojson, tạo bằng tools/make_demo_points.py):
  Lượt 1: giới hạn mặc định TT 38/2024 -> báo trước biển 40 + camera phạt nguội -> đi qua biển, giới hạn 40
          -> chạy 47–53 km/h: quá tốc độ mức 2 (đọc) rồi mức 3 (beep) -> rẽ vào Lê Lợi: giới hạn biển hết hiệu lực
          -> trường học + biển 30 -> biển hết hạn chế -> camera giám sát; camera "nhìn thấy" biển W.224 -> TỰ HỌC.
  Lượt 2: biển W.224 đã học được báo trước từ CSDL khi camera chưa thấy; camera thấy lại -> không đọc lặp, +1 lần xác nhận.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.alerts import AlertManager  # noqa: E402
from adas.config import load_config, resolve_path  # noqa: E402
from adas.geo import interpolate_along  # noqa: E402
from adas.gps import GpsFix  # noqa: E402
from adas.navigation import Navigator, route_from_api  # noqa: E402
from adas.pointdb import PointDB  # noqa: E402
from adas.road_alerts import RoadAlertEngine  # noqa: E402
from adas.signs import SignCatalog  # noqa: E402
from adas.speed_limit import SpeedLimitResolver, SpeedRules  # noqa: E402

# (từ mét thứ, tốc độ km/h)
PROFILE = [(0, 38), (260, 47), (380, 53), (480, 39), (600, 45), (730, 34), (900, 45), (1190, 30)]
CAMERA_SEES = [(1040, "W.224", (1000, 200, 1060, 260))]   # (mét thứ, nhãn model, khung bao trên ảnh 1280x720)


class FakeGps:
    source = "sim"

    def __init__(self):
        self.fix = GpsFix(valid=False)

    def latest(self):
        return self.fix

    def speed_kmh(self):
        return self.fix.speed_kmh if self.fix.valid else None


class Clock:
    t = 0.0


class PrintSpeaker:
    """Thay loa: in câu nói kèm thời điểm, vị trí, giới hạn hiện hành."""

    def __init__(self, clock, state):
        self.clock, self.state = clock, state
        self.said = []

    def say(self, text, priority=5, ttl=5.0, beep=False):
        s = self.state
        self.said.append(text)
        lim = s["resolver"].current() if "resolver" in s else None
        print(f"  {self.clock.t:6.1f}s {s.get('s', 0):5.0f}m {s.get('v', 0):3.0f}km/h "
              f"[≤{lim.value if lim else '?':>3} {lim.label if lim else '':<26}] "
              f"{'🔔 ' if beep else '🔊 '}{text}")


def speed_at(s, profile, fixed=None):
    if fixed:
        return fixed
    v = profile[0][1]
    for start, kmh in profile:
        if s >= start:
            v = kmh
    return v


def run(passes=2, fixed_speed=None, dt=0.2, cfg=None, quiet=False):
    cfg = cfg or load_config(ROOT / "config.yaml")
    cfg["road_alerts"]["remember_zone"] = False
    clock, view = Clock(), {}
    speaker = PrintSpeaker(clock, view)
    if quiet:
        speaker.say = lambda text, **kw: speaker.said.append(text)
    alerts = AlertManager(cfg["alerts"], speaker, cfg["risk"])
    gps = FakeGps()
    db = PointDB(":memory:")
    db.import_geojson(resolve_path(cfg["road_alerts"]["demo_points"]), default_source="demo")
    resolver = SpeedLimitResolver(cfg["speed_limit"], SpeedRules.load(resolve_path(cfg["speed_limit"]["rules"])))
    catalog = SignCatalog(resolve_path(cfg["models"]["signs"]["catalog"]))
    engine = RoadAlertEngine(cfg, db, resolver, gps, alerts, catalog)
    nav_cfg = dict(cfg["navigation"], routes_api_key="")
    nav = Navigator(nav_cfg, gps, alerts)
    route = route_from_api(json.loads((ROOT / "data/demo_route.json").read_text(encoding="utf-8")), "demo")

    view["resolver"] = resolver
    for k in range(1, passes + 1):
        if not quiet:
            print(f"\n===== LƯỢT {k} – {route.length_m:.0f} m, CSDL {db.count()} điểm =====")
        view.update(s=0.0, v=0.0)
        nav.set_destination("demo")
        s, seen = 0.0, set()
        while s <= route.length_m:
            v = speed_at(s, PROFILE, fixed_speed)
            (lat, lon), brg = interpolate_along(route.points, route.cum, s)
            gps.fix = GpsFix(lat=lat, lon=lon, speed_kmh=v, heading=brg, sats=10, hdop=0.9, valid=True,
                             ts=time.monotonic(), source="sim")
            view.update(s=s, v=v)
            nav.tick(gps.fix)
            engine.tick(gps.fix, now=clock.t)
            for at, label, box in CAMERA_SEES:
                if at <= s and (k, at) not in seen:
                    seen.add((k, at))
                    info = catalog.lookup(label)
                    res = engine.on_camera_sign(info, box, (1280, 720), now=clock.t)
                    ev = res["learned"] or {}
                    if not quiet:
                        print(f"  {clock.t:6.1f}s {s:5.0f}m  📷 camera xác nhận {info.code} – "
                              f"{'đã báo trước, không đọc lại' if not res['spoken'] else 'đọc tên biển'}; "
                              f"tự học: điểm #{ev.get('id')} {ev.get('status')} ({ev.get('confirmations')} lần, "
                              f"tin cậy {ev.get('confidence')})")
            s += v / 3.6 * dt
            clock.t += dt
        clock.t += 30.0
    return {"said": speaker.said, "db": db, "engine": engine, "resolver": resolver}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--passes", type=int, default=2)
    ap.add_argument("--speed", type=float, help="tốc độ cố định (km/h) thay cho kịch bản")
    a = ap.parse_args()
    res = run(a.passes, a.speed)
    print(f"\nCSDL sau mô phỏng: {res['db'].stats()}")


if __name__ == "__main__":
    main()
