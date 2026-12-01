import { useState } from "react";
import { useAdasState, useConfig, usePoints, useRoute } from "./api.js";
import MapView from "./components/MapView.jsx";
import {
  AlertLog, NavCard, SearchDrawer, SignStrip, StatusBar, TrafficLight, VideoPanel,
} from "./components/Panels.jsx";
import { AheadList, LimitCluster, roadBanner } from "./components/Road.jsx";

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

  return (
    <div className={`app lvl-${vision?.level || 0} os-${os} ${camOn ? "" : "no-cam"}`}>
      <main className="left">
        {camOn ? (
          <VideoPanel vision={vision} connected={connected} roadBanner={roadBanner(road)} />
        ) : (
          <div className="gps-only">
            <LimitCluster road={road} gps={state?.gps} />
            <AheadList road={road} max={5} />
            {!connected && <div className="offline">Mất kết nối tới thiết bị…</div>}
          </div>
        )}
        {camOn && (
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
