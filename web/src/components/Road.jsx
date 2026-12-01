import { useEffect, useState } from "react";
import { fmtDist, postJSON } from "../api.js";
import { SignIcon } from "./Icons.jsx";

const SOURCE_CLASS = { camera: "src-camera", db: "src-db", default: "src-default" };
const OVER_TEXT = ["", "Vượt nhẹ", "Quá tốc độ", "Quá tốc độ nhiều!"];
const ORIGIN = { camera: "Camera tự học", manual: "Nhập tay", osm: "OpenStreetMap", import: "Nhập file", demo: "Dữ liệu mẫu" };

/** Biểu tượng camera phạt nguội / camera giám sát. */
function CameraGlyph({ size, color }) {
  return (
    <svg viewBox="0 0 60 60" width={size} height={size}>
      <rect x="3" y="3" width="54" height="54" rx="12" fill={color} />
      <rect x="11" y="20" width="30" height="20" rx="4" fill="#fff" />
      <path d="M41 26 50 21v18l-9-5z" fill="#fff" />
      <circle cx="26" cy="30" r="6" fill={color} />
      <circle cx="26" cy="30" r="2.6" fill="#fff" />
    </svg>
  );
}

function Badge({ size, bg, children, fg = "#fff" }) {
  return (
    <svg viewBox="0 0 60 60" width={size} height={size}>
      <rect x="3" y="3" width="54" height="54" rx="12" fill={bg} />
      <text x="30" y="32" textAnchor="middle" dominantBaseline="central" fontSize="30" fill={fg}>{children}</text>
    </svg>
  );
}

/** Biểu tượng một điểm cảnh báo theo loại (dùng cho danh sách và bản đồ). */
export function PointIcon({ p, size = 40 }) {
  switch (p.type) {
    case "speed_limit":
      return <SignIcon sign={{ type: "speed_limit", value: p.value }} size={size} />;
    case "speed_end":
      return <SignIcon sign={{ type: "end_limit", code: p.code }} size={size} />;
    case "prohibitory":
    case "warning":
    case "mandatory":
      return <SignIcon sign={{ type: p.type, code: p.code }} size={size} />;
    case "speed_camera":
      return <CameraGlyph size={size} color="#e11d48" />;
    case "traffic_camera":
      return <CameraGlyph size={size} color="#2563eb" />;
    case "school":
      return <Badge size={size} bg="#f59e0b">🏫</Badge>;
    case "black_spot":
      return <Badge size={size} bg="#111" fg="#ef4444">⚠</Badge>;
    case "residential_start":
      return <Badge size={size} bg="#1565c0">🏘</Badge>;
    case "residential_end":
      return <Badge size={size} bg="#475569">🏘</Badge>;
    case "railway":
      return <Badge size={size} bg="#b91c1c">🚆</Badge>;
    case "toll":
      return <Badge size={size} bg="#15803d">₫</Badge>;
    default:
      return <Badge size={size} bg="#334155">?</Badge>;
  }
}

/** Vòng giới hạn tốc độ lớn + tốc độ hiện tại + nguồn dữ liệu. */
export function LimitCluster({ road, gps }) {
  const lim = road?.limit;
  const over = road?.overspeed || {};
  const lvl = over.level || 0;
  const v = gps?.valid ? Math.round(gps.speed_kmh) : null;
  return (
    <div className={`limit-cluster os-${lvl}`}>
      <div className="limit-ring" title="Tốc độ tối đa hiện hành">
        <span>{lim?.value ?? "–"}</span>
      </div>
      <div className="limit-info">
        <div className="speed-now">
          <b>{v ?? "–"}</b>
          <small>km/h</small>
        </div>
        {lvl > 0 && <div className={`over-tag os-${lvl}`}>{OVER_TEXT[lvl]} +{Math.round(over.over_kmh)} km/h</div>}
        {lim && (
          <div className={`limit-src ${SOURCE_CLASS[lim.source] || ""}`}>
            <i />
            <span>
              {lim.label}
              <small>{lim.detail}</small>
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

/** Danh sách cảnh báo phía trước, gần nhất trước. */
export function AheadList({ road, max = 4 }) {
  const items = (road?.ahead || []).slice(0, max);
  const top = Math.max(...(road?.ahead || []).map((a) => a.dist_m), 500);
  if (!items.length) {
    const learned = road?.learned?.[0];
    return (
      <div className="ahead empty">
        <b>Phía trước</b>
        <span>Không có điểm cảnh báo trong {500} m</span>
        {learned && <span className="learned">🧠 Vừa học: {learned.label} ({learned.confirmations} lần)</span>}
        <span className="muted">CSDL: {road?.db_total ?? 0} điểm</span>
      </div>
    );
  }
  return (
    <ul className="ahead">
      {items.map((a) => (
        <li key={a.id} className={a.dist_m <= 200 ? "near" : ""}>
          <PointIcon p={a} size={34} />
          <div className="ahead-text">
            <b>
              {a.label}
              {a.value && a.type !== "speed_limit" ? ` · ${a.value}` : ""}
            </b>
            <small>
              {ORIGIN[a.source] || a.source}
              {a.source === "camera" ? ` · ${a.confirmations} lần` : ""}
            </small>
            <i style={{ width: `${Math.max(4, 100 - (a.dist_m / top) * 100)}%` }} />
          </div>
          <span className="ahead-dist">{fmtDist(a.dist_m)}</span>
        </li>
      ))}
    </ul>
  );
}

/** Băng cảnh báo trên video: quá tốc độ, hoặc camera/điểm đen trong 200 m. */
export function roadBanner(road) {
  const over = road?.overspeed;
  if (over?.level >= 2) {
    return {
      cls: over.level >= 3 ? "danger" : "warn", icon: "🚨",
      title: `QUÁ TỐC ĐỘ +${Math.round(over.over_kmh)} km/h`, sub: `Tốc độ tối đa ${over.limit} km/h`,
    };
  }
  const a = (road?.ahead || []).find((x) => x.dist_m <= 200 && ["speed_camera", "traffic_camera", "black_spot", "school"].includes(x.type));
  if (a) {
    const lim = a.value || road?.limit?.value;
    return {
      cls: "info", icon: a.type.endsWith("camera") ? "📷" : "⚠️", title: `${a.label} · ${fmtDist(a.dist_m)}`,
      sub: a.type === "speed_camera" && lim ? `Tốc độ tối đa ${lim} km/h` : "Chú ý giảm tốc độ",
    };
  }
  return null;
}

/** Nút 1 chạm "Thêm camera phạt nguội tại đây" + thông báo có nút Hoàn tác. */
export function AddCameraButton({ onAdded }) {
  const [toast, setToast] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(null), toast.error ? 4000 : 7000);
    return () => clearTimeout(t);
  }, [toast]);
  const add = async () => {
    setBusy(true);
    try {
      const r = await postJSON("/api/points/here", { type: "speed_camera" });
      setToast({ text: `Đã lưu camera phạt nguội #${r.point.id}`, id: r.point.id });
      onAdded?.();
    } catch (e) {
      setToast({ text: e.message, error: true });
    } finally {
      setBusy(false);
    }
  };
  const undo = async () => {
    const id = toast?.id;
    setToast(null);
    if (id) await postJSON(`/api/points/${id}`, undefined, "DELETE").catch(() => {});
    onAdded?.();
  };
  return (
    <>
      <button className="add-cam" onClick={add} disabled={busy} title="Thêm camera phạt nguội tại vị trí hiện tại">
        <CameraGlyph size={30} color="#e11d48" />
        <span>＋ Camera<br />tại đây</span>
      </button>
      {toast && (
        <div className={`toast ${toast.error ? "error" : ""}`}>
          <span>{toast.text}</span>
          {toast.id && <button onClick={undo}>Hoàn tác</button>}
        </div>
      )}
    </>
  );
}

/** Cài đặt nhanh: loại xe, loại đường, khu đông dân cư (đổi tốc độ mặc định TT 38/2024). */
export function RoadSettings({ road, config }) {
  const opt = road?.options || {};
  const set = (body) => postJSON("/api/road/options", body).catch(() => {});
  const vehicles = config?.vehicles || {};
  const roads = config?.road_types || {};
  return (
    <div className="road-settings">
      <label>Loại xe</label>
      <div className="chips">
        {Object.entries(vehicles).map(([k, label]) => (
          <button key={k} className={`chip ${opt.vehicle === k ? "on" : ""}`} onClick={() => set({ vehicle: k })}>{label}</button>
        ))}
      </div>
      <label>Loại đường · Khu vực</label>
      <div className="chips">
        {Object.entries(roads).map(([k, label]) => (
          <button key={k} className={`chip ${opt.road_type === k ? "on" : ""}`} onClick={() => set({ road_type: k })}>{label}</button>
        ))}
        <button className={`chip ${opt.residential ? "on" : ""}`} onClick={() => set({ residential: true })}>Trong khu đông dân cư</button>
        <button className={`chip ${opt.residential === false ? "on" : ""}`} onClick={() => set({ residential: false })}>Ngoài khu đông dân cư</button>
      </div>
      <div className="drawer-foot">
        <span className="muted">CSDL điểm cảnh báo: {road?.db_total ?? 0} điểm</span>
        <span className="chips">
          <a className="chip" href="/api/points/export.geojson" download>⬇ GeoJSON</a>
          <a className="chip" href="/api/points/export.csv" download>⬇ CSV</a>
        </span>
      </div>
    </div>
  );
}
