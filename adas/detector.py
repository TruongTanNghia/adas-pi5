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
