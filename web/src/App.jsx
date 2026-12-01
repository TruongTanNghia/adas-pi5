import { useEffect, useState } from "react";
import { postJSON, useAdasState, useConfig, usePoints, useRoute } from "./api.js";
import MapView from "./components/MapView.jsx";
import {
  AlertLog, NavCard, SearchDrawer, SignStrip, StatusBar, TrafficLight, VideoPanel,
} from "./components/Panels.jsx";
import { AheadList, LimitCluster, roadBanner } from "./components/Road.jsx";

const VIEW_KEY = "adas.view";

function ViewTabs({ view, onPick, camOn }) {
  return (
    <nav className="view-tabs">
      <button className={`view-tab ${view === "sim" ? "on" : ""}`} onClick={() => onPick("sim")}>
        Mô phỏng
      </button>
      <button className={`view-tab ${view === "camera" ? "on" : ""}`} onClick={() => onPick("camera")}
        title={camOn ? "Camera đang chạy" : "Camera chưa bật"}>
        <span className={`dot ${camOn ? "live" : ""}`} />
        Camera
      </button>
    </nav>
  );
}

function CameraOff({ system }) {
  const failed = system?.camera === "lỗi";
  return (
    <div className="cam-off">
      <b>Camera chưa bật</b>
      <span>
        {failed
          ? "Không mở được camera – chương trình tự thử lại mỗi 5 giây."
          : "Chương trình đang chạy không dùng camera (--source none)."}
      </span>
      {failed && system?.camera_error && <code className="cam-err">{system.camera_error}</code>}
      <small>Kiểm tra riêng camera: tắt ./run.sh rồi chạy python tools/camera_test.py</small>
    </div>
  );
}

export default function App() {
  const [state, connected] = useAdasState();
  const config = useConfig();
  const nav = state?.nav;
  const road = state?.road;
  const route = useRoute(nav?.route_version);
  const [search, setSearch] = useState(false);
  const [addKey, setAddKey] = useState(0);
  const points = usePoints(state?.gps, route, `${addKey}-${road?.db_total ?? 0}`);
  const vision = state?.vision;
  const camOn = state?.system?.camera_on !== false;
  const os = road?.overspeed?.level || 0;
  // 2 tab: "Mô phỏng" (tuyến demo + GPS giả lập, mặc định) và "Camera" (dừng mô phỏng, xem video).
  const [view, setView] = useState(() => localStorage.getItem(VIEW_KEY) || "sim");
  const pickView = (v) => {
    setView(v);
    localStorage.setItem(VIEW_KEY, v);
  };
  // báo tab cho máy chủ (dừng / chạy lại mô phỏng) – cả khi vừa mở trang hoặc máy chủ vừa khởi động lại
  useEffect(() => {
    if (connected) postJSON("/api/view", { view }).catch(() => {});
  }, [connected, view]);
  const showCam = view === "camera";

  return (
    <div className={`app lvl-${vision?.level || 0} os-${os} ${showCam ? "" : "no-cam"}`}>
      <main className="left">
        <ViewTabs view={view} onPick={pickView} camOn={camOn} />
        {showCam ? (
          camOn ? (
            <VideoPanel vision={vision} connected={connected} roadBanner={roadBanner(road)} />
          ) : (
            <CameraOff system={state?.system} />
          )
        ) : (
          <div className="gps-only">
            <LimitCluster road={road} gps={state?.gps} />
            <AheadList road={road} max={5} />
            {!connected && <div className="offline">Mất kết nối tới thiết bị…</div>}
          </div>
        )}
        {showCam && (
          <div className="cluster">
            <LimitCluster road={road} gps={state?.gps} />
            <AheadList road={road} max={3} />
            <div className="cluster-side">
              <TrafficLight state={vision?.light} />
              <SignStrip signs={vision?.signs} signModel={vision?.sign_model} />
            </div>
          </div>
        )}
      </main>
      <aside className="right">
        <NavCard nav={nav} onOpenSearch={() => setSearch(true)} />
        <MapView config={config} route={route} gps={state?.gps} nav={nav} points={points}
          onPointsChanged={() => setAddKey((k) => k + 1)} />
        <AlertLog alerts={state?.alerts} />
      </aside>
      <StatusBar state={state} connected={connected} />
      <SearchDrawer open={search} onClose={() => setSearch(false)} config={config} nav={nav} gps={state?.gps} road={road} />
    </div>
  );
}
