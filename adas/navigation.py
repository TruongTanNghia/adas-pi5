"""Chỉ đường: Google Maps Platform – Routes API (khi có key) hoặc OpenStreetMap/OSRM (miễn phí, không cần key).

Luồng: GPS -> chiếu vị trí lên tuyến -> khoảng cách tới điểm rẽ kế tiếp
      -> đọc hướng dẫn tiếng Việt ở các mốc 800 / 300 / 100 m và lúc sắp rẽ
      -> lệch tuyến quá X m trong N lần liên tiếp -> tự tính lại lộ trình.
"""
from __future__ import annotations

import bisect
import json
import logging
import threading
import time
from dataclasses import dataclass, field

from .config import resolve_path
from .geo import (LatLon, LocalProjector, cumulative_distances, decode_polyline, haversine_m,
                  project_to_segment)
from .osm_nav import NominatimGeocoder, OsrmClient, osrm_instruction, parse_latlon
from .vi_text import distance_phrase, duration_phrase, first_line, lower_first

log = logging.getLogger(__name__)

NO_GPS = ("Chưa có tín hiệu GPS nên chưa biết xe đang ở đâu để tìm đường. Đặt ăng-ten GPS ngoài trời hoặc sát "
          "cửa sổ (lần đầu có thể mất vài phút). Muốn thử chỉ đường trong nhà: chạy ./run.sh --gps sim")


def nav_error(e: Exception) -> str:
    """Lỗi mạng của requests (mất mạng, DNS, hết giờ, SSL) -> câu dễ hiểu; lỗi khác giữ nguyên."""
    try:
        from requests.exceptions import RequestException
    except ImportError:
        return str(e)
    if isinstance(e, RequestException):
        return ("Không kết nối được máy chủ bản đồ để tìm đường – kiểm tra Internet của Pi (Wi-Fi / 4G) và giờ "
                f"hệ thống rồi thử lại ({type(e).__name__})")
    return str(e)

ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
FIELD_MASK = ",".join([
    "routes.distanceMeters",
    "routes.duration",
    "routes.polyline.encodedPolyline",
    "routes.legs.steps.distanceMeters",
    "routes.legs.steps.staticDuration",
    "routes.legs.steps.polyline.encodedPolyline",
    "routes.legs.steps.navigationInstruction",
    "routes.legs.steps.startLocation",
    "routes.legs.steps.endLocation",
])


def parse_duration(s) -> float:
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        return float(s)
    return float(str(s).rstrip("s") or 0)


def _latlng(loc: dict | None) -> LatLon | None:
    if not loc:
        return None
    ll = loc.get("latLng", loc)
    if "latitude" in ll and "longitude" in ll:
        return float(ll["latitude"]), float(ll["longitude"])
    return None


@dataclass
class Step:
    index: int
    instruction: str
    maneuver: str
    distance_m: float
    duration_s: float
    points: list[LatLon]


@dataclass
class Route:
    steps: list[Step]
    points: list[LatLon]
    cum: list[float]
    step_end_cum: list[float]
    distance_m: float
    duration_s: float
    destination: str = ""
    version: int = 0
    is_demo: bool = False

    @property
    def length_m(self) -> float:
        return self.cum[-1] if self.cum else 0.0

    def to_dict(self) -> dict:
        return {
            "version": self.version, "destination": self.destination, "is_demo": self.is_demo,
            "distance_m": round(self.distance_m), "duration_s": round(self.duration_s),
            "path": [[round(a, 6), round(b, 6)] for a, b in self.points],
            "steps": [{"i": s.index, "instruction": s.instruction, "maneuver": s.maneuver,
                       "distance_m": round(s.distance_m), "end": [round(s.points[-1][0], 6),
                                                                  round(s.points[-1][1], 6)]}
                      for s in self.steps],
        }


def route_from_api(resp: dict, destination: str = "") -> Route:
    """Chuyển JSON computeRoutes -> Route. Ném ValueError nếu không có tuyến."""
    routes = resp.get("routes") or []
    if not routes:
        raise ValueError("Google không tìm được lộ trình tới địa điểm này")
    r = routes[0]
    steps: list[Step] = []
    for leg in r.get("legs") or []:
        for st in leg.get("steps") or []:
            pts = decode_polyline(((st.get("polyline") or {}).get("encodedPolyline")) or "")
            if len(pts) < 2:
                a, b = _latlng(st.get("startLocation")), _latlng(st.get("endLocation"))
                pts = [p for p in (a, b) if p]
            if len(pts) < 2:
                continue
            ni = st.get("navigationInstruction") or {}
            steps.append(Step(index=len(steps), instruction=first_line(ni.get("instructions", "")),
                              maneuver=ni.get("maneuver", "MANEUVER_UNSPECIFIED"),
                              distance_m=float(st.get("distanceMeters", 0) or 0),
                              duration_s=parse_duration(st.get("staticDuration")), points=pts))
    if not steps:  # field mask thiếu steps -> dùng polyline tổng
        pts = decode_polyline(((r.get("polyline") or {}).get("encodedPolyline")) or "")
        if len(pts) < 2:
            raise ValueError("Phản hồi Routes API không có polyline")
        steps = [Step(0, "Đi theo lộ trình", "DEPART", float(r.get("distanceMeters", 0)),
                      parse_duration(r.get("duration")), pts)]
    return build_route(steps, float(r.get("distanceMeters", 0) or 0), parse_duration(r.get("duration")),
                       destination)


def route_from_osrm(resp: dict, destination: str = "") -> Route:
    """Chuyển JSON route của OSRM -> Route (bỏ bước 'arrive' dài 0 m; đến nơi do Navigator xử lý)."""
    routes = resp.get("routes") or []
    if not routes:
        raise ValueError("Không tìm được lộ trình tới địa điểm này")
    r = routes[0]
    steps: list[Step] = []
    for leg in r.get("legs") or []:
        for st in leg.get("steps") or []:
            typ = (st.get("maneuver") or {}).get("type")
            if typ == "arrive":
                continue
            pts = decode_polyline(st.get("geometry") or "")
            if len(pts) < 2:
                continue
            if typ in ("exit roundabout", "exit rotary") and steps:
                # "Vào vòng xuyến, lối ra thứ N" đã nói đủ -> gộp đoạn ra vòng xuyến vào bước trước
                prev = steps[-1]
                prev.points += pts[1:]
                prev.distance_m += float(st.get("distance") or 0)
                prev.duration_s += float(st.get("duration") or 0)
                continue
            text, code = osrm_instruction(st)
            steps.append(Step(index=len(steps), instruction=text, maneuver=code,
                              distance_m=float(st.get("distance") or 0), duration_s=float(st.get("duration") or 0),
                              points=pts))
    if not steps:
        pts = decode_polyline(r.get("geometry") or "")
        if len(pts) < 2:
            raise ValueError("Phản hồi OSRM không có đường đi")
        steps = [Step(0, "Đi theo lộ trình", "DEPART", float(r.get("distance") or 0),
                      float(r.get("duration") or 0), pts)]
    return build_route(steps, float(r.get("distance") or 0), float(r.get("duration") or 0), destination)


def build_route(steps: list[Step], distance_m: float, duration_s: float, destination: str = "") -> Route:
    points: list[LatLon] = []
    step_end_idx: list[int] = []
    for st in steps:
        for p in st.points:
            if points and haversine_m(*points[-1], *p) < 0.3:
                continue
            points.append(p)
        step_end_idx.append(len(points) - 1)
    cum = cumulative_distances(points)
    step_end_cum = [cum[i] for i in step_end_idx]
    if not distance_m:
        distance_m = cum[-1]
    return Route(steps, points, cum, step_end_cum, distance_m, duration_s, destination)


@dataclass
class Progress:
    along_m: float
    offroute_m: float
    seg: int
    step_idx: int
    dist_to_maneuver_m: float
    remaining_m: float
    snapped: LatLon


class RouteProgress:
    """Chiếu vị trí xe lên tuyến. Tìm cục bộ quanh đoạn trước đó, lệch xa thì tìm toàn tuyến."""

    def __init__(self, route: Route, window_back: int = 10, window_fwd: int = 300):
        self.route = route
        self.hint = 0
        self.wb, self.wf = window_back, window_fwd

    def _search(self, lat, lon, lo, hi):
        proj = LocalProjector(lat, lon)
        pts = self.route.points
        best = None
        prev_xy = proj.to_xy(*pts[lo])
        for i in range(lo, hi):
            nxt_xy = proj.to_xy(*pts[i + 1])
            t, dist, _, _ = project_to_segment(0.0, 0.0, *prev_xy, *nxt_xy)
            if best is None or dist < best[1] - 1e-6:
                best = (i, dist, t)
            prev_xy = nxt_xy
        return best

    def locate(self, lat: float, lon: float, global_if_far_m: float = 80.0) -> Progress:
        r = self.route
        nseg = len(r.points) - 1
        lo, hi = max(0, self.hint - self.wb), min(nseg, self.hint + self.wf)
        best = self._search(lat, lon, lo, hi)
        if best[1] > global_if_far_m and (lo > 0 or hi < nseg):
            g = self._search(lat, lon, 0, nseg)
            if g[1] < best[1]:
                best = g
        i, dist, t = best
        self.hint = i
        along = r.cum[i] + t * (r.cum[i + 1] - r.cum[i])
        k = min(bisect.bisect_right(r.step_end_cum, along + 0.5), len(r.steps) - 1)
        to_man = max(0.0, r.step_end_cum[k] - along)
        a, b = r.points[i], r.points[i + 1]
        snapped = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        return Progress(along, dist, i, k, to_man, max(0.0, r.length_m - along), snapped)


class GoogleRoutesClient:
    def __init__(self, api_key: str, travel_mode="DRIVE", routing_preference="TRAFFIC_AWARE",
                 language="vi", region="vn", timeout=10.0):
        self.api_key = api_key
        self.travel_mode, self.routing_preference = travel_mode, routing_preference
        self.language, self.region, self.timeout = language, region, timeout

    def build_body(self, origin: LatLon, destination, heading: float | None = None) -> dict:
        origin_loc: dict = {"latLng": {"latitude": origin[0], "longitude": origin[1]}}
        if heading is not None:
            origin_loc["heading"] = int(round(heading)) % 360
        if isinstance(destination, (tuple, list)):
            dest = {"location": {"latLng": {"latitude": float(destination[0]), "longitude": float(destination[1])}}}
        else:
            dest = {"address": str(destination)}
        body = {
            "origin": {"location": origin_loc},
            "destination": dest,
            "travelMode": self.travel_mode,
            "languageCode": self.language,
            "regionCode": self.region,
            "units": "METRIC",
            "polylineQuality": "HIGH_QUALITY",
        }
        if self.travel_mode in ("DRIVE", "TWO_WHEELER") and self.routing_preference:
            body["routingPreference"] = self.routing_preference
        return body

    def compute(self, origin: LatLon, destination, heading: float | None = None) -> dict:
        import requests

        resp = requests.post(
            ROUTES_URL,
            json=self.build_body(origin, destination, heading),
            headers={"Content-Type": "application/json", "X-Goog-Api-Key": self.api_key,
                     "X-Goog-FieldMask": FIELD_MASK},
            timeout=self.timeout,
        )
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code != 200:
            msg = (data.get("error") or {}).get("message") or resp.text[:300]
            raise RuntimeError(f"Routes API lỗi {resp.status_code}: {msg}")
        return data


@dataclass
class NavState:
    status: str = "idle"          # idle | routing | navigating | rerouting | arrived | error
    message: str = ""
    destination: str = ""
    instruction: str = ""
    maneuver: str = ""
    dist_to_maneuver_m: float | None = None
    remaining_m: float | None = None
    eta_s: float | None = None
    offroute_m: float | None = None
    route_version: int = 0
    step_idx: int = 0
    is_demo: bool = False
    snapped: LatLon | None = None
    extra: dict = field(default_factory=dict)


class Navigator:
    def __init__(self, nav_cfg: dict, gps, alerts=None):
        self.cfg = nav_cfg
        self.gps = gps
        self.alerts = alerts
        provider = str(nav_cfg.get("provider") or "auto").lower()   # auto | google | osm
        self.client = (GoogleRoutesClient(nav_cfg["routes_api_key"], nav_cfg["travel_mode"],
                                          nav_cfg.get("routing_preference"), nav_cfg["language"],
                                          nav_cfg["region"])
                       if nav_cfg.get("routes_api_key") and provider in ("auto", "google") else None)
        # không có Google key -> OpenStreetMap (OSRM + Nominatim), miễn phí
        osm = nav_cfg.get("osm") or {}
        use_osm = self.client is None and provider in ("auto", "osm")
        self.osm = OsrmClient(osm.get("router_url") or "https://router.project-osrm.org",
                              osm.get("profile") or "driving") if use_osm else None
        self.geocoder = NominatimGeocoder(osm.get("geocoder_url") or "https://nominatim.openstreetmap.org",
                                          osm.get("search_radius_km", 30)) if use_osm else None
        self._lock = threading.RLock()
        self.route: Route | None = None
        self.progress: RouteProgress | None = None
        self.state = NavState()
        self._version = 0
        self._announced: set = set()
        self._off_count = 0
        self._last_reroute = 0.0
        self._last_dest = None
        self._rerouting = False
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="nav", daemon=True)
        # vị trí GPS thật cuối cùng: trong nhà / hầm xe mất GPS vẫn tìm đường được từ chỗ xe đỗ
        self._pos_file = resolve_path(nav_cfg.get("last_position_file") or "data/last_position.json")
        self.last_pos: LatLon | None = self._load_last_pos()
        self._pos_saved: tuple[float, LatLon] | None = None

    # ---------- vòng lặp ----------
    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._running = False

    def _loop(self):
        while self._running:
            try:
                fix = self.gps.latest()
                self.remember(fix)
                self.tick(fix)
            except Exception:
                log.exception("Lỗi navigation tick")
            time.sleep(0.5)

    def _load_last_pos(self) -> LatLon | None:
        try:
            d = json.loads(self._pos_file.read_text(encoding="utf-8"))
            return float(d["lat"]), float(d["lon"])
        except Exception:
            return None

    def remember(self, fix, now: float | None = None) -> None:
        """Ghi lại vị trí GPS thật (không ghi GPS mô phỏng); lưu ra tệp khi đi xa hơn 30 m, tối đa 30 s/lần."""
        if not fix.valid or fix.source != "serial":
            return
        now = time.monotonic() if now is None else now
        pos = (fix.lat, fix.lon)
        self.last_pos = pos
        last = self._pos_saved
        if last is None or (now - last[0] >= 30 and haversine_m(*last[1], *pos) > 30):
            try:
                self._pos_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._pos_file.with_suffix(".tmp")
                tmp.write_text(json.dumps({"lat": pos[0], "lon": pos[1], "time": time.time()}), encoding="utf-8")
                tmp.replace(self._pos_file)
                self._pos_saved = (now, pos)
            except OSError as e:
                log.debug("Không lưu được vị trí cuối: %s", e)

    def _say(self, key, text, priority=3, ttl=6.0, level="info"):
        if self.alerts and text:
            self.alerts.notify(key, text, level=level, priority=priority, cooldown_s=0, ttl_s=ttl)

    # ---------- API cho web ----------
    def route_for_sim(self):
        with self._lock:
            if self.route and self.state.status in ("navigating", "rerouting"):
                return self.route.version, self.route.points, self.route.cum
            return None

    @property
    def provider(self) -> str:
        return "google" if self.client is not None else "osm" if self.osm is not None else "none"

    def _compute(self, origin: LatLon, destination, heading: float | None, label: str | None):
        """-> (Route, điểm đến dùng khi tính lại đường). OSM: địa chỉ được đổi sang tọa độ một lần."""
        if self.client is not None:
            return route_from_api(self.client.compute(origin, destination, heading),
                                  label or str(destination)), destination
        if self.osm is not None:
            if isinstance(destination, (tuple, list)):
                dest = (float(destination[0]), float(destination[1]))
                name = label or f"{dest[0]:.5f}, {dest[1]:.5f}"
            else:
                dest, name = parse_latlon(destination), label or str(destination)
                if dest is None:
                    lat, lon, found = self.geocoder.search(str(destination), near=origin)
                    dest, name = (lat, lon), label or found
            return route_from_osrm(self.osm.compute(origin, dest, heading), name), dest
        raise RuntimeError("Chưa cấu hình dịch vụ chỉ đường – chỉ chạy được tuyến demo")

    def set_destination(self, destination, label: str | None = None) -> dict:
        """destination: địa chỉ / tên địa điểm (str), (lat, lon), hoặc 'demo'."""
        fix = self.gps.latest()
        is_demo = isinstance(destination, str) and destination.strip().lower() == "demo"
        with self._lock:
            self.state.status, self.state.message = "routing", "Đang tìm đường…"
        try:
            if is_demo:
                route, dest_key = self._load_demo(), destination
            else:
                if self.provider == "none":
                    raise RuntimeError("Chưa cấu hình dịch vụ chỉ đường – chỉ chạy được tuyến demo")
                if fix.valid:
                    origin, heading = (fix.lat, fix.lon), (fix.heading if fix.speed_kmh > 5 else None)
                elif self.last_pos is not None:
                    origin, heading = self.last_pos, None
                    log.info("Chưa có GPS – tìm đường từ vị trí cuối cùng đã biết %.5f, %.5f", *origin)
                else:
                    raise RuntimeError(NO_GPS)
                route, dest_key = self._compute(origin, destination, heading, label)
        except Exception as e:
            msg = nav_error(e)
            with self._lock:
                self.state = NavState(status="error", message=msg)
            log.warning("Tìm đường thất bại: %s", e)
            return {"ok": False, "error": msg}
        self._activate(route, dest_key)
        km = distance_phrase(route.length_m)
        self._say("nav:start", f"Bắt đầu dẫn đường. Quãng đường {km}, khoảng {duration_phrase(route.duration_s or route.length_m / 8.0)}.",
                  priority=3, ttl=10)
        if route.steps and route.steps[0].instruction:
            self._say("nav:step0", route.steps[0].instruction, priority=3, ttl=12)
        return {"ok": True, "route": route.to_dict()}

    def _load_demo(self) -> Route:
        path = resolve_path(self.cfg.get("demo_route", "data/demo_route.json"))
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        route = route_from_api(data, data.get("_label", "Tuyến demo"))
        route.is_demo = True
        return route

    def _activate(self, route: Route, destination):
        with self._lock:
            self._version += 1
            route.version = self._version
            self.route = route
            self.progress = RouteProgress(route)
            self._announced = set()
            self._off_count = 0
            self._last_dest = destination
            self.state = NavState(status="navigating", destination=route.destination,
                                  route_version=route.version, is_demo=route.is_demo,
                                  remaining_m=route.length_m, eta_s=route.duration_s)

    def cancel(self):
        with self._lock:
            self.route, self.progress = None, None
            self._version += 1
            self.state = NavState(status="idle", route_version=self._version)

    def route_dict(self) -> dict | None:
        with self._lock:
            return self.route.to_dict() if self.route else None

    def snapshot(self) -> dict:
        with self._lock:
            s = self.state
            return {
                "status": s.status, "message": s.message, "destination": s.destination,
                "instruction": s.instruction, "maneuver": s.maneuver,
                "dist_to_maneuver": None if s.dist_to_maneuver_m is None else round(s.dist_to_maneuver_m),
                "remaining_m": None if s.remaining_m is None else round(s.remaining_m),
                "eta_s": None if s.eta_s is None else round(s.eta_s),
                "offroute_m": None if s.offroute_m is None else round(s.offroute_m),
                "route_version": s.route_version if self.route else self._version,
                "step_idx": s.step_idx, "is_demo": s.is_demo,
                "snapped": s.snapped, "has_key": self.client is not None, "provider": self.provider,
            }

    # ---------- logic dẫn đường ----------
    def tick(self, fix=None):
        fix = fix or self.gps.latest()
        with self._lock:
            route, prog = self.route, self.progress
            if not route or not prog or self.state.status not in ("navigating", "rerouting"):
                return
            if not fix.valid:
                self.state.message = "Mất tín hiệu GPS"
                return
            p = prog.locate(fix.lat, fix.lon)
            st = self.state
            st.offroute_m, st.remaining_m, st.step_idx, st.snapped = p.offroute_m, p.remaining_m, p.step_idx, p.snapped
            st.message = ""
            # thời gian còn lại: tỉ lệ theo thời lượng Google ước tính
            if route.duration_s and route.length_m:
                st.eta_s = route.duration_s * p.remaining_m / route.length_m

            # đến nơi
            if p.remaining_m <= self.cfg["arrive_m"] and p.offroute_m < self.cfg["offroute_m"]:
                st.status, st.instruction, st.maneuver = "arrived", "Đã đến nơi", "DESTINATION"
                st.dist_to_maneuver_m = 0
                self._say("nav:arrived", "Bạn đã đến nơi.", priority=3, ttl=10)
                return

            # lệch tuyến
            if p.offroute_m > self.cfg["offroute_m"]:
                self._off_count += 1
            else:
                self._off_count = 0
            if (self._off_count >= self.cfg["offroute_fixes"] and self.provider != "none"
                    and not route.is_demo and not self._rerouting
                    and time.monotonic() - self._last_reroute > self.cfg["reroute_cooldown_s"]):
                self._last_reroute = time.monotonic()
                self._rerouting = True
                st.status = "rerouting"
                self._say("nav:reroute", "Bạn đã đi lệch lộ trình. Đang tính lại đường.", priority=3)
                threading.Thread(target=self._reroute, daemon=True).start()

            # hướng dẫn kế tiếp = chỉ dẫn của bước sau (Google mô tả thao tác ở ĐẦU mỗi bước)
            j = p.step_idx + 1
            if j < len(route.steps):
                nxt = route.steps[j]
                st.instruction, st.maneuver = nxt.instruction, nxt.maneuver
                st.dist_to_maneuver_m = p.dist_to_maneuver_m
                self._announce(j, nxt, p.dist_to_maneuver_m, fix.speed_kmh)
            else:
                st.instruction, st.maneuver = "Đi tiếp tới điểm đến", "DESTINATION"
                st.dist_to_maneuver_m = p.remaining_m
                self._announce(j, None, p.remaining_m, fix.speed_kmh)

    def _announce(self, j: int, step: Step | None, d: float, speed_kmh: float):
        bands = sorted(self.cfg["announce_m"])
        now_m = max(self.cfg["now_m"], (speed_kmh or 0) / 3.6 * 3.0)
        text = step.instruction if step else "điểm đến"
        if d <= now_m:
            if (j, "now") not in self._announced:
                self._announced.add((j, "now"))
                for b in bands:
                    self._announced.add((j, b))
                say = text if step else "Bạn sắp đến nơi"
                self._say(f"nav:{j}:now", say, priority=2, ttl=4)
            return
        band = next((b for b in bands if d <= b), None)
        if band is None or (j, band) in self._announced:
            return
        for b in bands:
            if b >= band:
                self._announced.add((j, b))
        if step:
            self._say(f"nav:{j}:{band}", f"Sau {distance_phrase(d)}, {lower_first(text)}", priority=3, ttl=6)
        else:
            self._say(f"nav:{j}:{band}", f"Còn {distance_phrase(d)} nữa là đến nơi", priority=3, ttl=6)

    def _reroute(self):
        try:
            fix = self.gps.latest()
            dest = self._last_dest
            heading = fix.heading if fix.speed_kmh > 5 else None
            route, dest = self._compute((fix.lat, fix.lon), dest, heading, self.state.destination)
            self._activate(route, dest)
            self._say("nav:rerouted", "Đã cập nhật lộ trình mới.", priority=3)
        except Exception as e:
            log.warning("Tính lại đường lỗi: %s", e)
            with self._lock:
                if self.route:
                    self.state.status = "navigating"
                    self.state.message = f"Không tính lại được đường: {e}"
        finally:
            self._rerouting = False
