import { useEffect, useMemo, useRef, useState } from "react";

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

function GoogleMap({ apiKey, mapId, route, gps, nav, follow }) {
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
        const center = gps?.valid ? { lat: gps.lat, lng: gps.lon } : { lat: 10.7769, lng: 106.7009 };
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

  // vị trí xe + bám theo
  useEffect(() => {
    const { map, car } = g.current;
    if (!ready || !map || !gps?.valid) return;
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

/** Bản đồ đơn giản (SVG) khi chưa có Google Maps key – vẫn thấy tuyến & vị trí xe. */
function FallbackMap({ route, gps, nav }) {
  const view = useMemo(() => {
    const pts = route?.path || [];
    const all = [...pts];
    if (gps?.valid) all.push([gps.lat, gps.lon]);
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
  }, [route, gps?.valid ? Math.round(gps.lat * 2000) : 0, gps?.valid ? Math.round(gps.lon * 2000) : 0]); // eslint-disable-line

  if (!view) return <div className="map-wrap map-empty">Chưa có tín hiệu GPS / lộ trình</div>;
  const { vb, xy, sw } = view;
  const path = (route?.path || []).map(xy);
  const pos = nav?.snapped && nav.status === "navigating" ? nav.snapped : gps?.valid ? [gps.lat, gps.lon] : null;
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
        {p && (
          <g transform={`translate(${p[0]} ${p[1]}) rotate(${gps?.heading || 0}) scale(${sw / 2.6})`}>
            <circle r="16" fill="rgba(34,211,238,.25)" />
            <path d="M0 -14 11 13 0 7 -11 13z" fill="#fff" stroke="#22d3ee" strokeWidth="2" />
          </g>
        )}
      </svg>
      <div className="map-note">Bản đồ đơn giản – thêm Google Maps key để xem bản đồ thật</div>
    </div>
  );
}

export default function MapView({ config, route, gps, nav }) {
  const [follow, setFollow] = useState(true);
  const key = config?.maps_js_key;
  return (
    <div className="map-panel">
      {key ? (
        <GoogleMap apiKey={key} mapId={config.map_id} route={route} gps={gps} nav={nav} follow={follow} />
      ) : (
        <FallbackMap route={route} gps={gps} nav={nav} />
      )}
      {key && (
        <button className={`chip follow ${follow ? "on" : ""}`} onClick={() => setFollow(!follow)}>
          {follow ? "🧭 Bám xe" : "🗺️ Toàn tuyến"}
        </button>
      )}
    </div>
  );
}
