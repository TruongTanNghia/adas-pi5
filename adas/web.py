"""Máy chủ web (FastAPI): video MJPEG, trạng thái realtime qua WebSocket, API dẫn đường
và API điểm cảnh báo (bản đồ, thêm camera 1 chạm, nhập/xuất).

Giao diện React đã build sẵn nằm ở adas/static (mã nguồn ở web/).
Mở trên màn hình xe: http://localhost:8000 – hoặc từ điện thoại cùng Wi-Fi: http://<ip-pi>:8000
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import resolve_path
from .pointdb import POINT_TYPES, PointDB
from .speed_limit import ROAD_LABEL, VEHICLE_LABEL

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent / "static"


class AppContext:
    def __init__(self, cfg, state, gps, navigator, alerts, speaker=None, road=None):
        self.cfg, self.state, self.gps, self.nav, self.alerts, self.speaker = cfg, state, gps, navigator, alerts, speaker
        self.road = road
        self.view = "sim"      # tab giao diện đang mở: "sim" (mô phỏng) | "camera" – xem POST /api/view

    def snapshot(self) -> dict:
        vision, cam_limit = self.state.get_vision()
        fix = self.gps.latest()
        sys = self.state.system_stats()
        if self.speaker is not None:
            sys["voice"] = self.speaker.engine_name
        road = self.road.snapshot() if self.road is not None else {}
        limit = (road.get("limit") or {}).get("value", cam_limit)
        gps = fix.to_dict()
        last = getattr(self.nav, "last_pos", None)
        if not fix.valid and last:              # chưa fix: giao diện hiện vị trí GPS thật cuối cùng (mũi tên xám)
            gps["last"] = [round(last[0], 6), round(last[1], 6)]
        over = road.get("overspeed") or self.alerts.overspeed
        return {
            "ts": time.time(),
            "vision": vision,
            "road": road,
            "speed_limit": limit,
            "overspeed": over.get("level", 0),
            "gps": gps,
            "nav": self.nav.snapshot(),
            "alerts": self.alerts.recent(6),
            "system": sys,
        }


def make_tile_cache(cfg):
    """Bộ đệm ô bản đồ OSM trên Pi, hoặc None nếu tắt / không dùng OSM."""
    osm = (cfg.get("navigation") or {}).get("osm") or {}
    tc = osm.get("tile_cache") or {}
    url = osm.get("tiles_url") or ""
    if not url or not tc.get("enabled", True):
        return None
    from .tile_cache import TileCache
    return TileCache(url, resolve_path(tc.get("dir", "data/tile_cache")), max_mb=tc.get("max_mb", 300),
                     max_age_days=tc.get("max_age_days", 30))


def create_app(ctx: AppContext) -> FastAPI:
    app = FastAPI(title="ADAS Pi5", docs_url="/api/docs")
    wcfg = ctx.cfg["web"]
    tiles = make_tile_cache(ctx.cfg)

    @app.get("/stream.mjpg")
    async def stream():
        period = 1.0 / max(1, int(wcfg.get("stream_fps", 15)))

        async def gen():
            last, sent_at = -1, 0.0
            while True:
                seq, jpg = ctx.state.get_jpeg()
                now = time.monotonic()
                # gửi khung mới; nếu camera đứng hình thì vẫn gửi lại mỗi giây để trình duyệt hiển thị
                if jpg is not None and (seq != last or now - sent_at > 1.0):
                    last, sent_at = seq, now
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                await asyncio.sleep(period)

        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-cache"})

    @app.get("/snapshot.jpg")
    def snapshot_jpg():
        _, jpg = ctx.state.get_jpeg()
        if jpg is None:
            return JSONResponse({"error": "chưa có khung hình"}, status_code=503)
        return Response(jpg, media_type="image/jpeg")

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        period = 1.0 / max(1, int(wcfg.get("ws_hz", 5)))
        try:
            while True:
                await sock.send_json(ctx.snapshot())
                await asyncio.sleep(period)
        except (WebSocketDisconnect, RuntimeError):
            pass
        except Exception as e:  # mạng chập chờn
            log.debug("ws đóng: %s", e)

    @app.get("/api/state")
    def api_state():
        return ctx.snapshot()

    @app.get("/api/config")
    def api_config():
        nav = ctx.cfg["navigation"]
        return {
            "maps_js_key": nav.get("maps_js_key") or "",
            "map_id": nav.get("map_id") or "DEMO_MAP_ID",
            "travel_mode": nav.get("travel_mode"),
            "favorites": nav.get("favorites") or [],
            "gps_source": ctx.gps.source,
            "has_routes_key": bool(nav.get("routes_api_key")),
            "route_provider": ctx.nav.provider,          # google | osm | none
            "tiles_url": "/tiles/{z}/{x}/{y}.png" if tiles else (nav.get("osm") or {}).get("tiles_url") or "",
            "ego_zone": ctx.cfg["risk"]["ego_zone"],
            "collision": bool(ctx.cfg["risk"].get("enabled")),
            "point_types": POINT_TYPES,
            "vehicles": VEHICLE_LABEL,
            "road_types": ROAD_LABEL,
            "announce_m": ctx.cfg["road_alerts"]["announce_m"],
        }

    # ---------------- điểm cảnh báo ----------------
    def _db() -> PointDB:
        if ctx.road is None:
            raise RuntimeError("Chưa bật CSDL điểm cảnh báo")
        return ctx.road.db

    @app.get("/api/points")
    def api_points(bbox: str | None = None, lat: float | None = None, lon: float | None = None,
                   radius: float = 3000.0, limit: int = 2000):
        """bbox=nam,tây,bắc,đông hoặc lat/lon/radius (mét)."""
        db = _db()
        if bbox:
            try:
                s, w, n, e = (float(x) for x in bbox.split(","))
            except ValueError:
                return JSONResponse({"error": "bbox = nam,tây,bắc,đông"}, status_code=400)
            pts = db.in_bbox(s, w, n, e, min(limit, 5000))
        elif lat is not None and lon is not None:
            pts = db.near(lat, lon, min(radius, 20000.0))[:limit]
        else:
            return JSONResponse({"error": "Cần bbox hoặc lat/lon"}, status_code=400)
        return {"points": [p.to_dict() for p in pts]}

    @app.post("/api/points/here")
    def api_point_here(payload: dict = Body(default={})):
        """Nút 1 chạm: lưu điểm (mặc định camera phạt nguội) tại vị trí + hướng hiện tại."""
        try:
            value = payload.get("value")
            p = ctx.road.add_here(payload.get("type") or "speed_camera", int(value) if value else None,
                                  payload.get("name"))
        except (RuntimeError, ValueError, AttributeError) as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=422)
        return {"ok": True, "point": p.to_dict()}

    @app.delete("/api/points/{pid}")
    def api_point_delete(pid: int):
        ok = ctx.road.delete_point(pid) if ctx.road else False
        return JSONResponse({"ok": ok}, status_code=200 if ok else 404)

    @app.get("/api/points/stats")
    def api_point_stats():
        return _db().stats()

    @app.get("/api/points/export.geojson")
    def api_export_geojson():
        return JSONResponse(PointDB.to_geojson(_db().all()),
                            headers={"Content-Disposition": 'attachment; filename="diem_canh_bao.geojson"'})

    @app.get("/api/points/export.csv")
    def api_export_csv():
        return Response(("﻿" + PointDB.to_csv(_db().all())).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="diem_canh_bao.csv"'})

    @app.post("/api/points/import")
    def api_import(payload: dict = Body(...)):
        """Nhận GeoJSON FeatureCollection (JSON). File CSV: dùng tools/points.py import."""
        if payload.get("type") != "FeatureCollection":
            return JSONResponse({"ok": False, "error": "Cần GeoJSON FeatureCollection"}, status_code=400)
        return {"ok": True, **_db().import_geojson(payload)}

    @app.post("/api/road/options")
    def api_road_options(payload: dict = Body(default={})):
        """Đổi nhanh loại xe / loại đường / khu đông dân cư khi đang chạy."""
        if ctx.road is None:
            return JSONResponse({"ok": False, "error": "Chưa bật cảnh báo giao thông"}, status_code=400)
        v, rt = payload.get("vehicle"), payload.get("road_type")
        if v is not None and v not in VEHICLE_LABEL or rt is not None and rt not in ROAD_LABEL:
            return JSONResponse({"ok": False, "error": "Giá trị không hợp lệ"}, status_code=400)
        res = payload.get("residential")
        ctx.road.resolver.set_options(v, rt, None if res is None else bool(res))
        return {"ok": True, "options": ctx.road.resolver.options(), "limit": ctx.road.resolver.current().to_dict()}

    @app.get("/api/route")
    def api_route():
        return ctx.nav.route_dict() or {}

    @app.post("/api/route")
    def api_set_route(payload: dict = Body(...)):
        dest = payload.get("destination")
        if isinstance(dest, dict) and "lat" in dest and "lng" in dest:
            dest = (float(dest["lat"]), float(dest["lng"]))
        if not dest:
            return JSONResponse({"ok": False, "error": "Thiếu điểm đến"}, status_code=400)
        res = ctx.nav.set_destination(dest, payload.get("label"))
        return JSONResponse(res, status_code=200 if res.get("ok") else 422)

    @app.delete("/api/route")
    def api_cancel_route():
        ctx.nav.cancel()
        return {"ok": True}

    @app.post("/api/view")
    def api_view(payload: dict = Body(default={})):
        """Tab giao diện: "camera" = dừng mô phỏng (tuyến demo + GPS giả lập) để xem camera;
        "sim" = chạy lại mô phỏng (chỉ khi GPS đang ở chế độ giả lập). GPS thật thì không đụng tới."""
        view = payload.get("view")
        if view in ("sim", "camera"):
            ctx.view = view
        g, nav = ctx.gps, ctx.nav
        sim = getattr(g, "source", "") == "sim"
        if view == "camera":
            with nav._lock:
                demo = nav.route is not None and nav.route.is_demo
            if demo:
                nav.cancel()
            if sim:
                g.paused = True          # đứng yên, tốc độ 0 – không báo quá tốc độ giả
        elif view == "sim" and sim:
            g.paused = False
            with nav._lock:
                idle = nav.route is None
            if idle:
                nav.set_destination("demo")
        return {"ok": True, "view": view, "sim_gps": sim, "nav": nav.snapshot()["status"]}

    @app.post("/api/voice/test")
    def api_voice_test(payload: dict = Body(default={})):
        text = payload.get("text") or "Xin chào, đây là thiết bị hỗ trợ lái xe."
        ctx.alerts.notify("voice-test", text, priority=5, cooldown_s=0, ttl_s=10)
        return {"ok": True}

    @app.post("/api/sim")
    def api_sim(payload: dict = Body(default={})):
        g = ctx.gps
        if getattr(g, "source", "") != "sim":
            return JSONResponse({"ok": False, "error": "GPS không ở chế độ mô phỏng"}, status_code=400)
        if "speed_kmh" in payload:
            g.set_speed(float(payload["speed_kmh"]))
        if "paused" in payload:
            g.paused = bool(payload["paused"])
        return {"ok": True, "speed_kmh": g.speed_target, "paused": g.paused}

    @app.get("/tiles/{z}/{x}/{y}.png")
    def tile(z: int, x: int, y: int):
        data = tiles.get(z, x, y) if tiles else None
        if data is None:                  # trình duyệt sẽ tự thử lại ô này
            return Response(status_code=503, headers={"Cache-Control": "no-store"})
        return Response(data, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    if (STATIC / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(STATIC), html=True), name="static")
    else:
        @app.get("/")
        def no_ui():
            return HTMLResponse("<h3>Chưa build giao diện. Chạy: cd web && npm install && npm run build</h3>"
                                "<img src='/stream.mjpg' style='max-width:100%'>")
    return app
