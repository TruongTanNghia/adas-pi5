"""Kho giọng đọc sẵn (Pi OS 32-bit): phải phủ mọi câu phần mềm nói, và ghép được câu có tên đường lạ."""
import numpy as np
import pytest

from adas import alerts, voice_pack as vp
from adas.config import resolve_path
from adas.navigation import lower_first
from adas.osm_nav import osrm_instruction
from adas.road_alerts import point_phrase
from adas.pointdb import AlertPoint
from adas.tts import Speaker, make_engine
from adas.vi_text import distance_phrase, duration_phrase

PACK = resolve_path("models/voices/vi_pack.zip")


@pytest.fixture(scope="module")
def pack():
    return vp.VoicePack(PACK)


def missing(pack, text):
    w = vp.tokens(text)[0]
    return [" ".join(w[a:b]) for a, b, ok in pack.split(w) if not ok]


def test_pack_covers_every_phrase(pack):
    """Đỏ = có câu/biển mới chưa được đọc sẵn -> chạy lại tools/build_voice_pack.py."""
    import yaml
    labels = set()
    for m in resolve_path("models").glob("signs*_ncnn_model/metadata.yaml"):
        labels |= set(yaml.safe_load(m.read_text(encoding="utf-8"))["names"].values())
    assert [p for p in vp.phrases(labels=sorted(labels)) if vp.key_of(p) not in pack.index] == []


def test_real_sentences_need_no_fallback(pack):
    turn = osrm_instruction({"maneuver": {"type": "turn", "modifier": "right"}, "name": "Nguyễn Huệ"})[0]
    number = osrm_instruction({"maneuver": {"type": "turn", "modifier": "left"}, "name": "Đường số 12"})[0]
    texts = [
        alerts.overspeed_text(3, 60),
        "Phía trước năm trăm mét " + point_phrase(AlertPoint("speed_camera", 0, 0, value=60)),
        f"Sau {distance_phrase(296)}, {lower_first(turn)}", f"Sau {distance_phrase(80)}, {lower_first(number)}",
        "Điểm đến sẽ ở bên phải",
    ]
    for m in (40, 950, 1300, 9900, 12345, 87000, 105000, 250000):
        texts.append(f"Bắt đầu dẫn đường. Quãng đường {distance_phrase(m)}, khoảng {duration_phrase(m / 8)}.")
    for t in texts:
        assert missing(pack, t) == [], t


def test_unknown_street_only_name_goes_to_fallback(pack):
    assert missing(pack, "Sau ba trăm mét, rẽ phải vào Zyx Qwerty") == ["zyx qwerty"]


def test_engine_mixes_fallback_only_for_unknown_part(tmp_path):
    said = []

    class Fake:
        name = "fake"

        def render(self, text, path):
            said.append(text)
            vp.write_wav(path, 0.3 * np.sin(np.arange(8000) / 8, dtype=np.float32))
            return True

    e = vp.PackEngine(PACK, Fake())
    out = tmp_path / "a.wav"
    assert e.render("Sau ba trăm mét, rẽ phải vào Zyx Qwerty", out) and said == ["zyx qwerty"]
    x = vp.read_wav(out)
    assert 2.0 < len(x) / vp.RATE < 6.0 and 0.1 < np.abs(x).max() <= 1.0
    said.clear()
    assert e.render("Hello my friend", out) and said == ["Hello my friend"]


def test_engine_without_any_fallback_still_speaks(tmp_path):
    e = vp.PackEngine(PACK, None)
    assert e.render("Rẽ phải vào Zyx Qwerty", tmp_path / "a.wav")
    assert not e.render("Hello my friend", tmp_path / "b.wav")


def test_auto_engine_uses_pack_when_piper_missing(tmp_path):
    cfg = {"engine": "auto", "piper_model": "khong/co.onnx", "cache_dir": str(tmp_path), "player": "khong-co"}
    e = make_engine(cfg)
    assert isinstance(e, vp.PackEngine)
    sp = Speaker(cfg)
    assert sp._render("Đèn đỏ phía trước").stat().st_size > 10000


def test_ulaw_roundtrip():
    x = np.linspace(-1, 1, 999, dtype=np.float32)
    assert np.abs(vp.ulaw_decode(vp.ulaw_encode(x)) - x).max() < 0.03
