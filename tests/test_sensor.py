"""Test chọn chế độ cảm biến toàn khung & tính góc nhìn (kết quả rpicam-hello thật từ Pi 4 + Camera Module 2)."""
import pytest

from adas.sensor import ar_crop, effective_fov, fov_of, parse_list_cameras, pick_mode, sensor_key

IMX219 = """Available cameras
-----------------
0 : imx219 [3280x2464 10-bit RGGB] (/base/soc/i2c0mux/i2c@1/imx219@10)
    Modes: 'SRGGB10_CSI2P' : 640x480 [200.16 fps - (1000, 752)/1280x960 crop]
                             1640x1232 [81.07 fps - (0, 0)/3280x2464 crop]
                             1920x1080 [47.57 fps - (680, 692)/1920x1080 crop]
                             3280x2464 [21.19 fps - (0, 0)/3280x2464 crop]
           'SRGGB8' : 640x480 [200.16 fps - (1000, 752)/1280x960 crop]
                      1640x1232 [81.07 fps - (0, 0)/3280x2464 crop]
                      1920x1080 [47.57 fps - (680, 692)/1920x1080 crop]
                      3280x2464 [21.19 fps - (0, 0)/3280x2464 crop]
"""

IMX708_WIDE = """Available cameras
-----------------
0 : imx708_wide_noir [4608x2592 10-bit RGGB] (/base/axi/pcie@120000/rp1/i2c@88000/imx708@1a)
    Modes: 'SRGGB10_CSI2P' : 1536x864 [120.13 fps - (768, 432)/3072x1728 crop]
                             2304x1296 [56.03 fps - (0, 0)/4608x2592 crop]
                             4608x2592 [14.35 fps - (0, 0)/4608x2592 crop]
"""


def test_parse_list_cameras():
    cams = parse_list_cameras(IMX219)
    assert len(cams) == 1
    c = cams[0]
    assert c["model"] == "imx219" and c["pixel_array"] == (3280, 2464) and len(c["modes"]) == 8
    m = c["modes"][2]
    assert (m.width, m.height, m.fps, m.crop, m.bit_depth, m.packed) == (1920, 1080, 47.57, (680, 692, 1920, 1080),
                                                                       10, True)
    assert c["modes"][5].bit_depth == 8 and not c["modes"][5].packed
    assert parse_list_cameras("No cameras available!") == []


def test_pick_full_fov_mode_imx219():
    modes = parse_list_cameras(IMX219)[0]["modes"]
    m = pick_mode(modes, 1280, 720, 30)
    # 1640x1232 = binning toàn khung (không phải 1920x1080 cắt giữa mà libcamera tự chọn); 3280x2464 không đủ 30 FPS
    assert m.size == (1640, 1232) and m.bit_depth == 10 and m.rpicam_arg() == "1640:1232:10:P"
    assert pick_mode(modes, 640, 480, 120).size == (640, 480)      # cần 120 FPS -> chỉ còn chế độ 640x480
    assert pick_mode([], 1280, 720, 30) is None


def test_pick_full_fov_mode_imx708():
    c = parse_list_cameras(IMX708_WIDE)[0]
    assert sensor_key(c["model"]) == "imx708_wide"
    assert pick_mode(c["modes"], 1280, 720, 30).size == (2304, 1296)   # 1536x864 là chế độ cắt 3072x1728
    assert pick_mode(c["modes"], 1280, 720, 100).size == (1536, 864)


def test_effective_fov():
    # Module 2 chế độ toàn khung, khung 16:9: đủ 62.2° ngang, dọc bị cắt còn ~37.5°
    crop = ar_crop(3280, 2464, 1280, 720)
    assert crop == (3280.0, 1845.0)
    assert effective_fov("imx219", (3280, 2464), crop) == (62.2, 37.5)
    # chế độ 1920x1080 cắt giữa (mặc định libcamera trước đây): góc hẹp gần một nửa
    h, v = effective_fov("imx219", (3280, 2464), (1920, 1080))
    assert h == pytest.approx(38.9, abs=0.2) and v == pytest.approx(22.5, abs=0.2)
    assert effective_fov("imx708", (4608, 2592), (4608, 2592)) == (66.0, 41.0)
    assert effective_fov("imx477", (4056, 3040), (4056, 2282)) is None     # HQ camera: ống kính rời -> không biết
    assert ar_crop(1000, 1000, 640, 1280) == (500.0, 1000.0)                 # khung dọc -> cắt chiều ngang


def test_fov_of_precedence():
    assert fov_of({"hfov_deg": "auto", "vfov_deg": "auto"}) == (66.0, 41.0)           # chưa dò -> mặc định
    assert fov_of({"hfov_deg": "auto", "vfov_deg": "auto", "_fov": (62.2, 37.5)}) == (62.2, 37.5)
    assert fov_of({"hfov_deg": 70, "vfov_deg": "auto", "_fov": (62.2, 37.5)}) == (70.0, 37.5)  # số trong config thắng
    assert fov_of({}) == (66.0, 41.0)
