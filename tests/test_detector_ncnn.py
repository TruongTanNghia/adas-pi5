"""NcnnDetector: chạy model NCNN bằng ncnn trực tiếp (Pi OS 32-bit, không PyTorch) – khớp Ultralytics."""
import sys
from pathlib import Path

import numpy as np
import pytest

from adas.config import ROOT
from adas.detector import NcnnDetector, make_detector, nms

MODEL = "models/yolo26n_320_ncnn_model"


def test_nms_keeps_best_and_separates_far_boxes():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 10, 10], [50, 50, 60, 60]], float)
    scores = np.array([0.9, 0.8, 0.7])
    assert nms(boxes, scores, 0.5) == [0, 2]
    assert nms(boxes, scores, 0.95) == [0, 1, 2]


def test_letterbox_geometry():
    pytest.importorskip("cv2")
    from adas.detector import letterbox

    img, r, left, top = letterbox(np.zeros((720, 1280, 3), np.uint8), 320)
    assert img.shape == (320, 320, 3) and r == 0.25 and (left, top) == (0, 70)
    assert img[0, 0, 0] == 114 and img[100, 100, 0] == 0          # đệm xám 114, ảnh ở giữa


def _bus():
    pytest.importorskip("ncnn")
    cv2 = pytest.importorskip("cv2")
    try:
        import ultralytics
    except ImportError:
        pytest.skip("không có ảnh mẫu bus.jpg của ultralytics")
    img = cv2.imread(str(Path(ultralytics.__file__).parent / "assets" / "bus.jpg"))
    if img is None:
        pytest.skip("không đọc được bus.jpg")
    return img


def test_ncnn_detector_finds_bus_and_people():
    img = _bus()
    det = NcnnDetector(MODEL, imgsz=640, conf=0.35)
    assert det.imgsz == 320                                     # lấy theo kích thước lúc export, bỏ qua imgsz sai
    assert len(det.names) == 80 and det.names[0] == "person"
    found = det(img)
    labels = [d.label for d in found]
    assert "bus" in labels and labels.count("person") >= 3
    h, w = img.shape[:2]
    assert all(0 <= d.x1 < d.x2 <= w and 0 <= d.y1 < d.y2 <= h for d in found)
    det.classes = det.class_ids(["bus"])
    assert {d.label for d in det(img)} == {"bus"}


def test_make_detector_uses_ncnn_without_ultralytics(monkeypatch):
    pytest.importorskip("ncnn")
    monkeypatch.setitem(sys.modules, "ultralytics", None)        # như Pi OS 32-bit
    det = make_detector(MODEL, 320, 0.35, separate_process=False)   # tiến trình riêng: test_lag_fixes.py
    assert isinstance(det, NcnnDetector) and det.warmup() is None
    with pytest.raises(FileNotFoundError):
        NcnnDetector("models/khong_co_ncnn_model")
    assert (ROOT / MODEL / "metadata.yaml").exists()
