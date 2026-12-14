"""Nhận biển báo bằng cách so với hình biển chuẩn QCVN 41 (OpenCV thuần, không cần model).

Model biển báo học từ ảnh đường phố nên nhận kém với biển vẽ in ra giấy hoặc mở trên màn hình, và với biển chiếm phần
lớn khung hình. Hai trường hợp đó lại là lúc màu và viền biển rất rõ, nên làm cách cổ điển: tìm vùng đỏ / xanh có dạng
tròn, tam giác, vuông -> kéo về hình chuẩn -> so với từng mẫu. Chỉ nhận khi giống một mẫu và hơn hẳn mẫu thứ nhì.
Mẫu: data/sign_templates.npz (tạo bằng tools/build_sign_templates.py)."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .detector import Detection

N = 48                  # cạnh hình đã nắn
PAD = 2                 # xê dịch tối đa khi so khớp
WORK_W = 800            # bề ngang ảnh dùng để tìm vùng màu
MIN_SIDE = 26           # biển nhỏ hơn (ở ảnh WORK_W) thì để model lo


def _masks(bgr: np.ndarray) -> dict[str, np.ndarray]:
    h, s, v = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
    ok = (s > 75) & (v > 45)
    red = ok & ((h <= 9) | (h >= 165))
    blue = ok & (h >= 96) & (h <= 128)
    return {"red": red.astype(np.uint8) * 255, "blue": blue.astype(np.uint8) * 255}


def _order(q: np.ndarray) -> np.ndarray:
    """4 đỉnh -> trên trái, trên phải, dưới phải, dưới trái."""
    q = q[np.argsort(q[:, 1])]
    top, bot = q[:2][np.argsort(q[:2, 0])], q[2:][np.argsort(q[2:, 0])]
    return np.array([top[0], top[1], bot[1], bot[0]], np.float32)


def _shape(hull: np.ndarray):
    """Nhận dạng đường bao -> (nhóm, ma trận nắn 2x3 hoặc 3x3) hoặc None."""
    area = cv2.contourArea(hull)
    x, y, w, h = cv2.boundingRect(hull)
    if area <= 0 or not .45 < w / h < 1.8:
        return None
    s = float(N - 1)
    ta, tri = cv2.minEnclosingTriangle(hull.astype(np.float32))
    if tri is not None and area / max(ta, 1) > .80:
        t = tri.reshape(3, 2)
        ys = np.sort(t[:, 1])
        up = ys[1] - ys[0] > ys[2] - ys[1]              # một đỉnh trên, hai đỉnh dưới
        i = int(np.argmin(t[:, 1]) if up else np.argmax(t[:, 1]))
        rest = np.delete(t, i, 0)
        rest = rest[np.argsort(rest[:, 0])]
        if abs(rest[0, 1] - rest[1, 1]) > .35 * h:
            return None
        src = np.array([t[i], rest[0], rest[1]], np.float32)
        dst = np.array([[s / 2, 0], [0, s], [s, s]] if up else [[s / 2, s], [0, 0], [s, 0]], np.float32)
        return ("tri_up" if up else "tri_down"), cv2.getAffineTransform(src, dst)
    rect = cv2.minAreaRect(hull)
    if area / max(rect[1][0] * rect[1][1], 1) > .90:
        peri = cv2.arcLength(hull, True)
        q = cv2.approxPolyDP(hull, .04 * peri, True).reshape(-1, 2).astype(np.float32)
        if len(q) != 4:
            q = cv2.boxPoints(rect)
        dst = np.array([[0, 0], [s, 0], [s, s], [0, s]], np.float32)
        return "rect", cv2.getPerspectiveTransform(_order(q), dst)
    if len(hull) >= 5:
        (cx, cy), (a, b), _ = cv2.fitEllipse(hull)
        ell = np.pi / 4 * a * b
        if .90 < area / max(ell, 1) < 1.08 and min(a, b) > .45 * max(a, b):
            m = np.array([[s / w, 0, -x * s / w], [0, s / h, -y * s / h]], np.float32)
            return "round", m
    return None


def _warp(img: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Nắn ra hình gấp 3 rồi thu về N: biển to không bị răng cưa mất nét nhỏ (hình xe, chữ)."""
    up = np.array([[3, 0, 1], [0, 3, 1], [0, 0, 1]], np.float32)
    full = up @ (m if m.shape[0] == 3 else np.vstack([m, [0, 0, 1]]))
    big = cv2.warpPerspective(img, full, (3 * N, 3 * N), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.resize(big, (N, N), interpolation=cv2.INTER_AREA)


def _inner(kind: str) -> np.ndarray:
    """Lòng biển (bỏ viền, vì viền giống nhau ở mọi biển cùng nhóm)."""
    m = np.zeros((N, N), np.uint8)
    c = N // 2
    if kind == "round":
        cv2.circle(m, (c, c), int(.40 * N), 1, -1)
    elif kind == "rect":
        m[int(.06 * N):int(.94 * N), int(.06 * N):int(.94 * N)] = 1
    else:
        tri = np.array([[.5, .20], [.14, .90], [.86, .90]]) if kind == "tri_up" else \
            np.array([[.5, .80], [.14, .10], [.86, .10]])
        cv2.fillPoly(m, [np.int32(tri * N)], 1)
    return m


_INNER = {k: _inner(k) for k in ("round", "rect", "tri_up", "tri_down")}


def _maps(patch: np.ndarray, kind: str) -> np.ndarray:
    """4 bản đồ không phụ thuộc độ sáng: nét đen, nét trắng, nét đỏ, nét xanh dương."""
    f = cv2.GaussianBlur(patch, (0, 0), .8).astype(np.float32)
    m = _INNER[kind] > 0
    hi = max(float(np.percentile(f.max(2)[m], 96)), 40.0)
    lo = float(np.percentile(f.min(2)[m], 2))
    f = np.clip((f - lo * .8) / (hi - lo * .8), 0, 1)
    b, g, r = cv2.split(f)
    return np.stack([np.maximum(np.maximum(b, g), r), np.minimum(np.minimum(b, g), r),
                     np.clip(r - np.maximum(g, b), 0, 1), np.clip(b - np.maximum(g, r), 0, 1)])


def _vec(maps: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Vector đã trừ trung bình từng bản đồ, thêm chính các trung bình (màu chung của biển), chuẩn hoá độ dài."""
    v = maps[:, mask]
    mean = v.mean(1, keepdims=True)
    n = v.shape[1]
    out = np.concatenate([(v - mean).ravel(), (mean.ravel() - .5) * np.sqrt(n) * .35])
    return out / (np.linalg.norm(out) + 1e-6)


def rectify(bgr: np.ndarray, hull: np.ndarray):
    sh = _shape(hull)
    return None if sh is None else (sh[0], _warp(bgr, sh[1]))


class SignMatcher:
    def __init__(self, path: str | Path, min_score: float = .72, min_margin: float = .6):
        z = np.load(path, allow_pickle=False)
        self.min_score, self.min_margin = min_score, min_margin
        self.labels = [str(x) for x in z["labels"]]
        kinds = [str(x) for x in z["kinds"]]
        self.groups: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for k in _INNER:
            idx = np.array([i for i, q in enumerate(kinds) if q == k], int)
            if len(idx):
                mask = self._core(k)
                self.groups[k] = (idx, np.stack([_vec(_maps(z["patches"][i], k), mask) for i in idx]))
        self.last_ms = 0.0

    @staticmethod
    def _core(kind: str) -> np.ndarray:
        m = _INNER[kind].copy()
        m[:PAD] = m[-PAD:] = 0
        m[:, :PAD] = m[:, -PAD:] = 0
        return m > 0

    def classify(self, patch: np.ndarray, kind: str) -> tuple[str, float, float] | None:
        """(nhãn, độ giống 0..1, độ chắc so với mẫu gần giống nhất: 1 chắc, 0.5 ngang nhau)."""
        if kind not in self.groups:
            return None
        idx, T = self.groups[kind]
        core = self._core(kind)
        V = []
        for ang in ((0, -6, 6) if kind == "round" else (0,)):
            p = patch if not ang else cv2.warpAffine(
                patch, cv2.getRotationMatrix2D((N / 2 - .5, N / 2 - .5), ang, 1), (N, N),
                borderMode=cv2.BORDER_REPLICATE)
            maps = _maps(p, kind)
            for dy in range(-PAD, PAD + 1, 2):
                for dx in range(-PAD, PAD + 1, 2):
                    V.append(_vec(np.roll(maps, (dy, dx), (1, 2)), core))
        V = np.stack(V)
        S = V @ T.T
        s = S.max(0)
        best = int(s.argmax())
        label, x, tb = self.labels[idx[best]], V[int(S[:, best].argmax())], T[best]
        # Hai mẫu gần giống nhau (60 / 80) chỉ khác vài nét: chiếu lên đúng phần khác nhau, 1 = trùng mẫu nhất,
        # 0 = trùng mẫu kia. Lấy đối thủ gần nhất.
        margin = 1.0
        for j in np.argsort(-s)[1:7]:
            if self.labels[idx[j]] != label:
                diff = tb - T[j]
                y = V[int(S[:, j].argmax())]           # vị trí khớp nhất của chính đối thủ, cho công bằng
                margin = min(margin, float((x - T[j]) @ diff / (diff @ diff + 1e-6)),
                             float((y - T[j]) @ diff / (diff @ diff + 1e-6)) + .15)
        return label, float(s[best]), margin

    @staticmethod
    def _inside_red_ring(red: np.ndarray, hull: np.ndarray, x: int, y: int, w: int, h: int) -> bool:
        c = np.array([x + w / 2, y + h / 2])
        inside = np.float32([red[int(p[1]), int(p[0])] > 0 for p in hull[:, 0] * .97 + c * .03]).mean()
        out = ((hull[:, 0] - c) * 1.12 + c).astype(int)
        out = out[(out >= 0).all(1) & (out[:, 0] < red.shape[1]) & (out[:, 1] < red.shape[0])]
        return inside < .3 and len(out) > 4 and float((red[out[:, 1], out[:, 0]] > 0).mean()) > .5

    def candidates(self, frame: np.ndarray):
        """Các vùng màu có dạng biển: (khung trên ảnh gốc, nhóm, hình đã nắn)."""
        k = min(1.0, WORK_W / frame.shape[1])
        small = cv2.resize(frame, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else frame
        small = cv2.GaussianBlur(small, (3, 3), 0)
        masks = _masks(small)
        masks["both"] = masks["red"] | masks["blue"]     # biển xanh có gạch đỏ (R.421), biển cấm đỗ
        out, seen = [], []
        for mask in masks.values():
            for size in (3, 9):                          # 9: nối viền bị đứt (cột, cành cây, vệt loá)
                m = cv2.copyMakeBorder(mask, 9, 9, 9, 9, cv2.BORDER_CONSTANT, value=0)
                m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((size, size), np.uint8))[9:-9, 9:-9]
                cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                for c in sorted(cs, key=cv2.contourArea, reverse=True)[:15]:
                    x, y, w, h = cv2.boundingRect(c)
                    if min(w, h) < MIN_SIDE or x <= 0 or y <= 0 or x + w >= m.shape[1] or y + h >= m.shape[0]:
                        continue
                    if any(abs(x - a) + abs(y - b) + abs(w - e) + abs(h - f) < .08 * (w + h) for a, b, e, f in seen):
                        continue
                    hull = cv2.convexHull(c)
                    if cv2.contourArea(c) < .72 * cv2.contourArea(hull):
                        continue                         # đường bao lồi lõm: không phải biển nguyên vẹn
                    if self._inside_red_ring(masks["red"], hull, x, y, w, h):
                        continue                         # nền xanh của biển cấm đỗ, không phải biển hiệu lệnh
                    r = rectify(small, hull)
                    if r:
                        seen.append((x, y, w, h))
                        out.append(((x / k, y / k, (x + w) / k, (y + h) / k), *r))
        return out

    def __call__(self, frame: np.ndarray) -> list[Detection]:
        return self.scan(frame)[0]

    def scan(self, frame: np.ndarray) -> tuple[list[Detection], list[tuple]]:
        """(biển đọc được, khung của mọi vùng có dạng biển kể cả chưa đọc được)."""
        dets, boxes = [], []
        for box, kind, patch in self.candidates(frame):
            boxes.append(box)
            r = self.classify(patch, kind)
            # rất giống mẫu thì chỉ cần trội hơn chút ít (chữ số 80 / 90, cấm quay đầu / cấm ô tô quay đầu)
            if r and (r[1] >= self.min_score and r[2] >= self.min_margin or r[1] >= .88 and r[2] >= .52):
                label, score, margin = r
                dets.append(Detection(*map(float, box), min(.99, .55 + .25 * score + .2 * min(1.0, margin)),
                                      -1, label, {"matched": round(score, 3), "margin": round(margin, 3)}))
        return dets, boxes
