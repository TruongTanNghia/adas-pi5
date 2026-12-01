import { useState } from "react";
import { useAdasState, useConfig, useRoute } from "./api.js";
import MapView from "./components/MapView.jsx";
import {
  AlertLog, NavCard, SearchDrawer, SignStrip, SpeedCluster, StatusBar, TrafficLight, VideoPanel,
} from "./components/Panels.jsx";

export default function App() {
  const [state, connected] = useAdasState();
  const config = useConfig();
  const nav = state?.nav;
  const route = useRoute(nav?.route_version);
  const [search, setSearch] = useState(false);
  const vision = state?.vision;

  return (
    <div className={`app lvl-${vision?.level || 0}`}>
      <main className="left">
        <VideoPanel vision={vision} connected={connected} />
        <div className="cluster">
          <SpeedCluster gps={state?.gps} limit={state?.speed_limit} overspeed={state?.overspeed} />
          <TrafficLight state={vision?.light} />
          <SignStrip signs={vision?.signs} signModel={vision?.sign_model} />
        </div>
      </main>
      <aside className="right">
        <NavCard nav={nav} onOpenSearch={() => setSearch(true)} />
        <MapView config={config} route={route} gps={state?.gps} nav={nav} />
        <AlertLog alerts={state?.alerts} />
      </aside>
      <StatusBar state={state} connected={connected} />
      <SearchDrawer open={search} onClose={() => setSearch(false)} config={config} nav={nav} gps={state?.gps} />
    </div>
  );
}
