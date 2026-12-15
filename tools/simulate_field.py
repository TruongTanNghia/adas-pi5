"""Mô phỏng chuyến chạy thử trên xe qua toàn bộ luồng nhận biển thật (model NCNN, soát lại, so mẫu, xác nhận).

    python tools/simulate_field.py                       # 77 ảnh mẫu, 40 và 60 km/h, tốc độ Pi 4 của khách
    python tools/simulate_field.py --speeds 40 --obj-ms 335 --sign-ms 1300

Camera ảo: xe chạy thẳng lại gần từng biển (cạnh 0,7 m, cách tim camera 3,5 m sang phải, cao hơn 2,2 m) từ 45 m
cho tới khi biển ra khỏi khung hình. Ảnh dựng theo mô hình lỗ kim với góc nhìn của Camera Module v2 toàn khung
(62,2° x 37,5°, khung 1280x720). Model chạy trên máy này nhưng mỗi lần được kéo dài cho bằng thời gian đo trên Pi 4
(mặc định: người/đèn 699 ms, biển 2123 ms – số trên giao diện Pi của khách).

Ghi lại cho từng biển: có được đọc không, đọc đúng không, còn cách bao nhiêu mét, vị trí biển tự học lệch bao
nhiêu mét so với vị trí thật (chưa tính sai số GPS). Biển đọc ra mà không phải biển đang đi tới = báo sai.

Giới hạn: nền là ảnh dựng (bầu trời, mặt đường), biển cắt từ ảnh mẫu; 77 ảnh mẫu là ảnh đã chọn (ảnh nào cũng
nhận đúng khi đứng yên), nên tỉ lệ nhận đúng ở đây là cận trên so với đường thật.
"""
import argparse
import json
import math
import statistics
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import adas.vision as V  # noqa: E402
from adas.config import load_config  # noqa: E402
from adas.detector import make_detector  # noqa: E402
from adas.geo import haversine_m  # noqa: E402
from adas.road_alerts import estimate_sign_position, position_at_capture  # noqa: E402
from adas.signs import SignCatalog  # noqa: E402
from adas.state import SharedState  # noqa: E402
from tools.test_signs import read_image  # noqa: E402

W, H = 1280, 720
HFOV, VFOV = 62.2, 37.5
FX = (W / 2) / math.tan(math.radians(HFOV) / 2)
FY = (H / 2) / math.tan(math.radians(VFOV) / 2)
SIGN_M, RIGHT_M, UP_M = 0.7, 3.5, 2.2
START_M, GAP_S = 45.0, 2.0
LAT0, LON0 = 10.77, 106.70                          # xe chạy thẳng hướng Bắc
M_PER_DEG = 111_320.0


def background() -> np.ndarray:
    img = np.zeros((H, W, 3), np.uint8)
    for y in range(H):
        img[y] = (200 - y // 6, 170 - y // 8, 140 - y // 10) if y < 330 else (95, 95, 95)
    cv2.line(img, (640, 330), (300, H), (230, 230, 230), 6)
    cv2.line(img, (700, 330), (1150, H), (230, 230, 230), 6)
    noise = np.random.default_rng(0).normal(0, 6, img.shape)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


def sign_patches(folder: Path, det, cat) -> list:
    """(tên tệp, mã, giá trị, ảnh biển cắt sát kèm 10% lề) – khung biển lấy từ model chạy trên ảnh gốc."""
    mf = json.loads((folder / "_manifest.json").read_text(encoding="utf-8"))
    out = []
    for m in mf:
        img = read_image(folder / m["file"])
        boxes = [d for d in det(img) if cat.lookup(d.label).code == m["code"]]
        if not boxes:
            continue
        d = max(boxes, key=lambda d: d.conf)
        mx, my = 0.1 * (d.x2 - d.x1), 0.1 * (d.y2 - d.y1)
        x1, y1 = int(max(0, d.x1 - mx)), int(max(0, d.y1 - my))
        x2, y2 = int(min(img.shape[1], d.x2 + mx)), int(min(img.shape[0], d.y2 + my))
        out.append((m["file"], m["code"], m.get("value"), img[y1:y2, x1:x2], (d.y2 - d.y1) / (y2 - y1)))
    return out


class Drive:
    """Camera ảo: khung hình theo thời gian thật, biển to dần khi xe tới gần."""
    source = type("S", (), {"realtime": True})()
    fps = 30.0

    def __init__(self, bg, speed_kmh):
        self.bg, self.v = bg, speed_kmh / 3.6
        self.patch = None
        self.t0 = time.monotonic()
        self.seq = 0
        self.lock = threading.Lock()

    def start_sign(self, patch, frac):
        with self.lock:
            self.patch, self.frac, self.t0 = patch, frac, time.monotonic()

    def clear(self):
        with self.lock:
            self.patch = None

    def z(self, t=None) -> float:
        return START_M - self.v * ((t or time.monotonic()) - self.t0)

    def box(self, z):
        """Khung bao của cả miếng ảnh (biển chiếm `frac` chiều cao) trên ảnh, hoặc None khi đã ra khỏi khung."""
        if z <= 1.0:
            return None
        h = FY * SIGN_M / z / self.frac
        w = h * self.patch.shape[1] / self.patch.shape[0]
        cx, cy = W / 2 + FX * RIGHT_M / z, H / 2 - FY * UP_M / z
        if cx - w / 2 >= W or cy + h / 2 <= 0:
            return None
        return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2

    def gone(self) -> bool:
        with self.lock:
            return self.patch is not None and self.box(self.z()) is None

    def read(self, seq, timeout=1.0):
        time.sleep(1 / 30)
        frame = self.bg.copy()
        with self.lock:
            b = self.box(self.z()) if self.patch is not None else None
            if b:
                x1, y1, x2, y2 = (int(round(v)) for v in b)
                if x2 - x1 >= 4 and y2 - y1 >= 4:
                    p = cv2.resize(self.patch, (x2 - x1, y2 - y1), interpolation=cv2.INTER_AREA)
                    a, c, bb, d = max(0, x1), min(W, x2), max(0, y1), min(H, y2)
                    if c > a and d > bb:
                        frame[bb:d, a:c] = p[bb - y1:d - y1, a - x1:c - x1]
        self.seq += 1
        return self.seq, frame, time.monotonic()


class PiTimed:
    """Bọc model thật: mỗi lần chạy kéo dài cho bằng thời gian đo trên Pi 4."""

    def __init__(self, det, ms):
        self.det, self.ms = det, ms

    def __getattr__(self, k):
        return getattr(self.det, k)

    def __setattr__(self, k, v):
        if k in ("det", "ms"):
            object.__setattr__(self, k, v)
        else:
            setattr(self.det, k, v)

    def __call__(self, img):
        t0 = time.perf_counter()
        out = self.det(img)
        time.sleep(max(0.0, self.ms / 1000 - (time.perf_counter() - t0)))
        self.det.last_ms = self.ms
        return out

    def warmup(self, *a, **k):
        self.det.warmup(*a, **k)


class Silent:
    def __getattr__(self, name):
        return lambda *a, **k: None


def run(speed, patches, cfg, obj_ms, sign_ms):
    orig = make_detector
    V.make_detector = lambda path, *a, **k: PiTimed(
        orig(path, *a, **{**k, "separate_process": False}), sign_ms if "sign" in str(path) else obj_ms)
    drive = Drive(background(), speed)
    gps = type("G", (), {"speed_kmh": lambda s: speed})()
    v = V.VisionPipeline(cfg, drive, gps, Silent(), SharedState())
    v.smooth_stream = False
    v._publish = lambda *a, **k: None
    events, cur = [], {}

    def on_new(newly, wh):
        z = drive.z()
        for info in newly:
            tr = v.signs.tracks.get(info.key)
            lag = time.monotonic() - tr.last_seen if tr else 0.0   # khung có biển đã chụp từ lúc nào
            events.append((cur.get("i"), info, z, tr.box if tr else None, wh, lag))
    v._on_new_signs = on_new
    v.start()
    time.sleep(3)
    rows = []
    for i, (name, code, value, patch, frac) in enumerate(patches):
        with v._sign_lock:                            # mỗi biển là một lần đi qua mới
            v.signs.tracks.clear()
            v.signs.announced.clear()
        cur["i"] = i
        drive.start_sign(patch, frac)
        while not drive.gone():
            time.sleep(0.05)
        drive.clear()
        time.sleep(GAP_S)
        got = [e for e in events if e[0] == i]
        hit = [e for e in got if e[1].code == code and (value is None or e[1].value == value)]
        wrong = [e for e in got if e not in hit]
        err = None
        if hit and hit[0][3]:
            _, info, z, box, wh, lag = hit[0]
            car_lat = LAT0 + (START_M - z) / M_PER_DEG     # xe đã đi được START_M - z mét về phía Bắc
            car_lat, car_lon = position_at_capture(car_lat, LON0, 0.0, speed, lag)   # như RoadAlertEngine._learn
            lat, lon = estimate_sign_position(car_lat, car_lon, 0.0, box, wh, HFOV, VFOV, SIGN_M)
            true_lat = LAT0 + START_M / M_PER_DEG
            true_lon = LON0 + RIGHT_M / (M_PER_DEG * math.cos(math.radians(LAT0)))
            err = haversine_m(lat, lon, true_lat, true_lon)
        rows.append(dict(file=name, ok=bool(hit), dist=hit[0][2] if hit else None, err=err,
                         wrong=[f"{e[1].code} {e[1].value or ''}".strip() for e in wrong]))
        mark = f"ĐÚNG, còn {hit[0][2]:4.1f} m" if hit else "KHÔNG ĐỌC"
        print(f"  {name:22s} {mark}{'' if err is None else f', lệch {err:4.1f} m'}"
              f"{'  BÁO SAI: ' + ', '.join(rows[-1]['wrong']) if wrong else ''}", flush=True)
    v.stop()
    v.join(5)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--speeds", default="40,60", help="km/h, cách nhau dấu phẩy")
    ap.add_argument("--obj-ms", type=float, default=699)
    ap.add_argument("--sign-ms", type=float, default=2123)
    ap.add_argument("--limit", type=int, default=0, help="chỉ thử N biển đầu (chạy nhanh)")
    ap.add_argument("--json", help="lưu kết quả chi tiết")
    a = ap.parse_args()
    import tempfile

    import yaml
    raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as t:
        yaml.safe_dump({**raw, "board": "pi4"}, t, allow_unicode=True)
    cfg = load_config(t.name)
    Path(t.name).unlink(missing_ok=True)
    s = cfg["models"]["signs"]
    cat = SignCatalog(ROOT / s["catalog"])
    probe = make_detector(str(ROOT / "models/signs_ncnn_model"), 640, 0.4, separate_process=False)
    patches = sign_patches(ROOT / "test_images" / "bien_bao", probe, cat)
    if a.limit:
        patches = patches[:a.limit]
    print(f"Máy giả lập: Pi 4 (người/đèn {a.obj_ms:.0f} ms, biển {a.sign_ms:.0f} ms) · {len(patches)} biển")
    report = {}
    for sp in [float(x) for x in a.speeds.split(",")]:
        print(f"\n== {sp:.0f} km/h ==")
        rows = run(sp, patches, cfg, a.obj_ms, a.sign_ms)
        ok = [r for r in rows if r["ok"]]
        wrong = sum(len(r["wrong"]) for r in rows)
        d = [r["dist"] for r in ok]
        e = [r["err"] for r in ok if r["err"] is not None]
        print(f"-> đọc đúng {len(ok)}/{len(rows)} biển; báo sai {wrong} lần")
        if d:
            print(f"   khoảng cách lúc đọc: trung vị {statistics.median(d):.1f} m, ngắn nhất {min(d):.1f} m")
        if e:
            print(f"   vị trí tự học lệch: trung vị {statistics.median(e):.1f} m, lớn nhất {max(e):.1f} m")
        report[f"{sp:.0f}"] = rows
    if a.json:
        Path(a.json).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
