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

export function useConfig() {
  const [cfg, setCfg] = useState(null);
  useEffect(() => {
    fetch("/api/config")
      .then((r) => r.json())
      .then(setCfg)
      .catch(() => setCfg({}));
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
    fetch("/api/route")
      .then((r) => r.json())
      .then((d) => setRoute(d && d.path ? d : null))
      .catch(() => setRoute(null));
  }, [version]);
  return route;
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
