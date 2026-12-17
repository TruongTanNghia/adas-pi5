"""Model biển báo kèm sẵn (82 lớp): mọi tên lớp phải ánh xạ đúng sang mã QCVN và loại điểm CSDL."""
import pytest
import yaml

from adas.config import ROOT, load_config, resolve_path
from adas.road_alerts import sign_to_point
from adas.signs import SignCatalog

META = ROOT / "models/signs_ncnn_model/metadata.yaml"


@pytest.fixture(scope="module")
def names():
    return yaml.safe_load(META.read_text(encoding="utf-8"))["names"]


@pytest.fixture(scope="module")
def cat():
    return SignCatalog(resolve_path("data/signs_vi.yaml"))


def test_every_class_maps_to_a_known_sign(names, cat):
    assert len(names) == 82
    unknown = [n for n in names.values() if cat.lookup(n).type == "unknown"]
    assert sorted(unknown) == ["Green Light", "Red Light"]        # trạng thái đèn, không phải biển


@pytest.mark.parametrize("label, code, typ, point", [
    ("Speed limit 60km/h", "P.127", "speed_limit", ("speed_limit", "P.127", 60)),
    ("Speed limit 120km/h", "P.127", "speed_limit", ("speed_limit", "P.127", 120)),
    ("End of 50km/h speed limit", "DP.127", "end_limit", ("speed_end", "DP.127", None)),   # HẾT hạn chế, không phải 50
    ("End of all prohibition", "DP.135", "end_limit", ("speed_end", "DP.135", None)),
    ("Speed Bump", "W.221b", "warning", ("warning", "W.221b", None)),                     # không phải biển tốc độ
    ("Residential area", "R.420", "info", ("residential_start", "R.420", None)),
    ("sparsely populated area", "R.421", "info", ("residential_end", "R.421", None)),
    ("Road with Surveillance Camera", "CAM.GS", "info", ("traffic_camera", "CAM.GS", None)),
    ("Accident area", "W.244", "warning", ("black_spot", "W.244", None)),
    ("U-Turn Area", "I.409", "info", None),                                                # chỗ quay xe, không phải cấm
    ("Bus Stop", "I.434a", "info", None),                                                  # không phải "Dừng lại"
    ("Stop", "R.122", "mandatory", ("mandatory", "R.122", None)),
    ("No Entry", "P.102", "prohibitory", ("prohibitory", "P.102", None)),
])
def test_important_classes(cat, label, code, typ, point):
    info = cat.lookup(label)
    assert (info.code, info.type) == (code, typ)
    assert sign_to_point(info) == point


def test_info_signs_are_quiet_and_camera_sign_speaks(cat):
    assert cat.lookup("Hospital").speech() == "" and cat.lookup("Parking").speech() == ""
    assert "camera giám sát" in cat.lookup("Road with Surveillance Camera").speech()
    assert cat.lookup("Speed limit 40km/h").speech() == "Tốc độ tối đa bốn mươi ki lô mét trên giờ"


def test_models_bundled_and_pi4_uses_rect_model(tmp_path):
    for d, size in [("signs_ncnn_model", [640, 640]), ("signs_512x352_ncnn_model", [352, 512])]:
        meta = yaml.safe_load((ROOT / "models" / d / "metadata.yaml").read_text(encoding="utf-8"))
        assert meta["imgsz"] == size and len(meta["names"]) == 82
        assert (ROOT / "models" / d / "model.ncnn.bin").stat().st_size > 10_000_000
        assert (ROOT / "models" / d / "MODEL_CARD.md").exists()
    cfg = tmp_path / "c.yaml"
    cfg.write_text("board: pi4\n", encoding="utf-8")
    s = load_config(cfg)["models"]["signs"]
    assert s["path"] == "models/signs_512x352_int8_ncnn_model" and s["imgsz"] == 512


def test_ncnn_loads_sign_model():
    pytest.importorskip("ncnn")
    pytest.importorskip("cv2")
    import numpy as np

    from adas.detector import NcnnDetector

    det = NcnnDetector("models/signs_512x352_ncnn_model", conf=0.5)
    assert det.imgsz == (352, 512) and det.names[2] == "Speed limit 40km/h"
    assert det(np.zeros((540, 832, 3), np.uint8)) == []


def test_sample_images_recognised_by_pi4_model(cat):
    """Bộ ảnh test_images/bien_bao (đưa khách thử trước camera) phải được model Pi 4 nhận đúng."""
    import json
    import sys

    pytest.importorskip("ncnn")
    sys.path.insert(0, str(ROOT / "tools"))
    from test_signs import camera_view, read_image

    from adas.detector import NcnnDetector
    from adas.sign_check import check_signs

    folder = ROOT / "test_images" / "bien_bao"
    manifest = json.loads((folder / "_manifest.json").read_text(encoding="utf-8"))
    det = NcnnDetector("models/signs_512x352_ncnn_model", conf=0.5, threads=2)
    roi = load_config(None)["models"]["signs"]["roi"]
    miss = []
    for m in manifest:
        view = camera_view(read_image(folder / m["file"]), roi)
        found = {(i.code, i.value) for i in (cat.lookup(d.label) for d in check_signs(det(view), view, cat))}
        if found != {(m["code"], m.get("value"))}:          # đúng biển và không kèm biển nào khác
            miss.append((m["file"], found))
    assert len(manifest) >= 70 and not miss


def test_low_speed_limit_needs_high_confidence(cat):
    """Biển 10/20 km/h (hay bị nhận nhầm từ biển cấm rẽ) chỉ được xác nhận khi model rất chắc."""
    from adas.detector import Detection
    from adas.signs import SignTracker

    def run(label, conf):
        tr = SignTracker(cat, confirm_hits=2, confirm_window=3)
        out = []
        for i in range(3):
            out += tr.update([Detection(10, 10, 60, 60, conf, 0, label)], ts=float(i))
        return [(s.code, s.value) for s in out]

    assert run("Speed limit 10km/h", 0.7) == []
    assert run("Speed limit 10km/h", 0.9) == [("P.127", 10)]
    assert run("Speed limit 20km/h", 0.75) == []
    assert run("Speed limit 60km/h", 0.6) == [("P.127", 60)]          # biển thường giữ ngưỡng cũ


def test_rect_model_same_boxes_with_ultralytics_and_ncnn():
    """Pi 64-bit (Ultralytics) và Pi 32-bit (ncnn) phải cho cùng kết quả với model ảnh vào chữ nhật."""
    pytest.importorskip("ncnn")
    pytest.importorskip("ultralytics")
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    from test_signs import camera_view, read_image

    from adas.detector import NcnnDetector, YoloDetector

    n = NcnnDetector("models/signs_512x352_ncnn_model", conf=0.5)
    u = YoloDetector("models/signs_512x352_ncnn_model", imgsz=512, conf=0.5)       # imgsz trong cấu hình là 512
    assert u.imgsz == [352, 512]
    for name in ("06_P127_50", "21_P130", "23_P131a", "39_R122", "51_W225"):
        img = camera_view(read_image(ROOT / f"test_images/bien_bao/{name}.jpg"), [0.35, 0, 1, 0.75])
        a, b = n(img), u(img)
        assert len(a) == len(b) == 1 and a[0].label == b[0].label, name
        assert max(abs(getattr(a[0], k) - getattr(b[0], k)) for k in ("x1", "y1", "x2", "y2")) < 3
