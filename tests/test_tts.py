"""Phát âm thanh: tự chọn trình phát qua PipeWire như trình duyệt; lỗi phát phải hiện ra, không bị giấu."""
import logging
import sys

from adas import tts


def test_pick_player_prefers_pipewire(monkeypatch, tmp_path):
    (tmp_path / "pipewire-0").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(tts.shutil, "which", lambda exe: f"/usr/bin/{exe}")
    assert tts.pick_player("auto") == (["pw-play"], None)
    assert tts.pick_player(None) == (["pw-play"], None)


def test_pick_player_pulse_then_aplay(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(tts.shutil, "which", lambda exe: f"/usr/bin/{exe}")
    assert tts.pick_player("auto") == (["aplay", "-q"], None)          # không có phiên âm thanh nào
    (tmp_path / "pulse").mkdir()
    (tmp_path / "pulse" / "native").touch()
    assert tts.pick_player("auto") == (["paplay"], None)
    monkeypatch.setattr(tts.shutil, "which", lambda exe: None if exe == "paplay" else f"/usr/bin/{exe}")
    assert tts.pick_player("auto") == (["aplay", "-q"], None)


def test_pick_player_explicit_kept():
    assert tts.pick_player(["aplay", "-q", "-D", "plughw:CARD=Headphones"]) == \
        (["aplay", "-q", "-D", "plughw:CARD=Headphones"], None)
    assert tts.pick_player("pw-play") == (["pw-play"], None)


def test_play_error_is_logged_once(tmp_path, caplog):
    fail = [sys.executable, "-c", "import sys; sys.stderr.write('audio open error: Host is down'); sys.exit(1)"]
    sp = tts.Speaker({"engine": "none", "player": fail, "cache_dir": str(tmp_path)})
    wav = tmp_path / "a.wav"
    tts.write_beep(wav)
    with caplog.at_level(logging.WARNING, logger="adas.tts"):
        sp._play(wav, 5)
        sp._play(wav, 5)
    warns = [r.getMessage() for r in caplog.records if "Không phát được âm thanh" in r.getMessage()]
    assert len(warns) == 1 and "Host is down" in warns[0]


def test_play_ok_is_silent(tmp_path, caplog):
    ok = [sys.executable, "-c", "pass"]
    sp = tts.Speaker({"engine": "none", "player": ok, "cache_dir": str(tmp_path)})
    wav = tmp_path / "a.wav"
    tts.write_beep(wav)
    with caplog.at_level(logging.WARNING, logger="adas.tts"):
        sp._play(wav, 5)
    assert not [r for r in caplog.records if "Không phát được" in r.getMessage()]
