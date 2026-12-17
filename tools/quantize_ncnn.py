"""Lượng tử hoá model NCNN sang INT8 (giống ncnn2table + ncnn2int8, viết bằng Python, không cần huấn luyện).

Trọng số Convolution / ConvolutionDepthWise được đổi sang số nguyên 8 bit (thang đo riêng từng kênh ra);
thang đo của dữ liệu vào mỗi lớp tính từ ảnh hiệu chỉnh (phân vị, hoặc KL-divergence như ncnn2table).
Các lớp khác (MatMul, Softmax, phần giải mã khung) giữ số thực. Chạy được cả trên PC lẫn trên Pi.

    python tools/quantize_ncnn.py models/signs_512x352_ncnn_model
    python tools/quantize_ncnn.py models/yolo26n_320_ncnn_model --images ANH_DUONG_PHO/ --sensitivity 10
    python tools/quantize_ncnn.py MODEL --keep-layers conv_0,conv_1,conv_2,conv_10

Lớp nào giữ số thực quyết định độ chính xác. Đo độ nhạy (mỗi lần chỉ lượng tử hoá một lớp, xem đầu ra lệch
bao nhiêu): 3 lớp tích chập đầu nhạy hơn hẳn các lớp sau (model biển báo: conv_1, conv_2 lệch gấp 5–10 lần),
nên mặc định giữ số thực 3 lớp đầu (--keep-first 3), còn lại INT8; ngưỡng dữ liệu vào lấy phân vị 99,999%.

Model kèm sẵn (ảnh hiệu chỉnh và ảnh chấm điểm tách riêng, xem quantize.json trong thư mục model):
- signs_512x352_int8: giữ conv_0..2. 77 ảnh mẫu, biển rộng 480/240/140/90 px: bản gốc 77/77/67/34,
  INT8 77/77/67/33 (nửa ảnh không dùng khi hiệu chỉnh: 38/38/33/15, trùng bản gốc).
- yolo26n_320_int8: giữ 10 lớp nhạy nhất. 66 khung đường phố không dùng khi hiệu chỉnh: thấy lại 98%
  vật bản gốc thấy (giữ 3 lớp đầu: 96%, theo kiểu cũ giữ lớp đầu + 7 lớp cuối: 89–91%).

Kết quả: thư mục <tên>_int8_ncnn_model cạnh thư mục gốc (model.ncnn.param/bin + metadata.yaml).
"""
from __future__ import annotations

import argparse
import copy
import json
import shutil
import tempfile
import struct
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.detector import hw, letterbox  # noqa: E402

TAG_FP16 = 0x01306B47
TAG_INT8 = 0x000D4B38
TAG_FP32 = 0x0002C056
QUANT_TYPES = ("Convolution", "ConvolutionDepthWise")


# ---------------------------------------------------------------- đọc / ghi model
class Layer:
    def __init__(self, line: str):
        f = line.split()
        self.type, self.name = f[0], f[1]
        nb, nt = int(f[2]), int(f[3])
        self.bottoms = f[4:4 + nb]
        self.tops = f[4 + nb:4 + nb + nt]
        self.params = f[4 + nb + nt:]          # "k=v" giữ nguyên thứ tự
        self.blobs: list[tuple[str, object]] = []   # dữ liệu trong .bin: ("fp16" | ("fp32", thẻ), float32 array) | ("raw", bytes)

    def p(self, key: int, default: int = 0) -> int:
        for kv in self.params:
            k, v = kv.split("=", 1)
            if k == str(key):
                return int(float(v))
        return default

    def line(self) -> str:
        return " ".join([f"{self.type:<24}", f"{self.name:<24}", str(len(self.bottoms)), str(len(self.tops)),
                         *self.bottoms, *self.tops, *self.params])


def read_tagged(buf: memoryview, off: int, count: int) -> tuple[np.ndarray, int, int]:
    """Một mảng trọng số có thẻ 4 byte đầu (fp16 / fp32); trả về (mảng float32, thẻ, vị trí tiếp theo)."""
    tag = struct.unpack_from("<I", buf, off)[0]
    off += 4
    if tag == TAG_FP16:
        a = np.frombuffer(buf, np.float16, count, off).astype(np.float32)
        off += (count * 2 + 3) // 4 * 4
    elif tag in (0, TAG_FP32):
        a = np.frombuffer(buf, np.float32, count, off).copy()
        off += count * 4
    elif tag == TAG_INT8:
        raise SystemExit("Model đã là INT8")
    else:
        raise SystemExit(f"Kiểu lưu trọng số chưa hỗ trợ: 0x{tag:08X}")
    return a, tag, off


def load_model(d: Path):
    lines = (d / "model.ncnn.param").read_text(encoding="utf-8").split("\n")
    assert lines[0].strip() == "7767517", "không phải file .param NCNN"
    header = lines[1]
    layers = [Layer(s) for s in lines[2:] if s.strip()]
    buf = memoryview((d / "model.ncnn.bin").read_bytes())
    off = 0
    for L in layers:
        if L.type in QUANT_TYPES:
            if L.p(8):
                raise SystemExit(f"{L.name} đã lượng tử hoá")
            w, tag, off = read_tagged(buf, off, L.p(6))
            L.blobs.append(("fp16" if tag == TAG_FP16 else ("fp32", tag), w))
            if L.p(5):
                L.blobs.append(("raw", bytes(buf[off:off + 4 * L.p(0)])))
                off += 4 * L.p(0)
        elif L.type == "MemoryData":
            dims = [L.p(0), L.p(1), L.p(11), L.p(2)]
            n = int(np.prod([x for x in dims if x])) if any(dims) else 1
            L.blobs.append(("raw", bytes(buf[off:off + 4 * n])))
            off += 4 * n
        elif L.type in ("InnerProduct", "Deconvolution", "DeconvolutionDepthWise", "Embed", "Gemm",
                        "LayerNorm", "BatchNorm", "Scale", "PReLU", "LSTM", "GRU", "RNN",
                        "MultiHeadAttention", "GroupNorm", "InstanceNorm"):
            raise SystemExit(f"Lớp {L.type} có trọng số, công cụ này chưa hỗ trợ")
    if off != len(buf):
        raise SystemExit(f"Đọc .bin lệch: {off} / {len(buf)} byte")
    return header, layers


def save_model(d: Path, header: str, layers: list[Layer]) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.ncnn.param").write_text("7767517\n" + header + "\n" + "\n".join(L.line() for L in layers) + "\n",
                                        encoding="utf-8", newline="\n")
    out = bytearray()
    for L in layers:
        for kind, data in L.blobs:
            if kind == "fp16":                    # trọng số số thực: ghi lại đúng kiểu lưu của bản gốc
                out += struct.pack("<I", TAG_FP16)
                b = np.asarray(data, np.float16).tobytes()
                out += b + b"\0" * ((4 - len(b) % 4) % 4)
            elif isinstance(kind, tuple):         # ("fp32", thẻ gốc 0 hoặc 0x0002C056)
                out += struct.pack("<I", kind[1]) + np.asarray(data, np.float32).tobytes()
            elif kind == "int8":
                out += struct.pack("<I", TAG_INT8)
                b = np.asarray(data, np.int8).tobytes()
                out += b + b"\0" * ((4 - len(b) % 4) % 4)
            else:                                 # raw: float32 không có thẻ
                out += data if isinstance(data, bytes) else np.asarray(data, np.float32).tobytes()
    (d / "model.ncnn.bin").write_bytes(bytes(out))


# ---------------------------------------------------------------- hiệu chỉnh
def kl_threshold(hist: np.ndarray, target_bins: int = 128) -> int:
    """Số ô (bin) cắt ngưỡng tốt nhất theo KL-divergence (như ncnn2table / TensorRT)."""
    hist = hist.astype(np.float64)
    best_i, best_kl = len(hist), np.inf
    for i in range(target_bins, len(hist) + 1):
        p = hist[:i].copy()
        p[i - 1] += hist[i:].sum()                # dồn phần bị cắt vào ô cuối
        if p.sum() == 0:
            continue
        # gộp i ô thành target_bins ô rồi trải đều lại trên các ô khác 0
        idx = np.arange(i) * target_bins // i
        nz = (hist[:i] != 0).astype(np.float64)
        sums = np.bincount(idx, weights=hist[:i], minlength=target_bins)
        cnts = np.bincount(idx, weights=nz, minlength=target_bins)
        q = np.where(nz > 0, sums[idx] / np.maximum(cnts[idx], 1), 0.0)
        p /= p.sum()
        if q.sum() == 0:
            continue
        q /= q.sum()
        m = p > 0
        kl = np.sum(p[m] * np.log(p[m] / np.maximum(q[m], 1e-12)))
        if kl < best_kl:
            best_kl, best_i = kl, i
    return best_i


def calib_images(folders: list[Path], size, n_max: int) -> list[np.ndarray]:
    """Ảnh vào model: ảnh mẫu đặt ở vài cỡ khác nhau trên nền tối (giống vùng tìm biển trên khung camera)."""
    mh, mw = hw(size)
    files = sorted(f for d in folders for f in d.glob("*") if f.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not files:
        raise SystemExit("Không có ảnh hiệu chỉnh")
    rng = np.random.default_rng(0)
    out = []
    for f in files:
        img = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        for scale in (1.0, 0.6, 0.35):
            canvas = np.full((mh * 2, mw * 2, 3), int(rng.integers(40, 140)), np.uint8)
            r = scale * min(canvas.shape[0] / img.shape[0], canvas.shape[1] / img.shape[1])
            s = cv2.resize(img, (max(8, int(img.shape[1] * r)), max(8, int(img.shape[0] * r))))
            y = int(rng.integers(0, canvas.shape[0] - s.shape[0] + 1))
            x = int(rng.integers(0, canvas.shape[1] - s.shape[1] + 1))
            canvas[y:y + s.shape[0], x:x + s.shape[1]] = s
            lb, *_ = letterbox(canvas, (mh, mw))
            out.append(np.ascontiguousarray(lb[:, :, ::-1].transpose(2, 0, 1), dtype=np.float32) / 255.0)
    rng.shuffle(out)
    return out[:n_max]


def activation_scales(d: Path, layers: list[Layer], images: list[np.ndarray], bins: int = 2048,
                      method: str = "kl") -> dict:
    import ncnn
    net = ncnn.Net()
    net.opt.use_vulkan_compute = False
    net.opt.lightmode = False                     # giữ mọi blob trung gian để lấy được đầu vào từng lớp
    net.opt.num_threads = 4
    net.load_param(str(d / "model.ncnn.param"))
    net.load_model(str(d / "model.ncnn.bin"))
    names = sorted({L.bottoms[0] for L in layers})

    def run(img):
        ex = net.create_extractor()
        ex.input("in0", ncnn.Mat(img))
        res = {}
        for b in names:
            _, m = ex.extract(b)
            res[b] = np.abs(np.array(m))
        return res

    absmax = dict.fromkeys(names, 0.0)
    for img in images:                            # lượt 1: giá trị lớn nhất
        for b, a in run(img).items():
            absmax[b] = max(absmax[b], float(a.max()))
    hists = {b: np.zeros(bins) for b in names}
    for i, img in enumerate(images):              # lượt 2: phân bố giá trị
        for b, a in run(img).items():
            if absmax[b] > 0:
                h, _ = np.histogram(a, bins=bins, range=(0, absmax[b]))
                hists[b] += h
        print(f"\r  hiệu chỉnh {i + 1}/{len(images)}", end="", flush=True)
    print()
    scales = {}
    for b in names:
        if absmax[b] <= 0:
            scales[b] = 1.0
            continue
        if method == "max":
            t = bins
        elif method.startswith("p"):              # p99.99: phân vị
            c = np.cumsum(hists[b]) / max(hists[b].sum(), 1)
            t = int(np.searchsorted(c, float(method[1:]) / 100.0)) + 1
        else:
            t = kl_threshold(hists[b])
        scales[b] = 127.0 / ((t + 0.5) * absmax[b] / bins)
    return scales


# ---------------------------------------------------------------- lượng tử hoá
def quantize(layers: list[Layer], act: dict, keep_float: set[str]) -> int:
    n = 0
    for L in layers:
        if L.type not in QUANT_TYPES or L.name in keep_float:
            continue
        w = L.blobs[0][1]
        groups = L.p(0) if L.type == "Convolution" else L.p(7, 1)
        wg = w.reshape(groups, -1)
        amax = np.abs(wg).max(1)
        ws = np.where(amax > 0, 127.0 / np.maximum(amax, 1e-30), 1.0).astype(np.float32)
        q = np.clip(np.round(wg * ws[:, None]), -127, 127).astype(np.int8).reshape(-1)
        bias = L.blobs[1:]
        L.blobs = [("int8", q), *bias, ("raw", ws.tobytes()),
                   ("raw", np.array([act[L.bottoms[0]]], np.float32).tobytes())]
        L.params.append("8=2" if L.type == "Convolution" else "8=1")
        n += 1
    return n


# ---------------------------------------------------------------- độ nhạy từng lớp
def run_net(d: Path, inputs: list[np.ndarray]) -> list[np.ndarray]:
    import ncnn
    net = ncnn.Net()
    net.opt.use_vulkan_compute = False
    net.opt.num_threads = 4
    net.load_param(str(d / "model.ncnn.param"))
    net.load_model(str(d / "model.ncnn.bin"))
    out = []
    for x in inputs:
        ex = net.create_extractor()
        ex.input("in0", ncnn.Mat(x))
        _, m = ex.extract("out0")
        out.append(np.array(m))
    return out


def output_error(ref: list[np.ndarray], outs: list[np.ndarray], thr: float = 0.2) -> float:
    """Độ lệch điểm lớp (hàng 4.. của đầu ra YOLO) ở các ô có vật (điểm > thr ở một trong hai bản), trung bình."""
    e = []
    for a, b in zip(ref, outs):
        ca, cb = a[4:], b[4:]
        sel = (ca.max(0) > thr) | (cb.max(0) > thr)
        e.append(float(np.abs(ca[:, sel] - cb[:, sel]).max(0).mean()) if sel.any() else 0.0)
    return float(np.mean(e))


def sensitivity(src: Path, header: str, layers: list[Layer], act: dict, inputs: list[np.ndarray]) -> dict:
    """Mỗi lần chỉ lượng tử hoá một lớp, đo đầu ra lệch bao nhiêu so với bản số thực. Lâu (vài chục phút)."""
    ref = run_net(src, inputs)
    names = [L.name for L in layers if L.type in QUANT_TYPES]
    res = {}
    with tempfile.TemporaryDirectory() as tmp:
        for i, n in enumerate(names):
            ls = copy.deepcopy(layers)
            quantize(ls, act, set(names) - {n})
            save_model(Path(tmp), header, ls)
            res[n] = output_error(ref, run_net(Path(tmp), inputs))
            print(f"\r  độ nhạy {i + 1}/{len(names)}", end="", flush=True)
    print()
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", help="thư mục model NCNN (model.ncnn.param/bin)")
    ap.add_argument("--images", nargs="+", default=[str(ROOT / "test_images" / "bien_bao")])
    ap.add_argument("--n", type=int, default=120, help="số ảnh hiệu chỉnh")
    ap.add_argument("--keep-first", type=int, default=3,
                    help="giữ N lớp tích chập đầu là số thực (mặc định 3 – nhạy nhất khi lượng tử hoá)")
    ap.add_argument("--keep-float", type=int, default=0,
                    help="giữ thêm N lớp tích chập cuối (phần đầu ra) là số thực")
    ap.add_argument("--method", default="p99.999",
                    help="cách chọn ngưỡng: p99.999 (mặc định, phân vị) | kl | max")
    ap.add_argument("--keep-layers", default="",
                    help="tên các lớp giữ số thực, cách nhau dấu phẩy (thay cho --keep-first / --keep-float)")
    ap.add_argument("--sensitivity", type=int, metavar="N",
                    help="đo độ nhạy từng lớp trên ảnh hiệu chỉnh rồi giữ số thực N lớp nhạy nhất (lâu)")
    ap.add_argument("--out", help="thư mục ra (mặc định <model>_int8)")
    a = ap.parse_args()

    import yaml
    src = Path(a.model)
    if not src.is_absolute():
        src = ROOT / src
    meta = yaml.safe_load((src / "metadata.yaml").read_text(encoding="utf-8")) if (src / "metadata.yaml").exists() else {}
    size = meta.get("imgsz") or 640
    header, layers = load_model(src)
    convs = [L for L in layers if L.type in QUANT_TYPES]
    imgs = calib_images([Path(p) for p in a.images], size, a.n)
    act = activation_scales(src, convs, imgs, method=a.method)
    sens = None
    if a.keep_layers:
        keep = {s.strip() for s in a.keep_layers.split(",") if s.strip()}
        unknown = keep - {L.name for L in convs}
        if unknown:
            raise SystemExit(f"Không có lớp: {', '.join(sorted(unknown))}")
    elif a.sensitivity is not None:
        sens = sensitivity(src, header, layers, act, imgs)
        keep = set(sorted(sens, key=lambda k: -sens[k])[:a.sensitivity])
    else:
        keep = {L.name for L in convs[:a.keep_first]}
        if a.keep_float:
            keep |= {L.name for L in convs[len(convs) - a.keep_float:]}
    print(f"{src.name}: {len(convs)} lớp tích chập, {len(imgs)} ảnh hiệu chỉnh, giữ số thực {len(keep)} lớp")
    n = quantize(layers, act, keep)
    dst = Path(a.out) if a.out else src.with_name(src.name.replace("_ncnn_model", "") + "_int8_ncnn_model")
    save_model(dst, header, layers)
    for f in src.iterdir():
        if f.name not in ("model.ncnn.param", "model.ncnn.bin") and f.is_file() and f.suffix in (".yaml", ".md"):
            shutil.copy2(f, dst / f.name)
    order = [L.name for L in convs]
    info = {"source": src.name, "method": a.method, "calib_images": len(imgs),
            "keep_float": sorted(keep, key=order.index), "quantized": n}
    if sens is not None:
        info["sensitivity"] = {k: round(v, 5) for k, v in sorted(sens.items(), key=lambda kv: -kv[1])}
    (dst / "quantize.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    mb = lambda p: p.stat().st_size / 1e6  # noqa: E731
    print(f"Đã lượng tử hoá {n} lớp -> {dst}  ({mb(src / 'model.ncnn.bin'):.1f} MB -> {mb(dst / 'model.ncnn.bin'):.1f} MB)")


if __name__ == "__main__":
    main()
