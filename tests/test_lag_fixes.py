"""Pi 4 hết giật / mất tiếng / hỏng chỉ đường:
- ncnn chạy ở tiến trình riêng (ncnn giữ GIL suốt lúc suy luận -> web, giọng nói, GPS bị đứng theo nhịp);
- video gửi lên giao diện theo stream_fps, không chờ nhận diện từng khung;
- trình phát âm thanh treo thì bị dừng sau độ dài câu + 5 s;
- mất GPS (trong nhà) vẫn tìm đường từ vị trí GPS thật cuối cùng."""
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from adas import tts
from adas.config import load_config
from adas.detector import NcnnDetector, NcnnProcess, ProcessNcnnDetector, make_detector, ncnn_threads
from adas.gps import GpsFix
from adas.navigation import Navigator
from adas.state import SharedState

MODEL = "models/yolo26n_320_ncnn_model"


def _bus():
    pytest.importorskip("ncnn")
    cv2 = pytest.importorskip("cv2")
    try:
        import ultralytics
    except ImportError:
        pytest.skip("không có ảnh mẫu bus.jpg của ultralytics")
    img = cv2.imread(str(Path(ultralytics.__file__).parent / "assets" / "bus.jpg"))
    if img is None:
        pytest.skip("không đọc được bus.jpg")
    return img


def test_ncnn_in_child_process_gives_same_boxes():
    img = _bus()
    direct = NcnnDetector(MODEL, 320, 0.35, threads=1)
    worker = NcnnProcess(1, "spawn")
    try:
        proc = ProcessNcnnDetector(MODEL, 320, 0.35, worker=worker)
        assert proc.names == direct.names and proc.imgsz == 320
        a, b = direct(img), proc(img)                     # ảnh được thu nhỏ trước khi gửi -> vẫn khớp
        assert [d.label for d in a] == [d.label for d in b] and "bus" in [d.label for d in b]
        assert max(abs(p - q) for x, y in zip(a, b)
                   for p, q in zip((x.x1, x.y1, x.x2, x.y2), (y.x1, y.y1, y.x2, y.y2))) < 1.0
        proc.classes = proc.class_ids(["bus"])
        assert {d.label for d in proc(img)} == {"bus"}
    finally:
        worker.close()


def test_dead_worker_raises_instead_of_hanging():
    pytest.importorskip("ncnn")
    worker = NcnnProcess(1, "spawn")
    worker._proc.terminate()
    worker._proc.join(5)
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="ncnn"):
        worker.call("run", "x", None, None)
    assert time.monotonic() - t0 < 3


def test_detector_restarts_dead_worker():
    img = _bus()
    worker = NcnnProcess(1, "spawn")
    det = ProcessNcnnDetector(MODEL, 320, 0.35, worker=worker)
    worker._proc.terminate()
    worker._proc.join(5)
    try:
        assert "bus" in [d.label for d in det(img)]              # tự mở tiến trình mới, nạp lại model
        assert det.worker is not worker and det.worker.alive()
    finally:
        det.worker.close()
        NcnnProcess._shared = None


def test_detector_choice_and_threads(monkeypatch):
    pytest.importorskip("ncnn")
    monkeypatch.setitem(sys.modules, "ultralytics", None)        # như Pi OS 32-bit
    assert isinstance(make_detector(MODEL, 320, 0.35, separate_process=False), NcnnDetector)
    with pytest.raises(FileNotFoundError):
        make_detector("models/khong_co_ncnn_model", separate_process=True)
    monkeypatch.setattr("os.cpu_count", lambda: 4)
    assert ncnn_threads("auto") == 3 and ncnn_threads(None) == 3 and ncnn_threads(2) == 2
    monkeypatch.setattr("os.cpu_count", lambda: 2)
    assert ncnn_threads("auto") == 2
    m = load_config(None)["models"]
    assert m["ncnn_process"] == "auto" and m["ncnn_threads"] == "auto"


# ---------------- video mượt ----------------
class FakeCamera:
    """Camera 30 khung/giây, read() như LatestFrameCamera."""

    class source:
        realtime = True
        name = "fake"

    fps = 30.0

    def __init__(self):
        self.frame = np.zeros((720, 1280, 3), np.uint8)

    def read(self, last_seq=-1, timeout=1.0):
        time.sleep(1 / 30)
        return int(time.monotonic() * 30), self.frame, time.monotonic()


class SlowDet:
    last_ms = 400.0
    classes = None

    def warmup(self):
        pass

    def class_ids(self, labels):
        return [9]

    def __call__(self, img):
        time.sleep(0.4)                                          # như Pi 4: nhận diện chậm
        return []


class Gps:
    def speed_kmh(self):
        return None


class Alerts:
    def __getattr__(self, name):                                 # on_hazards, on_light_change, check_overspeed…
        return lambda *a, **k: None


def test_video_stream_does_not_wait_for_detection(monkeypatch):
    pytest.importorskip("cv2")
    from adas import vision as vis

    cfg = load_config(None)
    cfg["models"]["signs"]["enabled"] = False
    cfg["risk"]["enabled"] = False                               # chỉ còn đèn giao thông -> 1 model (SlowDet)
    cfg["web"]["stream_fps"] = 15
    monkeypatch.setattr(vis.VisionPipeline, "_detector", lambda self, mcfg: SlowDet())
    state = SharedState()
    vp = vis.VisionPipeline(cfg, FakeCamera(), Gps(), alerts=Alerts(), state=state)
    assert vp.smooth_stream and isinstance(vp.obj_det, SlowDet)
    vp.start()
    time.sleep(1.6)
    vp.stop()
    vp.join(2)
    seq, jpg = state.get_jpeg()
    assert jpg is not None and jpg[:2] == b"\xff\xd8"
    assert vp.frames_done <= 5 and seq >= 3 * vp.frames_done   # video ~15 khung/s, nhận diện ~2,5 khung/s


# ---------------- âm thanh ----------------
def test_hung_player_is_stopped(tmp_path, caplog, monkeypatch):
    hang = [sys.executable, "-c", "import time; time.sleep(30)"]
    sp = tts.Speaker({"engine": "none", "player": hang, "cache_dir": str(tmp_path)})
    wav = tmp_path / "a.wav"
    tts.write_beep(wav)
    assert 0.2 < tts.wav_seconds(wav) < 0.4
    monkeypatch.setattr(tts, "wav_seconds", lambda p: -4.0)      # giới hạn = -4 + 5 = 1 s cho bài test nhanh
    t0 = time.monotonic()
    with caplog.at_level("WARNING", logger="adas.tts"):
        sp._play(wav, 5)
    assert time.monotonic() - t0 < 5
    assert any("treo" in r.getMessage() for r in caplog.records)


def _silent_wav(path, sec):
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * int(8000 * sec))
    return path


def test_safety_warning_interrupts_navigation_speech(tmp_path):
    """Khách: "bấm chỉ đường thì mất tiếng cảnh báo" – câu dẫn đường 3 s đang đọc, cảnh báo người đi bộ chỉ sống
    2,5 s nên trước đây bị bỏ. Giờ cảnh báo cắt ngang, câu dẫn đường được đọc lại sau."""
    nav_text, ped_text = "Sau ba trăm mét, rẽ phải vào Lê Lợi", "Chú ý, có người đi bộ phía trước"
    wavs = {nav_text: _silent_wav(tmp_path / "nav.wav", 3.0), ped_text: _silent_wav(tmp_path / "ped.wav", 0.5)}
    player = [sys.executable, "-c",
              "import sys,time,wave; w=wave.open(sys.argv[1]); time.sleep(w.getnframes()/w.getframerate())"]
    sp = tts.Speaker({"engine": "none", "player": player, "cache_dir": str(tmp_path / "c"), "beep": False})
    sp._render = wavs.get
    played, orig = [], sp._play
    sp._play = lambda path, prio: (played.append((path.stem, time.monotonic() - t0)), orig(path, prio))
    sp.start()
    t0 = time.monotonic()
    sp.say(nav_text, priority=3, ttl=10)
    time.sleep(0.4)
    sp.say(ped_text, priority=1, ttl=2.5)
    deadline = time.monotonic() + 8
    while len(played) < 3 and time.monotonic() < deadline:
        time.sleep(0.05)
    sp.stop()
    assert [n for n, _ in played] == ["nav", "ped", "nav"]          # cảnh báo chen vào, dẫn đường đọc lại
    assert played[1][1] < 1.5                                       # đọc ngay, không chờ hết câu 3 s
    # câu cùng mức hoặc kém gấp hơn thì không cắt ngang
    sp2 = tts.Speaker({"engine": "none", "player": player, "cache_dir": str(tmp_path / "c2")})
    sp2._proc, sp2._playing_prio = object(), 1
    sp2._kill = lambda: pytest.fail("không được cắt câu ưu tiên 1")
    sp2.say("Biển giới hạn tốc độ", priority=4)
    sp2.say(ped_text, priority=1)


def test_sim_car_drives_route_in_camera_tab_and_starts_at_last_fix():
    from adas.geo import haversine_m
    from adas.gps import SimGps

    g = SimGps((10.77985, 106.699), speed_kmh=36, hz=50)
    g.move_to(21.0285, 105.8542)                                    # vị trí GPS thật cuối cùng (Hà Nội)
    assert (g.latest().lat, g.latest().lon) == (21.0285, 105.8542)
    pts = [(21.0285, 105.8542), (21.0385, 105.8542)]
    route = [None]
    g.route_provider = lambda: route[0]
    g.paused = True                                                 # tab Camera
    g.start()
    try:
        time.sleep(0.3)
        assert g.latest().speed_kmh == 0                            # chưa dẫn đường: xe đứng yên
        route[0] = (1, pts, [0.0, haversine_m(*pts[0], *pts[1])])
        time.sleep(0.6)
        f = g.latest()
        assert f.speed_kmh == 36 and f.lat > 21.0285                # dẫn đường: xe chạy theo tuyến cả ở tab Camera
    finally:
        g.stop()


# ---------------- chỉ đường khi mất GPS ----------------
class FakeGps:
    def __init__(self, fix):
        self.fix = fix

    def latest(self):
        return self.fix


def _nav(tmp_path, fix):
    cfg = load_config(None)["navigation"]
    cfg["routes_api_key"] = ""
    cfg["last_position_file"] = str(tmp_path / "last_position.json")
    nav = Navigator(cfg, FakeGps(fix), None)
    origins = []

    class Geo:
        def search(self, q, near=None):
            return 10.7800, 106.7025, "Chợ Bến Thành"

    class Osrm:
        def compute(self, origin, dest, heading=None):
            origins.append(origin)
            return {"code": "Ok", "routes": [{"distance": 1000, "duration": 200, "geometry": "_p~iF~ps|U_ulLnnqC",
                                              "legs": [{"steps": []}]}]}

    nav.geocoder, nav.osm = Geo(), Osrm()
    return nav, origins


def test_no_gps_routes_from_last_known_position(tmp_path):
    real = GpsFix(lat=10.7769, lon=106.7009, valid=True, source="serial", ts=time.monotonic())
    nav, _ = _nav(tmp_path, real)
    nav.remember(replace(real, source="sim"), now=0)             # GPS mô phỏng không được lưu
    assert not (tmp_path / "last_position.json").exists()
    nav.remember(real, now=0)
    assert (tmp_path / "last_position.json").exists()

    nav2, origins = _nav(tmp_path, GpsFix(valid=False))          # khởi động lại trong nhà, chưa có GPS
    assert nav2.last_pos == pytest.approx((10.7769, 106.7009))
    res = nav2.set_destination("Chợ Bến Thành")
    assert res["ok"] and origins == [pytest.approx((10.7769, 106.7009))]


def test_no_gps_and_no_history_explains_what_to_do(tmp_path):
    nav, origins = _nav(tmp_path, GpsFix(valid=False))
    res = nav.set_destination("Chợ Bến Thành")
    assert not res["ok"] and "--gps sim" in res["error"] and "cửa sổ" in res["error"] and origins == []


def test_network_error_is_explained(tmp_path):
    requests = pytest.importorskip("requests")
    fix = GpsFix(lat=10.7769, lon=106.7009, valid=True, source="serial", ts=time.monotonic())
    nav, _ = _nav(tmp_path, fix)

    class Offline:
        def search(self, q, near=None):
            raise requests.exceptions.ConnectionError("Failed to resolve 'nominatim.openstreetmap.org'")

    nav.geocoder = Offline()
    res = nav.set_destination("Chợ Bến Thành")
    assert not res["ok"] and "Internet" in res["error"] and "ConnectionError" in res["error"]
    assert nav.snapshot()["message"] == res["error"]                # giao diện hiện cùng câu

