"""Nhận biển bằng hình mẫu chuẩn: biển in giấy, biển to giữa khung hình."""
import cv2
import numpy as np
import pytest

from adas.config import resolve_path
from adas.detector import Detection
from adas.hud import draw_hud
from adas.sign_check import check_signs
from adas.sign_match import SignMatcher
from adas.signs import SignCatalog, SignTracker

CAT = SignCatalog(resolve_path("data/signs_vi.yaml"))
TPL = resolve_path("data/sign_templates.npz")
M = SignMatcher(TPL)
Z = np.load(TPL)
LABELS, KINDS = [str(x) for x in Z["labels"]], [str(x) for x in Z["kinds"]]


def printed(label, px=220, dull=True):
    """Biển in trên giấy xám, hơi mờ và có nhiễu như camera trong nhà."""
    i = LABELS.index(label)
    im = cv2.resize(Z["patches"][i], (px, px), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    m = np.zeros((px, px), np.uint8)
    if KINDS[i] == "round":
        cv2.circle(m, (px // 2, px // 2), px // 2 - 2, 255, -1)
    elif KINDS[i] == "tri_up":
        cv2.fillPoly(m, [np.array([[px // 2, 2], [2, px - 2], [px - 2, px - 2]])], 255)
    else:
        m[2:-2, 2:-2] = 255
    paper = np.full((px * 2, px * 2, 3), 255, np.float32)
    o = px // 2
    paper[o:o + px, o:o + px][m > 0] = im[m > 0]
    frame = np.full((720, 1280, 3), 175, np.float32)
    h = min(720, 2 * px)
    frame[:h, 400:400 + 2 * px] = (paper * .46 + 28 if dull else paper)[:h]
    frame += np.random.default_rng(0).normal(0, 4, frame.shape)
    return cv2.GaussianBlur(np.clip(frame, 0, 255).astype(np.uint8), (0, 0), 1.2)


@pytest.mark.parametrize("label", ["P123a", "P123b", "P124a", "P130", "P131a", "P102", "R122", "P127-40", "P127-60",
                                   "P127-80", "W225", "W224", "W201a", "R303", "I408"])
def test_printed_sign_is_read(label):
    dets = M(printed(label))
    want = CAT.lookup(label)
    assert [(CAT.lookup(d.label).code, CAT.lookup(d.label).value) for d in dets] == [(want.code, want.value)]


def test_every_template_is_in_catalog():
    assert all(CAT.lookup(x).type != "unknown" for x in LABELS)


def test_plain_and_coloured_scenes_give_nothing():
    f = np.full((720, 1280, 3), 170, np.uint8)
    assert M(f) == []
    cv2.circle(f, (400, 300), 90, (30, 30, 200), -1)            # đĩa đỏ, hộp xanh, tam giác đỏ trơn
    cv2.rectangle(f, (700, 200), (900, 400), (200, 90, 20), -1)
    cv2.fillPoly(f, [np.array([[1100, 200], [1000, 380], [1200, 380]])], (30, 30, 200))
    assert M(f) == []


def test_two_matches_confirm_without_moving_model_window():
    t = SignTracker(CAT, confirm_hits=2, confirm_window=3)
    d = M(printed("P123a"))
    assert t.update(d, ts=0.0, advance=False) == []
    assert [i.code for i in t.update(d, ts=0.3, advance=False)] == ["P.123a"]
    b = d[0]
    wrong = Detection(b.x1, b.y1, b.x2, b.y2, .95, 4, "No Trucks")        # model gọi tên khác cho chính biển đó
    assert t.update([wrong], ts=0.5) == [] and t.update([wrong], ts=0.9) == []
    assert [x["code"] for x in t.active()] == ["P.123a"]


def test_low_confidence_is_shown_but_not_spoken():
    t = SignTracker(CAT, confirm_hits=2, confirm_window=3)
    d = [Detection(10, 10, 60, 60, .42, 0, "No Parking")]
    assert t.update(d, ts=0.0) == [] and t.update(d, ts=1.0) == []
    (box, info, confirmed, conf), = t.boxes(1.0)
    assert info.code == "P.131a" and not confirmed and conf == .42


def test_speed_sign_on_blue_sign_is_rejected():
    f = np.full((200, 200, 3), 170, np.uint8)
    cv2.circle(f, (100, 100), 40, (150, 70, 25), -1)
    assert check_signs([Detection(40, 40, 160, 160, .8, 0, "Speed limit 110km/h")], f, CAT) == []


def test_hud_draws_vietnamese_name_inside_frame():
    img = np.zeros((360, 640, 3), np.uint8)
    info = CAT.lookup("P123a")
    out = draw_hud(img, zone_px=None, tracks=[], sign_boxes=[((600, 2, 639, 60), info, True, .95)], sign_roi_px=None,
                   lights=[], top_level=0, fps=1.0, infer_ms={}, blink=False)
    assert out.shape == (360, 640, 3) and (out[62:110, 300:] > 0).any()
