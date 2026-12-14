"""Soát lại biển theo hình: 60 bị đọc thành 80, 40 thành 10, cấm rẽ phải thành cấm rẽ trái..."""
import cv2
import numpy as np
import pytest

from adas.config import resolve_path
from adas.detector import Detection
from adas.sign_check import check_signs, read_first_digit
from adas.signs import SignCatalog

CAT = SignCatalog(resolve_path("data/signs_vi.yaml"))


def sign(text, size=80, blur=0.0):
    im = np.full((240, 240, 3), 110, np.uint8)
    cv2.circle(im, (120, 120), 118, (30, 30, 200), -1)
    cv2.circle(im, (120, 120), 94, (245, 245, 245), -1)
    n, step = len(text), 62 if len(text) == 2 else 50
    for i, ch in enumerate(text):
        x = int(120 + (i - (n - 1) / 2) * step)
        if ch == "0":                       # số 0 của font OpenCV có gạch chéo -> tự vẽ
            cv2.ellipse(im, (x, 120), (17, 33), 0, 0, 360, (25, 25, 25), 12, cv2.LINE_AA)
        else:
            (w, h), _ = cv2.getTextSize(ch, cv2.FONT_HERSHEY_SIMPLEX, 3.4, 12)
            cv2.putText(im, ch, (x - w // 2, 120 + h // 2), cv2.FONT_HERSHEY_SIMPLEX, 3.4, (25, 25, 25), 12, cv2.LINE_AA)
    im = cv2.resize(im, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(im, (0, 0), blur) if blur else im


def check(shown, said, conf=.95, size=80):
    frame = np.full((200, 300, 3), 90, np.uint8)
    frame[50:50 + size, 100:100 + size] = sign(shown, size)
    return check_signs([Detection(100, 50, 100 + size, 50 + size, conf, 0, f"Speed limit {said}km/h")], frame, CAT)


@pytest.mark.parametrize("size", [40, 60, 120])
@pytest.mark.parametrize("text,digit", [("80", 8), ("60", 6), ("40", 4)])
def test_reads_digit(text, digit, size):
    assert read_first_digit(sign(text, size)) == digit


@pytest.mark.parametrize("text", ["20", "30", "50", "70", "90", "100", "120"])
def test_other_numbers_never_become_4_6_8(text):
    assert read_first_digit(sign(text)) not in (4, 6, 8)


@pytest.mark.parametrize("shown,said", [("60", 80), ("40", 10), ("80", 50)])
def test_wrong_value_is_corrected(shown, said):
    d, = check(shown, said)
    assert CAT.lookup(d.label).value == int(shown) and d.extra["model_label"] == f"Speed limit {said}km/h"


@pytest.mark.parametrize("v", ["20", "30", "40", "50", "60", "70", "80", "90", "100", "120"])
def test_right_value_is_untouched(v):
    d, = check(v, int(v), .7)
    assert CAT.lookup(d.label).value == int(v) and d.conf == .7


def test_unreadable_keeps_model_but_never_10():
    flat = np.full((200, 300, 3), 128, np.uint8)
    box = (100, 50, 160, 110)
    assert len(check_signs([Detection(*box, .9, 0, "Speed limit 80km/h")], flat, CAT)) == 1
    assert check_signs([Detection(*box, .9, 0, "Speed limit 10km/h")], flat, CAT) == []


def test_other_signs_and_edges():
    f = np.zeros((20, 20, 3), np.uint8)
    d = Detection(0, 0, 10, 10, .9, 0, "Stop")
    assert check_signs([d], f, CAT) == [d]
    assert read_first_digit(np.zeros((0, 5, 3), np.uint8)) is None


def turn(right, size=70, ring=(40, 40, 190)):
    im = np.full((128, 128, 3), 120, np.uint8)
    cv2.circle(im, (64, 64), 62, ring, -1)
    cv2.circle(im, (64, 64), 47, (235, 235, 235), -1)
    cv2.line(im, (80, 94), (80, 48), (20, 20, 20), 12)
    cv2.line(im, (80, 48), (54, 48), (20, 20, 20), 12)
    cv2.fillPoly(im, [np.array([[32, 48], [54, 32], [54, 64]])], (20, 20, 20))
    if right:
        im = im[:, ::-1].copy()
    cv2.line(im, (32, 32), (96, 96), ring, 9)
    return cv2.resize(im, (size, size), interpolation=cv2.INTER_AREA)


def code(im, label):
    s = im.shape[0]
    d, = check_signs([Detection(0, 0, s, s, .9, 0, label)], im, CAT)
    return CAT.lookup(d.label).code


@pytest.mark.parametrize("size", [24, 40, 100])
def test_turn_direction(size):
    assert code(turn(True, size), "No Left Turn") == "P.123b"
    assert code(turn(False, size), "No Left Turn") == "P.123a"
    assert code(turn(True, size), "No Right Turn") == "P.123b"


def test_background_colour_splits_mixed_classes():
    yellow, blue, white = (np.full((60, 60, 3), c, np.uint8) for c in ((20, 170, 240), (200, 100, 20), (230, 230, 230)))
    assert code(yellow, "No Right Turn") == "W.201b"
    assert code(yellow, "Narrow road both sides") == "W.203a"
    assert code(white, "Narrow road both sides") == "P.103b"
    assert code(blue, "End of all prohibition") == "R.301"
    assert code(white, "End of all prohibition") == "DP.135"


def test_classes_named_wrong_in_dataset():
    assert CAT.lookup("Turn Right Only").code == "R.302a"
    assert CAT.lookup("Pedestrian Lane").code == "I.423b"
