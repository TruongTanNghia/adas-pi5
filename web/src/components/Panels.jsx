import { useEffect, useState } from "react";
import { fmtDist, fmtEta, postJSON } from "../api.js";
import { ManeuverIcon, SignIcon } from "./Icons.jsx";
import { RoadSettings } from "./Road.jsx";

const LEVEL_CLASS = ["", "caution", "warn", "danger"];

/** Video MJPEG + băng cảnh báo phủ lên trên (va chạm > quá tốc độ > camera/điểm đen trong 200 m). */
export function VideoPanel({ vision, connected, roadBanner }) {
  const [key, setKey] = useState(0);
  useEffect(() => {
    if (connected) setKey((k) => k + 1); // kết nối lại sau khi server khởi động lại
  }, [connected]);
  const level = vision?.level || 0;
  const top = vision?.hazards?.[0];
  let banner = null;
  if (level >= 2 && top) {
    const dist = top.dist != null ? `${Math.round(top.dist)} m` : "";
    const ttc = top.ttc != null && top.ttc < 10 ? ` · ${top.ttc.toFixed(1)} s` : "";
    banner = (
      <div className={`banner ${LEVEL_CLASS[level]}`}>
        <span className="banner-icon">{level >= 3 ? "⛔" : "⚠️"}</span>
        <span>
          {level >= 3 ? "NGUY HIỂM – PHANH!" : "Chú ý phía trước"}
          <small>
            {top.label_vi} {dist}
            {ttc}
          </small>
        </span>
      </div>
    );
  } else if (roadBanner) {
    banner = (
      <div className={`banner ${roadBanner.cls}`}>
        <span className="banner-icon">{roadBanner.icon}</span>
        <span>
          {roadBanner.title}
          <small>{roadBanner.sub}</small>
        </span>
      </div>
    );
  }
  return (
    <div className={`video-panel lvl-${level}`}>
      <img key={key} src={`/stream.mjpg?k=${key}`} alt="camera" onError={() => setTimeout(() => setKey((k) => k + 1), 2000)} />
      {banner}
      {!connected && <div className="offline">Mất kết nối tới thiết bị…</div>}
    </div>
  );
}

export function NavCard({ nav, onOpenSearch }) {
  if (!nav || nav.status === "idle" || nav.status === "error") {
    return (
      <button className="nav-card idle" onClick={onOpenSearch}>
        <span className="nav-idle-icon">🔍</span>
        <span>
          <b>Tìm đường</b>
          <small>{nav?.status === "error" ? nav.message : "Chạm để nhập điểm đến"}</small>
        </span>
      </button>
    );
  }
  if (nav.status === "routing") {
    return <div className="nav-card"><div className="nav-text"><b>Đang tìm đường…</b></div></div>;
  }
  return (
    <div className={`nav-card ${nav.status}`} onClick={onOpenSearch}>
      <div className="nav-arrow"><ManeuverIcon maneuver={nav.maneuver} size={72} /></div>
      <div className="nav-text">
        <div className="nav-dist">{nav.status === "arrived" ? "Đã đến" : fmtDist(nav.dist_to_maneuver)}</div>
        <div className="nav-instr">{nav.instruction || "Đi theo lộ trình"}</div>
        <div className="nav-meta">
          {nav.status === "rerouting" ? "Đang tính lại đường…" : `Còn ${fmtDist(nav.remaining_m)} · ${fmtEta(nav.eta_s)}`}
          {nav.is_demo && <span className="tag">DEMO</span>}
        </div>
      </div>
    </div>
  );
}

export function TrafficLight({ state }) {
  return (
    <div className="tlight" title="Đèn tín hiệu phía trước">
      {["red", "yellow", "green"].map((c) => (
        <i key={c} className={`${c} ${state === c ? "on" : ""}`} />
      ))}
    </div>
  );
}

export function SignStrip({ signs: all, signModel }) {
  // biển tốc độ đã hiện ở vòng tròn giới hạn -> không lặp lại
  const signs = (all || []).filter((s) => !(s.type === "speed_limit" && s.value));
  if (!signs.length) {
    return <div className="sign-strip empty">{signModel ? "Chưa thấy biển báo" : "Chưa có model biển báo VN – đang dùng STOP (COCO)"}</div>;
  }
  return (
    <div className="sign-strip">
      {signs.slice(0, 4).map((s) => (
        <div className="sign" key={s.code + (s.value || "")} title={s.name}>
          <SignIcon sign={s} size={46} />
          <span>{s.name}</span>
        </div>
      ))}
    </div>
  );
}

export function AlertLog({ alerts }) {
  return (
    <ul className="alert-log">
      {(alerts || []).slice(0, 4).map((a, i) => (
        <li key={a.ts + i} className={a.level}>
          <time>{new Date(a.ts * 1000).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</time>
          {a.text}
        </li>
      ))}
    </ul>
  );
}

export function StatusBar({ state, connected }) {
  const v = state?.vision || {};
  const s = state?.system || {};
  const g = state?.gps || {};
  const r = state?.road || {};
  const hot = s.cpu_temp && s.cpu_temp >= 75;
  return (
    <div className="status-bar">
      <span className={connected ? "ok" : "bad"}>● {connected ? "Online" : "Offline"}</span>
      {s.camera_on !== false && <span>{v.fps ?? 0} FPS</span>}
      {v.infer_ms && Object.entries(v.infer_ms).map(([k, ms]) => <span key={k}>{k} {Math.round(ms)}ms</span>)}
      <span className={hot ? "bad" : ""}>CPU {s.cpu_temp ?? "–"}°C</span>
      <span className={g.valid ? "ok" : "bad"}>
        {g.source === "sim" ? "GPS giả lập" : "GPS"}{" "}
        {g.source === "none" ? "không dùng"
          : g.valid ? `${g.sats || 0} vệ tinh`
          : `chưa fix${g.sats_view ? ` · thấy ${g.sats_view} vệ tinh` : ""}`}
        {g.rate_hz ? ` · ${g.rate_hz} Hz` : ""}
      </span>
      <span>🎥 {s.camera}</span>
      <span>🔊 {s.voice}</span>
      <span>🗂 CSDL {r.db_total ?? 0} điểm</span>
      {r.odo_m != null && <span>🛣 {fmtDist(r.odo_m)}</span>}
      {v.collision && <span>🚗 va chạm: bật</span>}
    </div>
  );
}

/** Ngăn kéo tìm đường: nhập địa chỉ, điểm yêu thích, tuyến demo, giả lập tốc độ. */
export function SearchDrawer({ open, onClose, config, nav, gps, road }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [simSpeed, setSimSpeed] = useState(35);
  useEffect(() => {
    if (open && gps?.valid) setSimSpeed(Math.round(gps.speed_kmh));
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = async (destination, label) => {
    if (!destination) return;
    setBusy(true);
    setErr("");
    try {
      await postJSON("/api/route", { destination, label });
      onClose();
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  const cancel = async () => {
    await postJSON("/api/route", undefined, "DELETE").catch(() => {});
    onClose();
  };
  const setSim = (v) => {
    setSimSpeed(v);
    postJSON("/api/sim", { speed_kmh: v }).catch(() => {});
  };
  if (!open) return null;
  const navigating = nav && ["navigating", "rerouting", "arrived"].includes(nav.status);
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <b>Chỉ đường</b>
          <button className="icon-btn" onClick={onClose}>✕</button>
        </div>
        <form className="search-row" onSubmit={(e) => { e.preventDefault(); go(text.trim()); }}>
          <input autoFocus value={text} onChange={(e) => setText(e.target.value)}
            placeholder={config?.route_provider === "google" ? "Nhập địa chỉ, ví dụ: 12 Lê Lợi, Quận 1"
              : config?.route_provider === "osm" ? "Nhập tên địa điểm, ví dụ: Chợ Bến Thành"
              : "Chưa có dịch vụ chỉ đường – chỉ chạy được tuyến demo"}
            disabled={busy} />
          <button className="btn primary" disabled={busy || !text.trim()}>{busy ? "…" : "Đi"}</button>
        </form>
        {err && <div className="err">{err}</div>}
        <div className="chips">
          {(config?.favorites || []).map((f) => (
            <button key={f.label} className="chip" disabled={busy} onClick={() => go(f.destination, f.label)}>⭐ {f.label}</button>
          ))}
          <button className="chip" disabled={busy} onClick={() => go("demo")}>🧪 Tuyến demo</button>
          {navigating && <button className="chip danger" onClick={cancel}>✖ Huỷ dẫn đường</button>}
        </div>
        {config?.gps_source === "sim" && (
          <div className="sim">
            <label>GPS giả lập – tốc độ: <b>{simSpeed} km/h</b></label>
            <input type="range" min="0" max="100" step="1" value={simSpeed} onChange={(e) => setSim(Number(e.target.value))} />
          </div>
        )}
        <div className="drawer-head"><b>Cảnh báo tốc độ</b></div>
        <RoadSettings road={road} config={config} />
        <div className="drawer-foot">
          <button className="chip" onClick={() => postJSON("/api/voice/test", {})}>🔊 Thử loa</button>
          <span className="muted">{gps?.valid ? `Vị trí: ${gps.lat.toFixed(5)}, ${gps.lon.toFixed(5)}` : "Chưa có vị trí GPS"}</span>
        </div>
      </div>
    </div>
  );
}
