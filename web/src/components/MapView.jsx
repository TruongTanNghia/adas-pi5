import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { AddCameraButton, PointIcon } from "./Road.jsx";

const HCM = [10.7769, 106.7009];   // tâm bản đồ khi chưa từng có vị trí GPS nào
const okPos = (p) => Array.isArray(p) && p.length >= 2 && Number.isFinite(p[0]) && Number.isFinite(p[1]) &&
  Math.abs(p[0]) <= 90 && Math.abs(p[1]) <= 180 && !(Math.abs(p[0]) < 1e-6 && Math.abs(p[1]) < 1e-6);
/** Vị trí GPS đang bắt được; null khi chưa fix hoặc tọa độ vô lý (không vẽ xe ở chỗ sai). */
const livePos = (gps) => (gps?.valid && okPos([gps.lat, gps.lon]) ? [gps.lat, gps.lon] : null);
/** Vị trí GPS thật cuối cùng đã biết (máy chủ gửi kèm khi chưa fix). */
const lastPos = (gps) => (okPos(gps?.last) ? gps.last : null);

/** Ghi chú trên bản đồ khi vị trí đang thấy KHÔNG phải vị trí GPS thật hiện tại. */
function GpsNote({ gps }) {
  if (!gps || gps.source === "none") return null;
  if (gps.source === "sim") return <div className="map-gps-note sim">GPS giả lập – không phải vị trí thật của xe</div>;
  if (livePos(gps)) return null;
  const seen = gps.sats_view ? `Module đang thấy ${gps.sats_view} vệ tinh, ` : "Chưa thấy vệ tinh nào, ";
  return (
    <div className="map-gps-note">
      <b>Chưa bắt được vị trí GPS</b>
      <span>{seen}cần tối thiểu 4 vệ tinh. Đưa anten GPS ra ngoài trời hoặc sát kính xe; lần đầu có thể mất 1–5 phút.</span>
      {lastPos(gps) && <span>Mũi tên xám: vị trí GPS cuối cùng đã biết.</span>}
    </div>
  );
}

// biểu tượng điểm cảnh báo trên Google Maps (HTML thuần cho AdvancedMarkerElement)
const MARK = {
  speed_camera: ["📷", "#e11d48"], traffic_camera: ["🎥", "#2563eb"], school: ["🏫", "#f59e0b"],
  black_spot: ["⚠", "#111"], residential_start: ["🏘", "#1565c0"], residential_end: ["🏘", "#475569"],
  railway: ["🚆", "#b91c1c"], toll: ["₫", "#15803d"], prohibitory: ["⛔", "#fff"], warning: ["⚠", "#fbc02d"],
  mandatory: ["➜", "#1565c0"], speed_end: ["⊘", "#fff"],
};
function markerEl(p) {
  const el = document.createElement("div");
  if (p.type === "speed_limit") {
    el.className = "pm limit";
    el.textContent = p.value ?? "";
  } else {
    const [ic, bg] = MARK[p.type] || ["?", "#334155"];
    el.className = "pm";
    el.style.background = bg;
    el.textContent = ic;
  }
  if (p.source === "camera") el.classList.add("learned");
  return el;
}

let gmapsPromise = null;
/** Nạp Maps JavaScript API một lần (loading=async + importLibrary). */
function loadGoogleMaps(key) {
  if (gmapsPromise) return gmapsPromise;
  gmapsPromise = new Promise((resolve, reject) => {
    window.__adasMapsReady = () => resolve(window.google);
    const s = document.createElement("script");
    s.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(key)}&v=weekly&language=vi&region=VN&loading=async&callback=__adasMapsReady`;
    s.async = true;
    s.onerror = () => reject(new Error("Không tải được Google Maps (kiểm tra mạng / API key)"));
    document.head.appendChild(s);
  });
  return gmapsPromise;
}

function arrowEl() {
  const el = document.createElement("div");
  el.className = "car-arrow";
  el.innerHTML =
    '<svg viewBox="0 0 40 40" width="40" height="40"><circle cx="20" cy="20" r="17" fill="rgba(34,211,238,.25)"/>' +
    '<path d="M20 5 31 32 20 26 9 32z" fill="#22d3ee" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>';
  return el;
}

function GoogleMap({ apiKey, mapId, route, gps, nav, follow, points }) {
  const box = useRef(null);
  const g = useRef({});
  const [err, setErr] = useState(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadGoogleMaps(apiKey)
      .then(async (google) => {
        if (cancelled) return;
        const { Map } = await google.maps.importLibrary("maps");
        const { AdvancedMarkerElement } = await google.maps.importLibrary("marker");
        const c0 = livePos(gps) || lastPos(gps) || HCM;
        const center = { lat: c0[0], lng: c0[1] };
        const map = new Map(box.current, {
          center, zoom: 16, mapId: mapId || "DEMO_MAP_ID", disableDefaultUI: true,
          gestureHandling: "greedy", clickableIcons: false, tilt: 45,
        });
        g.current = {
          google, map,
          line: new google.maps.Polyline({ map, strokeColor: "#22d3ee", strokeOpacity: 0.95, strokeWeight: 7 }),
          car: new AdvancedMarkerElement({ map, position: center, content: arrowEl(), zIndex: 10 }),
          dest: null, AdvancedMarkerElement,
        };
        setReady(true);
      })
      .catch((e) => setErr(e.message));
    return () => {
      cancelled = true;
    };
  }, [apiKey, mapId]);

  // vẽ tuyến
  useEffect(() => {
    const { google, map, line, AdvancedMarkerElement } = g.current;
    if (!ready || !google) return;
    const path = (route?.path || []).map(([lat, lng]) => ({ lat, lng }));
    line.setPath(path);
    if (g.current.dest) g.current.dest.map = null;
    if (path.length) {
      const pin = document.createElement("div");
      pin.className = "dest-pin";
      pin.textContent = "🏁";
      g.current.dest = new AdvancedMarkerElement({ map, position: path[path.length - 1], content: pin });
      if (!follow) {
        const b = new google.maps.LatLngBounds();
        path.forEach((p) => b.extend(p));
        map.fitBounds(b, 40);
      }
    }
  }, [ready, route]); // eslint-disable-line react-hooks/exhaustive-deps

  // điểm cảnh báo: chỉ thêm/bớt marker thay đổi
  useEffect(() => {
    const { map, AdvancedMarkerElement } = g.current;
    if (!ready || !map) return;
    const markers = g.current.markers || (g.current.markers = new Map());
    const seen = new Set();
    for (const p of points || []) {
      const key = `${p.id}:${p.value}:${p.type}`;
      seen.add(key);
      if (!markers.has(key)) {
        markers.set(key, new AdvancedMarkerElement({
          map, position: { lat: p.lat, lng: p.lon }, content: markerEl(p), title: `${p.label} (#${p.id})`, zIndex: 5,
        }));
      }
    }
    for (const [key, m] of markers) {
      if (!seen.has(key)) {
        m.map = null;
        markers.delete(key);
      }
    }
  }, [ready, points]);

  // vị trí xe + bám theo
  useEffect(() => {
    const { map, car } = g.current;
    if (!ready || !map || !livePos(gps)) return;
    const pos = nav?.snapped && nav.status === "navigating"
      ? { lat: nav.snapped[0], lng: nav.snapped[1] }
      : { lat: gps.lat, lng: gps.lon };
    car.position = pos;
    const heading = gps.heading ?? 0;
    const { google } = g.current;
    const vector = map.getRenderingType?.() === google.maps.RenderingType?.VECTOR;
    if (follow) {
      // bản đồ vector: xoay bản đồ theo hướng xe (heading-up); raster: xoay mũi tên
      map.moveCamera({ center: pos, heading: vector ? heading : 0, tilt: vector ? 45 : 0, zoom: gps.speed_kmh > 50 ? 16 : 17 });
      car.content.style.transform = vector ? "rotate(0deg)" : `rotate(${heading}deg)`;
    } else {
      car.content.style.transform = `rotate(${heading}deg)`;
    }
  }, [ready, gps?.lat, gps?.lon, gps?.heading, follow, nav?.snapped]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="map-wrap">
      <div ref={box} className="map" />
      {err && <div className="map-error">{err}</div>}
    </div>
  );
}

const CAR_HTML =
  '<div class="car-arrow"><svg viewBox="0 0 40 40" width="40" height="40"><circle cx="20" cy="20" r="17" fill="rgba(34,211,238,.25)"/>' +
  '<path d="M20 5 31 32 20 26 9 32z" fill="#22d3ee" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg></div>';

/** Bản đồ OpenStreetMap (Leaflet) – miễn phí, không cần key. Cần mạng để tải ảnh nền. */
function OsmMap({ tilesUrl, route, gps, nav, follow, points, onUserMove }) {
  const box = useRef(null);
  const g = useRef({});
  const [ready, setReady] = useState(false);
  const [tileErr, setTileErr] = useState(false);

  useEffect(() => {
    const center = livePos(gps) || lastPos(gps) || HCM;
    const map = L.map(box.current, { zoomControl: false }).setView(center, 16);
    map.attributionControl.setPrefix(false);
    // Mạng chập chờn: ô lỗi được tải lại sau 2, 4, 8… giây (tối đa 30 s) thay vì xám mãi
    let streak = 0;
    const timers = new Set();
    const layer = L.tileLayer(tilesUrl, {
      maxZoom: 19,
      keepBuffer: 4,
      attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>',
    })
      .on("tileload", () => { streak = 0; setTileErr(false); })
      .on("tileerror", (e) => {
        streak += 1;
        if (streak >= 6) setTileErr(true);
        const tile = e.tile;
        const n = (tile._retry || 0) + 1;
        tile._retry = n;
        const t = setTimeout(() => {
          timers.delete(t);
          if (!tile.isConnected) return;            // ô đã ra khỏi màn hình
          tile.src = `${layer.getTileUrl(e.coords)}${tilesUrl.includes("?") ? "&" : "?"}r=${n}`;
        }, Math.min(2000 * 2 ** (n - 1), 30000));
        timers.add(t);
      })
      .addTo(map);
    const online = () => { streak = 0; layer.redraw(); };   // có mạng lại: vẽ lại cho đủ ô
    window.addEventListener("online", online);
    // ô vùng bản đồ bị đổi kích thước (bàn phím, xoay màn hình) thì Leaflet cần đo lại
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => map.invalidateSize()) : null;
    ro?.observe(box.current);
    map.on("dragstart", () => onUserMove?.());
    g.current = {
      map,
      line: L.polyline([], { color: "#22d3ee", weight: 7, opacity: 0.95 }).addTo(map),
      car: L.marker(center, {
        icon: L.divIcon({ className: "osm-icon", html: CAR_HTML, iconSize: [40, 40], iconAnchor: [20, 20] }),
        zIndexOffset: 1000, interactive: false,
      }).addTo(map),
      dest: null,
      markers: new Map(),
    };
    setReady(true);
    return () => {
      window.removeEventListener("online", online);
      ro?.disconnect();
      timers.forEach(clearTimeout);
      map.remove();
      g.current = {};
      setReady(false);
    };
  }, [tilesUrl]); // eslint-disable-line react-hooks/exhaustive-deps

  const fitRoute = () => {
    const { map, line } = g.current;
    if (map && line && line.getLatLngs().length) map.fitBounds(line.getBounds(), { padding: [40, 40] });
  };

  // vẽ tuyến + cờ đích
  useEffect(() => {
    const { map, line } = g.current;
    if (!ready || !map) return;
    const path = route?.path || [];
    line.setLatLngs(path);
    if (g.current.dest) {
      g.current.dest.remove();
      g.current.dest = null;
    }
    if (path.length) {
      g.current.dest = L.marker(path[path.length - 1], {
        icon: L.divIcon({ className: "osm-icon dest-pin", html: "🏁", iconSize: [28, 28], iconAnchor: [6, 26] }),
        interactive: false,
      }).addTo(map);
      if (!follow) fitRoute();
    }
  }, [ready, route]); // eslint-disable-line react-hooks/exhaustive-deps

  // điểm cảnh báo: chỉ thêm/bớt marker thay đổi
  useEffect(() => {
    const { map, markers } = g.current;
    if (!ready || !map) return;
    const seen = new Set();
    for (const p of points || []) {
      const key = `${p.id}:${p.value}:${p.type}`;
      seen.add(key);
      if (!markers.has(key)) {
        markers.set(key, L.marker([p.lat, p.lon], {
          icon: L.divIcon({ className: "osm-icon", html: markerEl(p).outerHTML, iconSize: [26, 26], iconAnchor: [13, 13] }),
          title: `${p.label} (#${p.id})`, zIndexOffset: 500,
        }).addTo(map));
      }
    }
    for (const [key, m] of markers) {
      if (!seen.has(key)) {
        m.remove();
        markers.delete(key);
      }
    }
  }, [ready, points]);

  // vị trí xe + bám theo (Leaflet không xoay bản đồ -> xoay mũi tên theo hướng xe).
  // Chưa fix: mũi tên xám ở vị trí GPS thật cuối cùng; chưa từng có vị trí: ẩn mũi tên (không vẽ xe ở chỗ sai)
  const live = livePos(gps);
  const last = live ? null : lastPos(gps);
  useEffect(() => {
    const { map, car } = g.current;
    if (!ready || !map) return;
    const snapped = live && nav?.status === "navigating" && okPos(nav?.snapped) ? nav.snapped : null;
    const pos = snapped || live || last;
    car.setOpacity(pos ? 1 : 0);
    if (!pos) return;
    car.setLatLng(pos);
    const el = car.getElement()?.querySelector(".car-arrow");
    if (el) {
      el.style.transform = `rotate(${live ? gps.heading ?? 0 : 0}deg)`;
      el.classList.toggle("stale", !live);
    }
    if (follow) map.setView(pos, live && gps.speed_kmh > 50 ? 16 : 17, { animate: true });
  }, [ready, live?.[0], live?.[1], last?.[0], last?.[1], gps?.heading, follow, nav?.snapped]); // eslint-disable-line react-hooks/exhaustive-deps

  // tắt "bám xe" -> xem toàn tuyến
  useEffect(() => {
    if (ready && !follow) fitRoute();
  }, [ready, follow]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="map-wrap">
      <div ref={box} className="map osm" />
      {tileErr && <div className="map-error">Không tải được bản đồ OpenStreetMap – kiểm tra mạng (Wi-Fi / 4G)</div>}
    </div>
  );
}

/** Bản đồ đơn giản (SVG) khi không có dịch vụ bản đồ – vẫn thấy tuyến & vị trí xe. */
function FallbackMap({ route, gps, nav, points, loading }) {
  const view = useMemo(() => {
    const pts = route?.path || [];
    const all = [...pts];
    if (livePos(gps)) all.push(livePos(gps));
    if (!all.length) return null;
    const lat0 = all.reduce((s, p) => s + p[0], 0) / all.length;
    const kx = Math.cos((lat0 * Math.PI) / 180);
    const xy = ([la, lo]) => [lo * kx, -la];
    const XY = all.map(xy);
    let [minx, miny, maxx, maxy] = [Infinity, Infinity, -Infinity, -Infinity];
    XY.forEach(([x, y]) => {
      minx = Math.min(minx, x); maxx = Math.max(maxx, x); miny = Math.min(miny, y); maxy = Math.max(maxy, y);
    });
    const span = Math.max(maxx - minx, maxy - miny, 0.002);
    const pad = span * 0.12;
    const vb = [minx - pad, miny - pad, span + 2 * pad, span + 2 * pad];
    return { vb, xy, sw: span / 90 };
  }, [route, livePos(gps) ? Math.round(gps.lat * 2000) : 0, livePos(gps) ? Math.round(gps.lon * 2000) : 0]); // eslint-disable-line

  if (!view) return <div className="map-wrap map-empty">Chưa có tín hiệu GPS / lộ trình</div>;
  const { vb, xy, sw } = view;
  const path = (route?.path || []).map(xy);
  const pos = nav?.snapped && nav.status === "navigating" ? nav.snapped : livePos(gps);
  const p = pos ? xy(pos) : null;
  return (
    <div className="map-wrap">
      <svg className="map fallback" viewBox={vb.join(" ")} preserveAspectRatio="xMidYMid meet">
        <rect x={vb[0]} y={vb[1]} width={vb[2]} height={vb[3]} fill="#111820" />
        {path.length > 1 && (
          <polyline points={path.map((q) => q.join(",")).join(" ")} fill="none" stroke="#22d3ee"
            strokeWidth={sw * 2.2} strokeLinecap="round" strokeLinejoin="round" />
        )}
        {route?.steps?.slice(1).map((s) => {
          const [x, y] = xy(s.end);
          return <circle key={s.i} cx={x} cy={y} r={sw * 1.4} fill="#0b0f14" stroke="#22d3ee" strokeWidth={sw * 0.6} />;
        })}
        {(points || []).map((pt) => {
          const [x, y] = xy([pt.lat, pt.lon]);
          const r = sw * 3.2;
          return (
            <g key={pt.id} transform={`translate(${x - r} ${y - r})`} opacity={pt.source === "camera" && pt.confirmations < 2 ? 0.7 : 1}>
              <title>{`${pt.label} (#${pt.id})`}</title>
              <PointIcon p={pt} size={2 * r} />
            </g>
          );
        })}
        {p && (
          <g transform={`translate(${p[0]} ${p[1]}) rotate(${gps?.heading || 0}) scale(${sw / 2.6})`}>
            <circle r="16" fill="rgba(34,211,238,.25)" />
            <path d="M0 -14 11 13 0 7 -11 13z" fill="#fff" stroke="#22d3ee" strokeWidth="2" />
          </g>
        )}
      </svg>
      <div className="map-note">{loading ? "Đang tải bản đồ…" : "Bản đồ đơn giản"}</div>
    </div>
  );
}

export default function MapView({ config, route, gps, nav, points, onPointsChanged }) {
  const [follow, setFollow] = useState(true);
  const key = config?.maps_js_key;
  const tiles = !key && config?.tiles_url;
  return (
    <div className="map-panel">
      {key ? (
        <GoogleMap apiKey={key} mapId={config.map_id} route={route} gps={gps} nav={nav} follow={follow} points={points} />
      ) : tiles ? (
        <OsmMap tilesUrl={tiles} route={route} gps={gps} nav={nav} follow={follow} points={points}
          onUserMove={() => setFollow(false)} />
      ) : (
        <FallbackMap route={route} gps={gps} nav={nav} points={points} loading={!config} />
      )}
      {(key || tiles) && (
        <button className={`chip follow ${follow ? "on" : ""}`} onClick={() => setFollow(!follow)}>
          {follow ? "🧭 Bám xe" : "🗺️ Toàn tuyến"}
        </button>
      )}
      <GpsNote gps={gps} />
      <AddCameraButton onAdded={onPointsChanged} />
    </div>
  );
}
