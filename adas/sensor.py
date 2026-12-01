"""Pi Camera: chọn chế độ cảm biến lấy TOÀN BỘ góc nhìn và tính góc nhìn (FOV) thực tế.

Vì sao cần: với khung 1280x720@30, libcamera ưu tiên chế độ cùng tỉ lệ 16:9 có kích thước gần nhất. Trên
Camera Module 2 (imx219) đó là chế độ 1920x1080 CẮT GIỮA cảm biến (góc nhìn chỉ còn ~39°x22°), trên Camera
Module 3 (imx708) là 1536x864 cắt giữa (~47°x28°). Góc hẹp làm lọt mất biển gần / biển treo cao và làm sai
khoảng cách ước lượng từ hfov/vfov (vị trí biển tự học bị lệch). Ở đây chọn chế độ binning toàn khung
(imx219: 1640x1232, imx708: 2304x1296) rồi để ISP thu nhỏ về khung xuất – góc nhìn tính lại từ vùng cảm biến
thực dùng. Module này không phụ thuộc OpenCV/picamera2 để test được trên máy tính.
"""
from __future__ import annotations

import logging
import math
import re
import subprocess
from dataclasses import dataclass

log = logging.getLogger(__name__)

# góc nhìn ngang x dọc của toàn bộ ma trận điểm ảnh (tài liệu Raspberry Pi), độ
SENSOR_FOV = {
    "ov5647": (53.5, 41.41),        # Camera Module 1
    "imx219": (62.2, 48.8),         # Camera Module 2
    "imx708": (66.0, 41.0),         # Camera Module 3
    "imx708_wide": (102.0, 67.0),   # Camera Module 3 Wide
}
DEFAULT_FOV = SENSOR_FOV["imx708"]  # khi không biết cảm biến (webcam USB, video, HQ camera...)


def sensor_key(model: str | None) -> str | None:
    """'imx708_wide_noir' -> 'imx708_wide'; cảm biến không có trong bảng -> None."""
    m = (model or "").strip().lower().replace("_noir", "")
    return m if m in SENSOR_FOV else None


@dataclass
class SensorMode:
    width: int
    height: int
    fps: float
    crop: tuple[int, int, int, int]       # (x, y, w, h) trên ma trận điểm ảnh – vùng chế độ này đọc
    bit_depth: int = 10
    packed: bool = True
    fmt: str = ""

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

    def rpicam_arg(self) -> str:
        """Giá trị cho `rpicam-vid --mode W:H:bit-depth:packing`."""
        return f"{self.width}:{self.height}:{self.bit_depth}:{'P' if self.packed else 'U'}"

    def __str__(self):
        return f"{self.width}x{self.height}@{self.fps:g} ({self.crop[2]}x{self.crop[3]} vùng cảm biến)"


_CAM_RE = re.compile(r"^\s*(\d+)\s*:\s*(\S+)\s*\[(\d+)x(\d+)")
_FMT_RE = re.compile(r"'([A-Za-z0-9_]+)'\s*:")
_MODE_RE = re.compile(r"(\d+)x(\d+)\s*\[\s*([\d.]+)\s*fps\s*-\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*/\s*(\d+)x(\d+)\s*crop")


def parse_list_cameras(text: str) -> list[dict]:
    """Đọc kết quả `rpicam-hello --list-cameras` -> [{index, model, pixel_array, modes: [SensorMode]}]."""
    cams: list[dict] = []
    cur, fmt = None, ""
    for line in text.splitlines():
        m = _CAM_RE.match(line)
        if m:
            cur = {"index": int(m[1]), "model": m[2], "pixel_array": (int(m[3]), int(m[4])), "modes": []}
            cams.append(cur)
            fmt = ""
            continue
        if cur is None:
            continue
        f = _FMT_RE.search(line)
        if f:
            fmt = f[1]
        mm = _MODE_RE.search(line)
        if mm and fmt:
            bd = re.search(r"(\d+)", fmt)               # SRGGB10_CSI2P -> 10 bit, đóng gói CSI2
            cur["modes"].append(SensorMode(int(mm[1]), int(mm[2]), float(mm[3]),
                                           (int(mm[4]), int(mm[5]), int(mm[6]), int(mm[7])),
                                           int(bd[1]) if bd else 10, fmt.upper().endswith("CSI2P"), fmt))
    return cams


def list_cameras(exe: str, timeout: float = 15.0) -> list[dict]:
    try:
        r = subprocess.run([exe, "--list-cameras"], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("Không đọc được danh sách camera (%s)", e)
        return []
    return parse_list_cameras((r.stdout or "") + "\n" + (r.stderr or ""))


def ar_crop(cw: float, ch: float, out_w: int, out_h: int) -> tuple[float, float]:
    """Vùng cảm biến thực sự dùng sau khi ISP cắt (căn giữa) cho đúng tỉ lệ khung xuất."""
    if out_w * ch > out_h * cw:          # khung xuất "dẹt" hơn vùng đọc -> cắt bớt chiều cao
        return float(cw), cw * out_h / out_w
    return ch * out_w / out_h, float(ch)


def pick_mode(modes: list[SensorMode], out_w: int, out_h: int, fps: float) -> SensorMode | None:
    """Chế độ đủ FPS cho góc nhìn rộng nhất; trong các chế độ góc nhìn như nhau lấy chế độ nhỏ nhất
    vẫn >= khung xuất (đỡ băng thông), ưu tiên nhiều bit hơn."""
    if not modes:
        return None
    ok = [m for m in modes if m.fps >= fps * 0.98] or [max(modes, key=lambda m: m.fps)]

    def view(m):
        w, h = ar_crop(m.crop[2], m.crop[3], out_w, out_h)
        return w * h

    best = max(view(m) for m in ok)
    widest = [m for m in ok if view(m) >= best * 0.97]
    big = [m for m in widest if m.width >= out_w and m.height >= out_h]
    if big:
        return min(big, key=lambda m: (m.width * m.height, -m.bit_depth))
    return max(widest, key=lambda m: (m.width * m.height, m.bit_depth))


def effective_fov(model: str | None, pixel_array, crop_wh) -> tuple[float, float] | None:
    """Góc nhìn (độ) ứng với vùng cảm biến crop_wh = (w, h) trên ma trận pixel_array (mô hình lỗ kim)."""
    key = sensor_key(model)
    if key is None or not pixel_array or not crop_wh:
        return None
    h0, v0 = SENSOR_FOV[key]
    pw, ph = pixel_array
    cw, ch = crop_wh
    h = 2 * math.degrees(math.atan(min(cw / pw, 1.0) * math.tan(math.radians(h0) / 2)))
    v = 2 * math.degrees(math.atan(min(ch / ph, 1.0) * math.tan(math.radians(v0) / 2)))
    return round(h, 1), round(v, 1)


def fov_of(cam_cfg: dict) -> tuple[float, float]:
    """(hfov, vfov) dùng để tính khoảng cách: số ghi trong config > góc dò được từ cảm biến > mặc định."""
    detected = cam_cfg.get("_fov") or DEFAULT_FOV
    out = []
    for i, key in enumerate(("hfov_deg", "vfov_deg")):
        try:
            out.append(float(cam_cfg.get(key, "auto")))
        except (TypeError, ValueError):            # "auto"
            out.append(float(detected[i]))
    return out[0], out[1]
