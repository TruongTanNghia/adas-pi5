"""Máy chủ web (FastAPI): video MJPEG, trạng thái realtime qua WebSocket, API dẫn đường.

Giao diện React đã build sẵn nằm ở adas/static (mã nguồn ở web/).
Mở trên màn hình xe: http://localhost:8000 – hoặc từ điện thoại cùng Wi-Fi: http://<ip-pi>:8000
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent / "static"


class AppContext:
    def __init__(self, cfg, state, gps, navigator, alerts, speaker=None):
        self.cfg, self.state, self.gps, self.nav, self.alerts, self.speaker = cfg, state, gps, navigator, alerts, speaker

    def snapshot(self) -> dict:
        vision, limit = self.state.get_vision()
        fix = self.gps.latest()
        speed = fix.speed_kmh if fix.valid else None
        sys = self.state.system_stats()
        if self.speaker is not None:
            sys["voice"] = self.speaker.engine_name
        return {
            "ts": time.time(),
            "vision": vision,
            "speed_limit": limit,
            "overspeed": bool(limit and speed is not None and speed > limit + self.cfg["alerts"]["overspeed_tolerance_kmh"]),
            "gps": fix.to_dict(),
            "nav": self.nav.snapshot(),
            "alerts": self.alerts.recent(6),
            "system": sys,
        }


def create_app(ctx: AppContext) -> FastAPI:
    app = FastAPI(title="ADAS Pi5", docs_url="/api/docs")
    wcfg = ctx.cfg["web"]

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
        from fastapi.responses import Response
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
            "ego_zone": ctx.cfg["risk"]["ego_zone"],
        }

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

    if (STATIC / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(STATIC), html=True), name="static")
    else:
        @app.get("/")
        def no_ui():
            return HTMLResponse("<h3>Chưa build giao diện. Chạy: cd web && npm install && npm run build</h3>"
                                "<img src='/stream.mjpg' style='max-width:100%'>")
    return app
