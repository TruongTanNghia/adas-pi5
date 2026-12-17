"""Bọc mô hình YOLO (Ultralytics) – chạy được .pt, ONNX, NCNN, OpenVINO..."""
from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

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


def exported_size(path: str) -> list[int] | None:
    """Model NCNN có cỡ ảnh vào cố định [cao, rộng], ghi trong metadata.yaml. Đưa ảnh cỡ khác (kể cả ảnh vuông
    vào model chữ nhật) thì toạ độ và cả loại biển đều sai, nên phải dùng đúng cỡ này."""
    import yaml

    meta = Path(path) / "metadata.yaml"
    if not meta.is_file():
        return None
    size = (yaml.safe_load(meta.read_text(encoding="utf-8")) or {}).get("imgsz")
    return list(hw(size)) if size else None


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
        self.imgsz, self.conf, self.iou = exported_size(resolved) or int(imgsz), float(conf), float(iou)
        self.classes = classes
        self.last_ms = 0.0
        log.info("Đã nạp model %s (%d lớp, imgsz=%s)", resolved, len(self.names), self.imgsz)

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


def hw(size) -> tuple[int, int]:
    """Cỡ ảnh vào của model: 416 hoặc [cao, rộng] -> (cao, rộng)."""
    if isinstance(size, (list, tuple)):
        return int(size[0]), int(size[-1])
    return int(size), int(size)


def letterbox(image: np.ndarray, size) -> tuple[np.ndarray, float, int, int]:
    """Thu nhỏ giữ tỉ lệ + đệm xám 114 thành ảnh đúng cỡ model (giống Ultralytics). size: số hoặc (cao, rộng)."""
    import cv2

    h, w = image.shape[:2]
    H, W = hw(size)
    r = min(H / h, W / w)
    nw, nh = int(round(w * r)), int(round(h * r))
    top, left = int(round((H - nh) / 2 - 0.1)), int(round((W - nw) / 2 - 0.1))
    canvas = np.full((H, W, 3), 114, np.uint8)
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
        mh, mw = hw(msz or imgsz)
        self.imgsz = mh if mh == mw else (mh, mw)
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
        log.info("Đã nạp model %s bằng ncnn (không PyTorch) – %d lớp, ảnh vào %dx%d",
                 d, len(self.names), mw, mh)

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


def ncnn_threads(setting=None) -> int:
    """Số luồng CPU cho ncnn. "auto": chừa 1 lõi cho giao diện, âm thanh, trình duyệt (Pi 4 có 4 lõi -> 3);
    ncnn dùng hết 4 lõi thì chỉ cần trình duyệt chiếm 1 lõi là cả lần suy luận phải chờ."""
    import os

    if setting not in (None, "", "auto", 0):
        return max(1, int(setting))
    n = os.cpu_count() or 4
    return n - 1 if n >= 4 else n


def _ncnn_worker(conn, threads):
    """Tiến trình con: giữ các model NCNN, nhận (khoá model, ảnh, lớp cần lấy) -> trả danh sách Detection."""
    import signal

    signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl+C dành cho tiến trình chính; con tự thoát khi ống đóng
    models: dict = {}
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError, KeyboardInterrupt):
            return
        if msg is None:
            return
        try:
            if msg[0] == "load":
                _, key, path, imgsz, conf, iou = msg
                if key not in models:
                    models[key] = NcnnDetector(path, imgsz, conf, iou, threads=threads)
                d = models[key]
                conn.send((True, {"names": d.names, "imgsz": d.imgsz, "path": d.path}))
            else:
                _, key, image, classes = msg
                d = models[key]
                d.classes = classes
                conn.send((True, (d(image), d.last_ms)))
        except Exception as e:
            conn.send((False, f"{type(e).__name__}: {e}"))


class NcnnProcess:
    """Một tiến trình con chạy ncnn cho mọi model.

    Bản Python của ncnn giữ GIL suốt lúc suy luận (Pi 4: 0,34 s model đối tượng, 1,05 s model biển báo),
    nên khi chạy chung tiến trình thì máy chủ web, giọng nói, GPS, camera đều đứng hình theo từng nhịp:
    giao diện giật, câu nói chờ quá hạn bị bỏ. Chạy ở tiến trình riêng thì tiến trình chính luôn rảnh."""

    _shared = None
    _shared_lock = threading.Lock()

    def __init__(self, threads: int, start_method: str | None = None):
        import multiprocessing as mp

        if start_method is None:   # forkserver: tiến trình sạch, không kế thừa luồng/khoá của OpenCV, camera…
            start_method = "forkserver" if "forkserver" in mp.get_all_start_methods() else "spawn"
        ctx = mp.get_context(start_method)
        self._conn, child = ctx.Pipe()
        self._proc = ctx.Process(target=_ncnn_worker, args=(child, threads), name="ncnn", daemon=True)
        self._proc.start()
        child.close()
        self._lock = threading.Lock()
        self.threads = threads

    @classmethod
    def shared(cls, threads: int) -> "NcnnProcess":
        """Dùng chung một tiến trình (camera mở lại nhiều lần cũng không sinh thêm tiến trình)."""
        with cls._shared_lock:
            if cls._shared is None or not cls._shared.alive():
                cls._shared = cls(threads)
            return cls._shared

    def alive(self) -> bool:
        return self._proc.is_alive()

    def call(self, *msg):
        with self._lock:
            if not self._proc.is_alive():
                raise RuntimeError("tiến trình ncnn đã dừng")
            self._conn.send(msg)
            while not self._conn.poll(0.5):      # tiến trình con chết giữa chừng -> báo lỗi, không treo
                if not self._proc.is_alive():
                    raise RuntimeError(f"tiến trình ncnn đã dừng (mã {self._proc.exitcode})")
            ok, res = self._conn.recv()
        if not ok:
            raise RuntimeError(res)
        return res

    def close(self):
        try:
            with self._lock:
                self._conn.send(None)
        except Exception:
            pass
        self._proc.join(timeout=2)
        if self._proc.is_alive():
            self._proc.terminate()


class ProcessNcnnDetector:
    """Giống NcnnDetector nhưng suy luận ở tiến trình NcnnProcess."""

    def __init__(self, path: str, imgsz: int = 640, conf: float = 0.35, iou: float = 0.5,
                 classes: list[int] | None = None, worker: NcnnProcess | None = None, threads=None):
        d = resolve_path(path)
        if not d or not (d / "model.ncnn.param").exists():
            raise FileNotFoundError(f"Không tìm thấy model NCNN: {path}")
        self.worker = worker or NcnnProcess.shared(ncnn_threads(threads))
        self._key = f"{d}|{imgsz}|{conf}|{iou}"
        self._load = ("load", self._key, str(d), imgsz, conf, iou)
        info = self.worker.call(*self._load)
        self.names: dict[int, str] = info["names"]
        self.imgsz, self.path = info["imgsz"], info["path"]
        self.conf, self.iou, self.classes = float(conf), float(iou), classes
        self.last_ms = 0.0
        log.info("Model %s chạy ở tiến trình riêng (ncnn, %d luồng) – giao diện, giọng nói không bị chặn",
                 Path(self.path).name, self.worker.threads)

    def class_ids(self, labels) -> list[int]:
        wanted = set(labels)
        return [i for i, n in self.names.items() if n in wanted]

    def warmup(self, shape=(480, 640, 3)) -> None:
        self(np.zeros(shape, dtype=np.uint8))

    def __call__(self, image: np.ndarray) -> list[Detection]:
        import cv2

        h, w = image.shape[:2]
        mh, mw = hw(self.imgsz)
        s = min(mh / h, mw / w)
        if s < 0.9:      # thu trước đúng như letterbox (cùng cỡ, cùng nội suy) -> ít dữ liệu qua ống: 2,7 MB -> ~0,2 MB
            image = cv2.resize(image, (int(round(w * s)), int(round(h * s))), interpolation=cv2.INTER_LINEAR)
        msg = ("run", self._key, np.ascontiguousarray(image), self.classes)
        try:
            dets, self.last_ms = self.worker.call(*msg)
        except RuntimeError:
            if self.worker.alive():
                raise
            log.warning("Tiến trình ncnn dừng bất ngờ (mã %s) – khởi động lại", self.worker._proc.exitcode)
            self.worker = NcnnProcess.shared(self.worker.threads)
            self.worker.call(*self._load)
            dets, self.last_ms = self.worker.call(*msg)
        if s < 0.9:
            dets = [Detection(min(d.x1 / s, w), min(d.y1 / s, h), min(d.x2 / s, w), min(d.y2 / s, h),
                              d.conf, d.cls_id, d.label, d.extra) for d in dets]
        return dets


def make_detector(path: str, imgsz: int = 640, conf: float = 0.35, iou: float = 0.5,
                  threads=None, separate_process=None):
    """Như _make_detector; bản INT8 (<tên>_int8_ncnn_model) nạp hoặc chạy thử lỗi thì tự dùng bản gốc."""
    if not str(path).rstrip("/\\").endswith("_int8_ncnn_model"):
        return _make_detector(path, imgsz, conf, iou, threads, separate_process)
    fallback = str(path).rstrip("/\\")[:-len("_int8_ncnn_model")] + "_ncnn_model"
    det = None
    try:
        det = _make_detector(path, imgsz, conf, iou, threads, separate_process)
        det(np.zeros((360, 640, 3), np.uint8))           # chạy thử 1 lần: ncnn cũ không có nhân INT8 thì lỗi ở đây
        log.info("Dùng model INT8: %s", path)
        return det
    except Exception as e:
        log.warning("Model INT8 %s lỗi (%s) – dùng bản gốc %s", path, e, fallback)
        close = getattr(det, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        return _make_detector(fallback, imgsz, conf, iou, threads, separate_process)


def _make_detector(path: str, imgsz: int = 640, conf: float = 0.35, iou: float = 0.5,
                   threads=None, separate_process=None):
    """Ultralytics (Pi OS 64-bit) nếu có; không có (Pi OS 32-bit) thì chạy model NCNN bằng ncnn trực tiếp,
    mặc định ở tiến trình riêng trên Linux (separate_process: auto | true | false)."""
    try:
        import ultralytics  # noqa: F401
    except ImportError:
        if separate_process in (None, "auto"):
            separate_process = sys.platform.startswith("linux")
        if separate_process:
            try:
                return ProcessNcnnDetector(path, imgsz, conf, iou, threads=threads)
            except FileNotFoundError:
                raise
            except Exception as e:
                log.warning("Không chạy được ncnn ở tiến trình riêng (%s) – chạy chung tiến trình", e)
        return NcnnDetector(path, imgsz, conf, iou, threads=ncnn_threads(threads))
    return YoloDetector(path, imgsz, conf, iou)
