"""Biển dễ lẫn (60/80, cấm đỗ / cấm dừng đỗ): không đọc bừa khi model còn phân vân."""
from adas.config import resolve_path
from adas.detector import Detection
from adas.signs import SignCatalog, SignTracker

CAT = SignCatalog(resolve_path("data/signs_vi.yaml"))


def sp(v, conf, x=500):
    return Detection(x, 100, x + 60, 160, conf, 0, f"Speed limit {v}km/h")


def run(frames, hits=2, window=3):
    t = SignTracker(CAT, confirm_hits=hits, confirm_window=window)
    return [i.key for n, f in enumerate(frames) for i in t.update(f, ts=float(n))]


def test_flickering_value_is_not_announced_until_clear():
    assert run([[sp(60, .5)], [sp(80, .8)], [sp(60, .55)]]) == []        # 1,05 so với 0,8: còn phân vân
    assert run([[sp(80, .6)], [sp(60, .9)], [sp(60, .9)]]) == ["P.127:60"]


def test_same_box_two_classes_keeps_stronger():
    assert run([[sp(60, .9), sp(80, .6)]] * 3) == ["P.127:60"]


def test_two_real_signs_side_by_side_both_announced():
    assert sorted(run([[sp(60, .9, 300), sp(80, .9, 600)]] * 3)) == ["P.127:60", "P.127:80"]


def test_unrelated_signs_do_not_block():
    stop = Detection(0, 0, 50, 50, .9, 0, "Stop")
    assert run([[sp(60, .7)], [stop], [sp(60, .7)], [stop]]) != []


def test_next_speed_sign_still_accepted():
    frames = [[sp(60, .9)]] * 3 + [[]] * 3 + [[sp(80, .9)]] * 2
    assert run(frames) == ["P.127:60", "P.127:80"]
