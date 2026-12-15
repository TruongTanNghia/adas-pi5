import { useEffect, useRef, useState } from "react";

/** Kết nối WebSocket /ws, tự kết nối lại. Trả về [state, connected]. */
export function useAdasState() {
  const [state, setState] = useState(null);
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    let ws;
    let timer;
    let alive = true;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => setConnected(true);
      ws.onmessage = (e) => {
        try {
          setState(JSON.parse(e.data));
        } catch {
          /* bỏ qua gói lỗi */
        }
      };
      ws.onclose = () => {
        setConnected(false);
        if (alive) timer = setTimeout(connect, 1500);
      };
      ws.onerror = () => ws.close();
    };
    connect();
    return () => {
      alive = false;
      clearTimeout(timer);
      ws && ws.close();
    };
  }, []);
  return [state, connected];
}

/** Cấu hình giao diện. Mở trang lúc máy chủ chưa chạy xong (Pi 4 khởi động chậm) thì thử lại,
 *  không bỏ cuộc: lỗi một lần mà bỏ thì bản đồ OSM mất hẳn, chỉ còn "Bản đồ đơn giản". */
export function useConfig() {
  const [cfg, setCfg] = useState(null);
  useEffect(() => {
    let alive = true;
    let timer;
    const load = (wait) => {
      fetch("/api/config", { cache: "no-store" })
        .then((r) => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.json();
        })
        .then((c) => alive && setCfg(c))
        .catch(() => {
          if (alive) timer = setTimeout(() => load(Math.min(wait * 2, 8000)), wait);
        });
    };
    load(1000);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, []);
  return cfg;
}

/** Tải polyline tuyến mỗi khi route_version đổi. */
export function useRoute(version) {
  const [route, setRoute] = useState(null);
  const last = useRef(null);
  useEffect(() => {
    if (version === undefined || version === last.current) return;
    last.current = version;
    let alive = true;
    let timer;
    const load = (wait) => {       // lỗi mạng thì thử lại, không để mất tuyến trên bản đồ
      fetch("/api/route", { cache: "no-store" })
        .then((r) => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.json();
        })
        .then((d) => alive && setRoute(d && d.path ? d : null))
        .catch(() => {
          if (alive) timer = setTimeout(() => load(Math.min(wait * 2, 8000)), wait);
        });
    };
    load(1000);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [version]);
  return route;
}

function distM(a, b, c, d) {
  const k = Math.PI / 180;
  const x = (d - b) * k * Math.cos(((a + c) / 2) * k);
  return Math.hypot(x, (c - a) * k) * 6371000;
}

/** Điểm cảnh báo để vẽ lên bản đồ: theo khung tuyến đang dẫn đường, hoặc bán kính 3 km quanh xe.
 *  Tải lại khi đổi tuyến, đi xa > 1 km, CSDL thay đổi (refreshKey) hoặc mỗi 60 giây. */
export function usePoints(gps, route, refreshKey) {
  const [points, setPoints] = useState([]);
  const [tick, setTick] = useState(0);
  const last = useRef({});
  useEffect(() => {
    const t = setInterval(() => setTick((x) => x + 1), 60000);
    return () => clearInterval(t);
  }, []);
  const lat = gps?.valid ? gps.lat : null;
  const lon = gps?.valid ? gps.lon : null;
  useEffect(() => {
    const L = last.current;
    let url;
    if (route?.path?.length) {
      if (L.rv === route.version && L.rk === refreshKey && L.tick === tick) return;
      const lats = route.path.map((p) => p[0]);
      const lons = route.path.map((p) => p[1]);
      const pad = 0.006;
      url = `/api/points?bbox=${Math.min(...lats) - pad},${Math.min(...lons) - pad},${Math.max(...lats) + pad},${Math.max(...lons) + pad}`;
      Object.assign(L, { rv: route.version, lat: null });
    } else if (lat !== null) {
      const moved = L.lat == null ? Infinity : distM(L.lat, L.lon, lat, lon);
      if (moved < 1000 && L.rk === refreshKey && L.tick === tick && L.rv == null) return;
      url = `/api/points?lat=${lat}&lon=${lon}&radius=3000`;
      Object.assign(L, { rv: null, lat, lon });
    } else {
      return;
    }
    L.rk = refreshKey;
    L.tick = tick;
    fetch(url)
      .then((r) => r.json())
      .then((d) => setPoints(d.points || []))
      .catch(() => {});
  }, [route?.version, lat === null ? null : Math.round(lat * 200), lon === null ? null : Math.round(lon * 200), refreshKey, tick]); // eslint-disable-line
  return points;
}

export async function postJSON(url, body, method = "POST") {
  const r = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try {
    data = await r.json();
  } catch {
    /* rỗng */
  }
  if (!r.ok) throw new Error(data.error || `Lỗi ${r.status}`);
  return data;
}

export function fmtDist(m) {
  if (m === null || m === undefined) return "–";
  if (m < 1000) return `${Math.round(m / 10) * 10} m`;
  return `${(m / 1000).toFixed(1).replace(".", ",")} km`;
}

export function fmtEta(s) {
  if (!s && s !== 0) return "–";
  const min = Math.max(1, Math.round(s / 60));
  if (min < 60) return `${min} phút`;
  return `${Math.floor(min / 60)} giờ ${min % 60} phút`;
}
