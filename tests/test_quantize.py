"""Lượng tử hoá INT8: đọc/ghi model NCNN không sai một byte, bản INT8 vẫn nhận đúng biển; cờ int8 trong
cấu hình chỉ đổi model khi đã có thư mục INT8; config.local.yaml của từng máy đứng trên hồ sơ loại máy."""
import json
import sys
from pathlib import Path

import pytest

from adas.config import int8_variant, load_config

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


def test_int8_variant_name():
    assert int8_variant("models/signs_512x352_ncnn_model") == "models/signs_512x352_int8_ncnn_model"
    assert int8_variant("models/yolo26n_320_ncnn_model/") == "models/yolo26n_320_int8_ncnn_model"
    assert int8_variant("models/best.pt") == "models/best.pt"


def test_local_config_and_int8_switch(tmp_path):
    base = tmp_path / "m_ncnn_model"
    q = tmp_path / "m_int8_ncnn_model"
    base.mkdir()
    (tmp_path / "config.yaml").write_text(
        f"board: pi4\nmodels:\n  signs:\n    path: {base.as_posix()}\n"
        f"profiles:\n  pi4:\n    models:\n      signs:\n        path: {base.as_posix()}\n        conf: 0.4\n",
        encoding="utf-8")
    (tmp_path / "config.local.yaml").write_text("models:\n  signs:\n    int8: true\n    conf: 0.45\n", encoding="utf-8")
    cfg = load_config(tmp_path / "config.yaml")
    assert cfg["models"]["signs"]["conf"] == 0.45            # máy này chỉnh riêng, đứng trên hồ sơ pi4
    assert cfg["models"]["signs"]["path"] == base.as_posix()  # chưa có bản INT8 -> giữ bản gốc
    q.mkdir()
    (q / "model.ncnn.param").write_text("7767517\n", encoding="utf-8")
    assert load_config(tmp_path / "config.yaml")["models"]["signs"]["path"] == int8_variant(base.as_posix())


def test_param_bin_round_trip_is_exact(tmp_path):
    import quantize_ncnn as qn
    src = ROOT / "models" / "yolo26n_320_ncnn_model"
    if not (src / "model.ncnn.bin").exists():
        pytest.skip("chưa có model")
    header, layers = qn.load_model(src)
    qn.save_model(tmp_path, header, layers)
    assert (tmp_path / "model.ncnn.bin").read_bytes() == (src / "model.ncnn.bin").read_bytes()
    assert [line.split() for line in (tmp_path / "model.ncnn.param").read_text().splitlines()] == \
           [line.split() for line in (src / "model.ncnn.param").read_text().splitlines()]


def test_int8_sign_model_still_reads_signs():
    pytest.importorskip("ncnn")
    import cv2
    import numpy as np

    from adas.detector import NcnnDetector
    from adas.sign_check import check_signs
    from adas.signs import SignCatalog
    from test_signs import camera_view

    q = ROOT / "models" / "signs_512x352_int8_ncnn_model"
    if not q.exists():
        pytest.skip("chưa có model INT8")
    assert "8=2" in (q / "model.ncnn.param").read_text()     # đúng là bản đã lượng tử hoá
    det = NcnnDetector(str(q), 512, 0.4, threads=2)
    cat = SignCatalog(ROOT / "data" / "signs_vi.yaml")
    folder = ROOT / "test_images" / "bien_bao"
    mf = json.loads((folder / "_manifest.json").read_text(encoding="utf-8"))
    ok = 0
    for m in mf[:20]:
        img = cv2.imdecode(np.fromfile(str(folder / m["file"]), np.uint8), cv2.IMREAD_COLOR)
        img = camera_view(img, [0.35, 0.0, 1.0, 0.75], 480)
        ok += any(cat.lookup(d.label).code == m["code"] for d in check_signs(det(img), img, cat))
    assert ok >= 19


def test_shipped_int8_models_keep_sensitive_layers_float():
    # đo độ nhạy: conv_1, conv_2 lượng tử hoá thì biển nhỏ đọc sai nhiều -> phải giữ số thực
    for name in ("signs_512x352_int8_ncnn_model", "yolo26n_320_int8_ncnn_model"):
        info = json.loads((ROOT / "models" / name / "quantize.json").read_text(encoding="utf-8"))
        assert {"conv_0", "conv_1", "conv_2"} <= set(info["keep_float"]), name
        param = (ROOT / "models" / name / "model.ncnn.param").read_text(encoding="utf-8")
        for line in param.splitlines():
            f = line.split()
            if len(f) > 1 and f[1] in info["keep_float"]:
                assert "8=2" not in f and "8=1" not in f, line


def test_int8_model_that_fails_falls_back_to_original(monkeypatch):
    import adas.detector as D
    made = []

    class Fake:
        def __init__(self, path):
            self.path = path

        def __call__(self, img):
            if "_int8_" in self.path:
                raise RuntimeError("ncnn không có nhân INT8")
            return []

    def fake_make(path, *a, **k):
        made.append(path)
        return Fake(path)

    monkeypatch.setattr(D, "_make_detector", fake_make)
    det = D.make_detector("models/yolo26n_320_int8_ncnn_model", 320)
    assert det.path == "models/yolo26n_320_ncnn_model"
    assert made == ["models/yolo26n_320_int8_ncnn_model", "models/yolo26n_320_ncnn_model"]
    assert D.make_detector("models/yolo26n_320_ncnn_model", 320).path == "models/yolo26n_320_ncnn_model"
