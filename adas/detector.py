"""Bọc mô hình YOLO (Ultralytics) – chạy được .pt, ONNX, NCNN, OpenVINO..."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import numpy as np

from .config import resolve_path

log = logging.getLogger(__name__)


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float
    cls_id: int
    label: str
    extra: dict = field(default_factory=dict)

    @property
    def w(self) -> float:
        return max(0.0, self.x2 - self.x1)

    @property
    def h(self) -> float:
        return max(0.0, self.y2 - self.y1)

    @property
    def cx(self) -> float:
        return 0.5 * (self.x1 + self.x2)

    def shifted(self, dx: float, dy: float) -> "Detection":
        return Detection(self.x1 + dx, self.y1 + dy, self.x2 + dx, self.y2 + dy,
                         self.conf, self.cls_id, self.label, dict(self.extra))


def resolve_model_path(path: str) -> str | None:
    """Tìm model: đường dẫn cấu hình -> bản .pt cùng tên -> tên chuẩn (Ultralytics tự tải)."""
    p = resolve_path(path)
    if p and p.exists():
        return str(p)
    if p and p.name.endswith("_ncnn_model"):
        pt = p.with_name(p.name.replace("_ncnn_model", "") + ".pt")
        if pt.exists():
            log.warning("Không thấy %s, dùng tạm %s (chậm hơn NCNN). Hãy chạy tools/export_models.py", p, pt)
            return str(pt)
    if str(path).endswith(".pt") and "/" not in str(path):
        return str(path)  # ví dụ 'yolo26n.pt' -> Ultralytics tự tải
    return None


class YoloDetector:
    def __init__(self, path: str, imgsz: int = 640, conf: float = 0.35, iou: float = 0.5,
                 classes: list[int] | None = None):
        from ultralytics import YOLO  # import muộn để unit test không cần ultralytics

        resolved = resolve_model_path(path)
        if not resolved:
            raise FileNotFoundError(f"Không tìm thấy model: {path}")
        self.path = resolved
        self.model = YOLO(resolved, task="detect")
        self.names: dict[int, str] = dict(self.model.names)
        self.imgsz, self.conf, self.iou = int(imgsz), float(conf), float(iou)
        self.classes = classes
        self.last_ms = 0.0
        log.info("Đã nạp model %s (%d lớp, imgsz=%d)", resolved, len(self.names), self.imgsz)

    def class_ids(self, labels) -> list[int]:
        wanted = set(labels)
        return [i for i, n in self.names.items() if n in wanted]

    def warmup(self, shape=(480, 640, 3)) -> None:
        self(np.zeros(shape, dtype=np.uint8))

    def __call__(self, image: np.ndarray) -> list[Detection]:
        t0 = time.perf_counter()
        res = self.model.predict(image, imgsz=self.imgsz, conf=self.conf, iou=self.iou,
                                 classes=self.classes, verbose=False)[0]
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        boxes = res.boxes
        if boxes is None or len(boxes) == 0:
            return []
        xyxy = boxes.xyxy.cpu().numpy()
        confs = boxes.conf.cpu().numpy()
        clss = boxes.cls.cpu().numpy().astype(int)
        return [
            Detection(float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(c), int(k),
                      self.names.get(int(k), str(k)))
            for b, c, k in zip(xyxy, confs, clss)
        ]


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float) -> list[int]:
    """Non-maximum suppression (numpy). boxes: [N, 4] x1y1x2y2."""
    order = scores.argsort()[::-1]
    areas = (boxes[:, 2] - boxes[:, 0]).clip(0) * (boxes[:, 3] - boxes[:, 1]).clip(0)
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = (xx2 - xx1).clip(0) * (yy2 - yy1).clip(0)
        order = rest[inter / (areas[i] + areas[rest] - inter + 1e-9) <= iou]
    return keep


def letterbox(image: np.ndarray, size: int) -> tuple[np.ndarray, float, int, int]:
    """Thu nhỏ giữ tỉ lệ + đệm xám 114 thành ảnh vuông size x size (giống Ultralytics)."""
    import cv2

    h, w = image.shape[:2]
    r = min(size / h, size / w)
    nw, nh = int(round(w * r)), int(round(h * r))
    top, left = int(round((size - nh) / 2 - 0.1)), int(round((size - nw) / 2 - 0.1))
    canvas = np.full((size, size, 3), 114, np.uint8)
    canvas[top:top + nh, left:left + nw] = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    return canvas, r, left, top


class NcnnDetector:
    """Chạy model YOLO đã xuất NCNN bằng thư viện ncnn trực tiếp – KHÔNG cần PyTorch/Ultralytics
    (dùng cho Raspberry Pi OS 32-bit). Vào: in0 = ảnh RGB 0..1 đã letterbox; ra: out0 = [4 + số lớp, N]
    (cx, cy, w, h theo pixel ảnh vào + điểm từng lớp đã sigmoid) -> lọc ngưỡng + NMS theo lớp."""

    def __init__(self, path: str, imgsz: int = 640, conf: float = 0.35, iou: float = 0.5,
                 classes: list[int] | None = None, threads: int | None = None):
        import os

        import ncnn
        import yaml

        d = resolve_path(path)
        if not d or not (d / "model.ncnn.param").exists():
            raise FileNotFoundError(f"Không tìm thấy model NCNN: {path}")
        meta_file = d / "metadata.yaml"
        meta = yaml.safe_load(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
        self.names: dict[int, str] = {int(k): str(v) for k, v in (meta.get("names") or {}).items()}
        msz = meta.get("imgsz")
        # NCNN xuất với kích thước cố định -> dùng đúng kích thước lúc export (sai size = sai toạ độ)
        self.imgsz = int(msz[0] if isinstance(msz, (list, tuple)) else msz or imgsz)
        self.end2end = bool(meta.get("end2end"))
        self.conf, self.iou, self.classes = float(conf), float(iou), classes
        self.net = ncnn.Net()
        self.net.opt.use_vulkan_compute = False
        self.net.opt.num_threads = threads or os.cpu_count() or 4
        self.net.load_param(str(d / "model.ncnn.param"))
        self.net.load_model(str(d / "model.ncnn.bin"))
        self._ncnn = ncnn
        self.path = str(d)
        self.last_ms = 0.0
        log.info("Đã nạp model %s bằng ncnn (không PyTorch) – %d lớp, imgsz=%d", d, len(self.names), self.imgsz)

    def class_ids(self, labels) -> list[int]:
        wanted = set(labels)
        return [i for i, n in self.names.items() if n in wanted]

    def warmup(self, shape=(480, 640, 3)) -> None:
        self(np.zeros(shape, dtype=np.uint8))

    def _forward(self, image: np.ndarray) -> tuple[np.ndarray, float, int, int]:
        img, r, left, top = letterbox(image, self.imgsz)
        x = np.ascontiguousarray(img[:, :, ::-1].transpose(2, 0, 1), dtype=np.float32) / 255.0
        ex = self.net.create_extractor()
        ex.input("in0", self._ncnn.Mat(x))
        _, out = ex.extract("out0")
        return np.array(out), r, left, top

    def __call__(self, image: np.ndarray) -> list[Detection]:
        t0 = time.perf_counter()
        out, r, left, top = self._forward(image)
        if self.end2end:                      # [N, 6]: x1 y1 x2 y2 conf cls (đã NMS)
            rows = out.reshape(-1, 6)
            boxes, conf, cls = rows[:, :4].copy(), rows[:, 4], rows[:, 5].astype(int)
            m = conf >= self.conf
            if self.classes is not None:
                m &= np.isin(cls, self.classes)
            boxes, conf, cls = boxes[m], conf[m], cls[m]
            keep = list(range(len(conf)))
        else:                                 # [4 + nc, N]
            pred = out.reshape(out.shape[-2], out.shape[-1])
            scores = pred[4:].T
            best = scores.argmax(1)            # như Ultralytics: lớp điểm cao nhất rồi mới lọc theo classes
            conf = scores[np.arange(len(scores)), best]
            m = conf >= self.conf
            if self.classes is not None:
                m &= np.isin(best, self.classes)
            xywh, conf, cls = pred[:4].T[m], conf[m], best[m]
            boxes = np.column_stack([xywh[:, 0] - xywh[:, 2] / 2, xywh[:, 1] - xywh[:, 3] / 2,
                                     xywh[:, 0] + xywh[:, 2] / 2, xywh[:, 1] + xywh[:, 3] / 2])
            # NMS theo từng lớp: dịch khung mỗi lớp ra xa nhau
            keep = nms(boxes + cls[:, None] * 4096.0, conf, self.iou) if len(conf) else []
        h, w = image.shape[:2]
        dets = []
        for i in keep[:300]:
            x1, y1, x2, y2 = boxes[i]
            x1, x2 = np.clip([(x1 - left) / r, (x2 - left) / r], 0, w)
            y1, y2 = np.clip([(y1 - top) / r, (y2 - top) / r], 0, h)
            k = int(cls[i])
            dets.append(Detection(float(x1), float(y1), float(x2), float(y2), float(conf[i]), k,
                                  self.names.get(k, str(k))))
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return dets


def make_detector(path: str, imgsz: int = 640, conf: float = 0.35, iou: float = 0.5):
    """Ultralytics (Pi OS 64-bit) nếu có; không có (Pi OS 32-bit) thì chạy model NCNN bằng ncnn trực tiếp."""
    try:
        import ultralytics  # noqa: F401
    except ImportError:
        return NcnnDetector(path, imgsz, conf, iou)
    return YoloDetector(path, imgsz, conf, iou)
