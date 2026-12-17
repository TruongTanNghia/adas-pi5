"""Đèn giao thông bằng OpenCV: đèn LED chói trong vỏ tối được nhận đúng màu; biển viền đỏ, tán lá, đèn
đường, đèn hậu trên thân xe sáng màu thì không; tự tìm phải lặp lại nhiều khung; có khung bao của model
thì đọc màu ngay và giữ vài giây khi model không chạy."""
import cv2
import numpy as np

from adas.light_cv import CvLightDetector, LightFinder

COLORS = {"red": (40, 40, 255), "yellow": (0, 200, 255), "green": (170, 255, 40)}   # BGR quầng đèn


def sky(w=1280, h=720):
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (215, 205, 195)                    # trời xám sáng
    img[h // 2:] = (90, 95, 100)                # mặt đường
    return img


def draw_light(img, cx, top, color, d=22, lit=0):
    """Cột đèn dựng đứng 3 bóng, bóng số `lit` (0 trên cùng) đang sáng: lõi trắng chói + quầng màu."""
    cv2.rectangle(img, (cx - int(0.75 * d), top), (cx + int(0.75 * d), top + int(3.6 * d)), (25, 25, 25), -1)
    for i in range(3):
        cy = top + int(0.6 * d) + int(1.2 * d) * i
        if i == lit:
            cv2.circle(img, (cx, cy), d // 2, COLORS[color], -1)
            cv2.circle(img, (cx, cy), int(d * 0.32), (250, 250, 250), -1)
        else:
            cv2.circle(img, (cx, cy), d // 2, (45, 45, 45), -1)
    return img


def test_lit_lamp_in_dark_housing_found_with_right_color():
    det = CvLightDetector()
    for lit, color in enumerate(["red", "yellow", "green"]):
        img = draw_light(sky(), 640, 120, color, lit=lit)
        found = det(img)
        assert found and found[0].color == color, (color, found)
        x1, y1, x2, y2 = found[0].box
        assert 620 < (x1 + x2) / 2 < 660


def test_look_alikes_rejected():
    img = sky()
    cv2.circle(img, (300, 150), 24, (30, 30, 230), 7)          # biển cấm: viền đỏ, ruột trắng
    cv2.circle(img, (300, 150), 16, (250, 250, 250), -1)
    cv2.circle(img, (520, 120), 30, (40, 160, 40), -1)         # tán lá xanh
    cv2.circle(img, (760, 90), 10, (255, 255, 255), -1)        # đèn đường trắng
    cv2.rectangle(img, (900, 220), (1100, 330), (200, 200, 205), -1)   # đuôi xe màu bạc
    for x in (930, 1070):                                       # hai đèn hậu đỏ
        cv2.circle(img, (x, 260), 9, (40, 40, 255), -1)
        cv2.circle(img, (x, 260), 4, (245, 245, 255), -1)
    assert CvLightDetector()(img) == []


def test_lamp_below_roi_ignored():
    img = draw_light(sky(), 640, 500, "red")                    # nửa dưới khung: không phải đèn treo
    assert CvLightDetector()(img) == []


def test_finder_standalone_needs_repeats():
    lf = LightFinder({"center_band": [0.15, 0.85], "opencv": {"persist": 3}})
    img = draw_light(sky(), 640, 120, "red")
    res = [lf.update(img, t * 0.5)[1] for t in range(4)]
    assert res == [None, None, "red", "red"]
    assert lf.update(sky(), 2.5)[1] is None                    # mất đốm -> đếm lại từ đầu
    assert lf.update(img, 3.0)[1] is None


def test_finder_reads_color_in_model_box_and_holds_it():
    lf = LightFinder({"center_band": [0.15, 0.85], "min_height_frac": 0.025, "opencv": {"hold_s": 2.5}})
    img = draw_light(sky(), 640, 120, "green", lit=2)
    box = (640 - 17, 120, 640 + 17, 120 + 80)
    boxes, color, fresh = lf.update(img, 0.0, [box])           # model vừa thấy cột đèn
    assert color == "green" and fresh and boxes[0][1] == "green"
    img2 = draw_light(sky(), 640, 120, "red", lit=0)            # đèn đổi màu, khung sau model không chạy
    assert lf.update(img2, 1.0, None)[1] == "red"
    assert lf.update(img2, 4.0, None)[1] is None or lf.update(img2, 4.5, None)[0] == []   # quá hold_s: bỏ khung cũ


def test_finder_disabled_only_updates_on_model_frames():
    lf = LightFinder({"center_band": [0.15, 0.85], "opencv": {"enabled": False}})
    img = draw_light(sky(), 640, 120, "red")
    assert lf.update(img, 0.0, None) == (None, None, False)
    boxes, color, fresh = lf.update(img, 0.5, [(623, 120, 657, 200)])
    assert fresh and color == "red"


def test_finder_standalone_never_says_green():
    # tự tìm nhầm đèn xanh mà đọc "có thể đi" thì nguy hiểm: chỉ vẽ lên video, không báo
    lf = LightFinder({"center_band": [0.15, 0.85], "opencv": {"persist": 1}})
    boxes, color, fresh = lf.update(draw_light(sky(), 640, 120, "green", lit=2), 0.0)
    assert boxes and boxes[0][1] == "green" and color is None and fresh


def night(w=1280, h=720):
    img = np.full((h, w, 3), 18, np.uint8)      # phố đêm: gần như tối hết
    return img


def test_finder_standalone_off_at_night_but_model_box_still_read():
    # đêm: đèn hậu, chữ neon đỏ trên nền tối trông y hệt đèn trong vỏ tối -> không tự tìm
    lf = LightFinder({"center_band": [0.15, 0.85], "min_height_frac": 0.025, "opencv": {"persist": 1}})
    img = draw_light(night(), 640, 120, "red")
    boxes, color, fresh = lf.update(img, 0.0)
    assert boxes == [] and color is None and fresh
    boxes, color, _ = lf.update(img, 0.1, [(623, 120, 657, 200)])   # model thấy cột đèn: vẫn đọc màu
    assert color == "red"
    # ban ngày lại tự tìm (độ sáng phải vượt ngưỡng + 10 mới đổi lại, tránh bật tắt liên tục)
    lf2 = LightFinder({"center_band": [0.15, 0.85], "opencv": {"persist": 1}})
    assert lf2.update(img, 0.0)[1] is None
    assert lf2.update(draw_light(sky(), 640, 120, "red"), 0.1)[1] == "red"
    assert LightFinder({"center_band": [0.15, 0.85],
                        "opencv": {"persist": 1, "night_standalone": True}}).update(img, 0.0)[1] == "red"


def test_finder_standalone_ignores_spots_on_people_and_vehicles():
    lf = LightFinder({"center_band": [0.15, 0.85], "opencv": {"persist": 1}})
    img = draw_light(sky(), 640, 120, "red")
    person = (600, 100, 700, 400)                       # model vừa thấy người đứng đúng chỗ đốm đỏ (áo đỏ)
    assert lf.update(img, 0.0, [], [person])[1] is None
    assert lf.update(img, 0.3, None, None)[1] is None   # khung sau model không chạy: vẫn nhớ người ~0,6 s
    assert lf.update(img, 1.5, None, None)[1] == "red"  # quá lâu: bỏ khung người cũ
    assert lf.update(img, 2.0, [], [(0, 500, 300, 700)])[1] == "red"   # xe ở chỗ khác: không ảnh hưởng


def test_finder_reads_lights_found_by_sign_model_and_keeps_them():
    # model biển báo VN có lớp "Red Light"/"Green Light": khung đó cũng được đọc màu, model người/xe
    # chạy sau mà không thấy cột đèn thì không được xoá khung đó
    lf = LightFinder({"center_band": [0.15, 0.85], "min_height_frac": 0.025, "opencv": {"hold_s": 2.5}})
    img = draw_light(sky(), 640, 120, "red")
    box = (623, 120, 657, 200)
    assert lf.update(img, 0.0, None, None, extra_boxes=[box])[1] == "red"
    assert lf.update(img, 0.2, [], [])[1] == "red"
    assert len(lf.update(img, 0.4, [box], [], extra_boxes=[box])[0]) == 1   # cùng cột đèn: không vẽ 2 lần
    assert lf.update(sky(), 3.5, [], [])[0] == []                          # quá hold_s: bỏ


def test_vision_moves_sign_model_light_classes_to_light_reader():
    from adas.vision import SIGN_MODEL_LIGHTS
    assert set(SIGN_MODEL_LIGHTS) == {"Green Light", "Red Light"}
