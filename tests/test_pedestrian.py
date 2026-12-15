"""Cảnh báo người phía trước bật sẵn (risk.watch: [pedestrian]); biển báo xác nhận 2/3 trên Pi 4."""
from adas.alerts import AlertManager
from adas.config import DEFAULTS, deep_merge, load_config
from adas.detector import Detection
from adas.risk import RiskAssessor, watched_groups
from adas.signs import SignCatalog, SignTracker
from adas.tracker import IouTracker


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, text, **kw):
        self.said.append(text)


def test_watch_defaults_to_pedestrians_only():
    rc = load_config(None)["risk"]
    assert rc["enabled"] and watched_groups(rc) == {"person": "pedestrian"}
    both = watched_groups({**rc, "watch": ["pedestrian", "vehicle"]})
    assert both["person"] == "pedestrian" and both["car"] == "vehicle" and "motorcycle" not in both
    assert len(watched_groups({**rc, "watch": []})) == len(rc["groups"])      # bỏ trống = tất cả
    assert watched_groups({**rc, "enabled": False}) == {}


def run_scene(dets_per_frame, speed_kmh=None):
    """Như VisionPipeline: lọc theo nhóm cần cảnh báo -> tracker -> RiskAssessor -> AlertManager."""
    cfg = load_config(None)
    groups = watched_groups(cfg["risk"])
    ra, tr, sp = RiskAssessor(cfg["risk"], cfg["camera"]), IouTracker(), FakeSpeaker()
    am = AlertManager(cfg["alerts"], sp, cfg["risk"])
    top = 0
    for i, dets in enumerate(dets_per_frame):
        tracks = tr.update([d for d in dets if d.label in groups], i * 0.4, groups, (720, 1280))  # ~2,5 khung/s (Pi 4)
        hazards, top = ra.assess(tracks, (720, 1280, 3), speed_kmh)
        am.on_hazards(hazards, top, speed_kmh, now=i * 0.4)
    return sp.said, top


def person(h, cx=640):
    return Detection(cx - h * 0.2, 700 - h, cx + h * 0.2, 700, 0.8, 0, "person")


def test_person_ahead_is_announced_without_gps():
    # người đứng giữa làn ~10 m (khung cao 150 px ở 720p, góc dọc 41°), GPS chưa fix (tốc độ None)
    said, top = run_scene([[person(150)]] * 4)
    assert top >= 2 and "Chú ý, có người đi bộ phía trước" in said


def test_person_very_close_is_danger():
    said, top = run_scene([[person(300 + 40 * i)] for i in range(4)], speed_kmh=20)
    assert top == 3 and said[0] == "Nguy hiểm! Có người phía trước, phanh ngay!"


def test_person_on_sidewalk_and_cars_are_quiet():
    said, _ = run_scene([[person(150, cx=60)]] * 4)                          # lề trái, ngoài làn
    assert said == []
    car = Detection(500, 400, 780, 700, 0.9, 2, "car")                        # mặc định không cảnh báo ô tô
    said, top = run_scene([[car]] * 4, speed_kmh=40)
    assert said == [] and top == 0


def test_stopped_car_does_not_nag():
    said, _ = run_scene([[person(150)]] * 4, speed_kmh=0)                     # xe đứng yên chờ đèn
    assert said == []


def test_pi4_signs_confirm_in_two_of_three():
    pi4 = deep_merge(DEFAULTS, DEFAULTS["profiles"]["pi4"])["models"]["signs"]
    assert (pi4["confirm_hits"], pi4["confirm_window"]) == (2, 3)
    cat = SignCatalog(data={"signs": {"P.102": {"name": "Cấm đi ngược chiều", "type": "prohibitory"}}})
    st = SignTracker(cat, pi4["confirm_hits"], pi4["confirm_window"], hold_s=6, repeat_s=30)
    sign = Detection(900, 100, 960, 160, 0.7, 0, "P.102")
    assert st.update([sign], ts=0.0) == []
    got = st.update([sign], ts=1.0)                                            # lần thứ 2 (~1 s sau) -> xác nhận
    assert [i.code for i in got] == ["P.102"] and got[0].speech() == "Biển cấm đi ngược chiều"


def test_pi4_sure_sign_confirms_at_first_sight():
    pi4 = deep_merge(DEFAULTS, DEFAULTS["profiles"]["pi4"])["models"]["signs"]
    cat = SignCatalog(data={"signs": {"P.102": {"name": "Cấm đi ngược chiều", "type": "prohibitory"}}})
    st = SignTracker(cat, pi4["confirm_hits"], pi4["confirm_window"], hold_s=6, repeat_s=30,
                     instant_conf=pi4["instant_conf"])
    assert st.update([Detection(900, 100, 960, 160, 0.7, 0, "P.102")], ts=0.0) == []     # chưa chắc: chờ lần 2
    st2 = SignTracker(cat, pi4["confirm_hits"], pi4["confirm_window"], hold_s=6, repeat_s=30,
                      instant_conf=pi4["instant_conf"])
    got = st2.update([Detection(900, 100, 960, 160, 0.9, 0, "P.102")], ts=0.0)            # rất chắc: đọc ngay
    assert [i.code for i in got] == ["P.102"]


def test_pi4_skips_object_model_on_sign_turn_unless_person_seen():
    from adas.vision import VisionPipeline
    cfg = deep_merge(DEFAULTS, DEFAULTS["profiles"]["pi4"])
    v = VisionPipeline.__new__(VisionPipeline)
    v.cfg, v.sign_cfg, v.sign_det, v._watch_until = cfg, cfg["models"]["signs"], object(), 0.0
    v._turn = (-1, False)
    assert cfg["models"]["signs"]["every_n_frames"] == 2
    assert [v._skip_objects(i, 10.0) for i in (1, 2, 3, 4)] == [False, True, False, True]
    v._watch_until = 12.0                                   # vừa thấy người: lượt nào cũng chạy model người
    assert not any(v._skip_objects(i, 10.0) for i in (5, 6, 7, 8))
    assert [v._sign_turn(i, 10.0) for i in (5, 6, 7, 8, 9)] == [False, True, False, False, True]   # biển 1/3
