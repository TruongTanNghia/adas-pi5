"""Nguồn ảnh: Pi Camera (Picamera2 / rpicam-vid), webcam USB hoặc file video.

Mọi nguồn được bọc trong LatestFrameCamera: một luồng riêng liên tục đọc và chỉ
giữ khung mới nhất – xử lý chậm thì bỏ khung cũ, độ trễ luôn thấp (giống camera thật).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)


class FrameSource:
    name = "base"
    realtime = True

    def read(self) -> tuple[bool, np.ndarray | None, float]:
        raise NotImplementedError

    def release(self) -> None:
        pass


class Picamera2Source(FrameSource):
    name = "picamera2"

    def __init__(self, width: int, height: int, fps: int, hflip=False, vflip=False):
        from picamera2 import Picamera2  # cài bằng apt: python3-picamera2
        from libcamera import Transform

        self.cam = Picamera2()
        cfg = self.cam.create_video_configuration(
            main={"size": (width, height), "format": "RGB888"},  # RGB888 = thứ tự BGR, hợp OpenCV
            transform=Transform(hflip=int(hflip), vflip=int(vflip)),
            controls={"FrameRate": float(fps)},
            buffer_count=4,
        )
        self.cam.configure(cfg)
        self.cam.start()
        try:  # Camera Module 3: lấy nét liên tục
            from libcamera import controls
            self.cam.set_controls({"AfMode": controls.AfModeEnum.Continuous})
        except Exception:
            pass

    def read(self):
        frame = self.cam.capture_array("main")
        return True, frame, time.monotonic()

    def release(self):
        try:
            self.cam.stop()
            self.cam.close()
        except Exception:
            pass


class RpicamSource(FrameSource):
    """Đọc khung YUV420 thô từ `rpicam-vid` qua stdout – không phụ thuộc phiên bản Python.

    Dùng khi venv không import được picamera2. Nên chọn width là bội số của 64.
    """
    name = "rpicam"

    def __init__(self, width: int, height: int, fps: int, hflip=False, vflip=False):
        exe = shutil.which("rpicam-vid") or shutil.which("libcamera-vid")
        if not exe:
            raise RuntimeError("Không tìm thấy rpicam-vid")
        self.w, self.h = width, height
        self.frame_bytes = width * height * 3 // 2
        cmd = [exe, "-t", "0", "-n", "--codec", "yuv420", "--width", str(width), "--height", str(height),
               "--framerate", str(fps), "-o", "-"]
        if hflip:
            cmd.append("--hflip")
        if vflip:
            cmd.append("--vflip")
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     bufsize=self.frame_bytes * 2)

    def read(self):
        buf = self.proc.stdout.read(self.frame_bytes)
        if not buf or len(buf) < self.frame_bytes:
            return False, None, time.monotonic()
        yuv = np.frombuffer(buf, dtype=np.uint8).reshape(self.h * 3 // 2, self.w)
        return True, cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_I420), time.monotonic()

    def release(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2)
        except Exception:
            pass


class OpenCVSource(FrameSource):
    """Webcam USB (chỉ số) hoặc file video."""

    def __init__(self, source, width: int, height: int, fps: int, realtime=True, loop=True,
                 hflip=False, vflip=False):
        self.is_file = isinstance(source, str) and Path(source).exists()
        self.name = "file" if self.is_file else "usb"
        self.src = source
        self.cap = cv2.VideoCapture(source) if self.is_file else cv2.VideoCapture(int(source), cv2.CAP_V4L2)
        if not self.cap.isOpened():
            raise RuntimeError(f"Không mở được nguồn video: {source}")
        if not self.is_file:
            self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            self.cap.set(cv2.CAP_PROP_FPS, fps)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.realtime = realtime or not self.is_file
        self.loop = loop
        self.flip = (-1 if hflip and vflip else 1 if hflip else 0 if vflip else None)
        self.file_fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.frame_idx = 0
        self.t_start = time.monotonic()

    def read(self):
        ok, frame = self.cap.read()
        if not ok and self.is_file and self.loop:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self.frame_idx = 0
            self.t_start = time.monotonic()
            ok, frame = self.cap.read()
        if not ok:
            return False, None, time.monotonic()
        if self.flip is not None:
            frame = cv2.flip(frame, self.flip)
        if self.is_file:
            video_t = self.frame_idx / self.file_fps
            self.frame_idx += 1
            if self.realtime:  # phát đúng tốc độ thật
                delay = self.t_start + video_t - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                return True, frame, time.monotonic()
            return True, frame, video_t
        return True, frame, time.monotonic()

    def release(self):
        self.cap.release()


def open_source(cam_cfg: dict, override: str | None = None) -> FrameSource:
    src = str(override or cam_cfg.get("source", "auto"))
    w, h, fps = int(cam_cfg["width"]), int(cam_cfg["height"]), int(cam_cfg["fps"])
    hf, vf = bool(cam_cfg.get("hflip")), bool(cam_cfg.get("vflip"))

    if src not in ("auto", "picamera2", "rpicam", "usb"):
        if src.isdigit():
            return OpenCVSource(int(src), w, h, fps, hflip=hf, vflip=vf)
        return OpenCVSource(src, w, h, fps, realtime=cam_cfg.get("file_realtime", True),
                            loop=cam_cfg.get("loop_file", True), hflip=hf, vflip=vf)
    order = ["picamera2", "rpicam", "usb"] if src == "auto" else [src]
    errors = []
    for kind in order:
        try:
            if kind == "picamera2":
                s = Picamera2Source(w, h, fps, hf, vf)
            elif kind == "rpicam":
                s = RpicamSource(w, h, fps, hf, vf)
                ok, _, _ = s.read()
                if not ok:
                    s.release()
                    raise RuntimeError("rpicam-vid không trả khung hình")
            else:
                s = OpenCVSource(int(cam_cfg.get("device", 0)), w, h, fps, hflip=hf, vflip=vf)
            log.info("Camera: %s %dx%d@%d", kind, w, h, fps)
            return s
        except Exception as e:  # thử nguồn tiếp theo
            errors.append(f"{kind}: {e}")
    raise RuntimeError("Không mở được camera nào -> " + " | ".join(errors))


class LatestFrameCamera:
    """Luồng đọc nền, chỉ giữ khung mới nhất."""

    def __init__(self, source: FrameSource):
        self.source = source
        self.name = source.name
        self._lock = threading.Condition()
        self._frame = None
        self._ts = 0.0
        self._seq = 0
        self._running = True
        self._eof = False
        self.fps = 0.0
        self._thread = threading.Thread(target=self._loop, name="camera", daemon=True)
        self._thread.start()

    def _loop(self):
        t_last, n = time.monotonic(), 0
        fails = 0
        while self._running:
            ok, frame, ts = self.source.read()
            if not ok:
                fails += 1
                if fails > 50:
                    self._eof = True
                    with self._lock:
                        self._lock.notify_all()
                    log.error("Mất tín hiệu camera")
                    time.sleep(1.0)
                    fails = 0
                time.sleep(0.02)
                continue
            fails = 0
            with self._lock:
                self._frame, self._ts = frame, ts
                self._seq += 1
                self._lock.notify_all()
            n += 1
            now = time.monotonic()
            if now - t_last >= 1.0:
                self.fps, t_last, n = n / (now - t_last), now, 0
            if not self.source.realtime:
                # file xử lý offline: chờ bên tiêu thụ lấy khung rồi mới đọc tiếp
                with self._lock:
                    while self._running and self._frame is not None:
                        self._lock.wait(0.5)

    def read(self, last_seq: int = -1, timeout: float = 1.0):
        """Chờ khung mới hơn last_seq. Trả về (seq, frame, ts) hoặc (last_seq, None, 0)."""
        with self._lock:
            end = time.monotonic() + timeout
            while self._running and (self._seq == last_seq or self._frame is None):
                rem = end - time.monotonic()
                if rem <= 0:
                    return last_seq, None, 0.0
                self._lock.wait(rem)
            frame, ts, seq = self._frame, self._ts, self._seq
            if not self.source.realtime:
                self._frame = None
                self._lock.notify_all()
            return seq, frame, ts

    def stop(self):
        self._running = False
        with self._lock:
            self._lock.notify_all()
        self._thread.join(timeout=2)
        self.source.release()
