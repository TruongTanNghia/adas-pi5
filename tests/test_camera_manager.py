"""CameraManager: lỗi camera hiện lý do lên giao diện và tự thử lại (không cần chạy lại ./run.sh)."""
import argparse
import sys
import time
import types

from adas.main import CameraManager
from adas.state import SharedState


def _fake_modules(monkeypatch, fail_times: int):
    calls = {"open": 0, "stopped": 0}

    class Src:
        name = "picamera2"

    def open_source(cam_cfg, override=None):
        calls["open"] += 1
        if calls["open"] <= fail_times:
            raise RuntimeError("Camera __init__ sequence did not complete.")
        return Src()

    class Cam:
        def __init__(self, src):
            self.src = src

        def stop(self):
            calls["stopped"] += 1

    class Vision:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

        def stop(self):
            pass

    cam_mod = types.ModuleType("adas.camera")
    cam_mod.open_source, cam_mod.LatestFrameCamera = open_source, Cam
    vis_mod = types.ModuleType("adas.vision")
    vis_mod.VisionPipeline = Vision
    monkeypatch.setitem(sys.modules, "adas.camera", cam_mod)
    monkeypatch.setitem(sys.modules, "adas.vision", vis_mod)
    return calls


def _args(source=None):
    return argparse.Namespace(source=source, window=False, record=None, max_frames=None)


def _wait(cond, t=3.0):
    end = time.time() + t
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


def test_camera_error_shown_then_retry_succeeds(monkeypatch):
    calls = _fake_modules(monkeypatch, fail_times=2)
    st = SharedState()
    m = CameraManager({"camera": {"source": "auto"}}, _args(), None, None, st, None, retry_s=0.05)
    m.start()
    assert st.system["camera_on"] is False and st.system["camera"] == "lỗi"
    assert "did not complete" in st.system["camera_error"]            # lý do lỗi hiện trên giao diện
    assert _wait(lambda: st.system.get("camera_on"))                  # tự thử lại -> lên hình
    assert st.system["camera"] == "picamera2" and st.system["camera_error"] is None
    assert calls["open"] == 3
    m.stop()
    assert calls["stopped"] == 1


def test_no_retry_for_video_file_or_none(monkeypatch):
    calls = _fake_modules(monkeypatch, fail_times=99)
    st = SharedState()
    m = CameraManager({"camera": {"source": "auto"}}, _args("clip.mp4"), None, None, st, None, retry_s=0.05)
    m.start()
    time.sleep(0.3)
    assert calls["open"] == 1 and st.system["camera_on"] is False      # file video lỗi: không thử lại
    st2 = SharedState()
    CameraManager({"camera": {"source": "auto"}}, _args("none"), None, None, st2, None).start()
    assert st2.system["camera"] == "không dùng" and st2.system["camera_error"] is None
