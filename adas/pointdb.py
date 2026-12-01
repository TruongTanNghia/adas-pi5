"""CSDL điểm cảnh báo giao thông (SQLite) – kiểu "dữ liệu camera/biển báo" của thiết bị Vietmap.

Mỗi điểm: loại, vị trí, HƯỚNG ÁP DỤNG (NULL = cả hai chiều), giá trị (km/h), nguồn
(camera tự học / nhập tay / OSM / nhập file), số lần xác nhận, độ tin cậy, ngày cập nhật.

Truy vấn chính:
  corridor()  các điểm PHÍA TRƯỚC trong hành lang ±half_angle độ quanh hướng đi, bán kính radius_m,
              và có hướng áp dụng trùng hướng xe (±heading_tol độ).
  learn()     ghi nhận một lần camera thấy biển: gộp với điểm cùng loại trong bán kính 30 m
              (trung bình vị trí theo trọng số, +1 lần xác nhận, tăng độ tin cậy) hoặc tạo điểm mới.
"""
from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
import threading
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .geo import angle_diff, circular_mean_deg, haversine_m, relative_position

# loại điểm -> nhãn tiếng Việt (dashboard, CSV, thuyết minh)
POINT_TYPES: dict[str, str] = {
    "speed_limit": "Biển giới hạn tốc độ",
    "speed_end": "Hết hạn chế tốc độ",
    "speed_camera": "Camera phạt nguội",
    "traffic_camera": "Camera giám sát / đèn đỏ",
    "prohibitory": "Biển cấm",
    "mandatory": "Biển hiệu lệnh",
    "warning": "Biển nguy hiểm",
    "school": "Trường học",
    "black_spot": "Điểm đen tai nạn",
    "residential_start": "Bắt đầu khu đông dân cư",
    "residential_end": "Hết khu đông dân cư",
    "railway": "Giao cắt đường sắt",
    "toll": "Trạm thu phí",
}
SOURCES = ("camera", "manual", "osm", "import", "demo")
# độ tin cậy ban đầu theo nguồn; mỗi lần xác nhận thêm giảm một nửa phần "chưa chắc chắn"
SOURCE_BASE_CONF = {"manual": 0.9, "osm": 0.75, "import": 0.75, "demo": 0.8, "camera": 0.5}

CSV_FIELDS = ["id", "type", "code", "name", "lat", "lon", "heading", "value", "source", "confirmations",
              "confidence", "created_at", "updated_at", "ext_id"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS points (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    type          TEXT    NOT NULL,
    code          TEXT,
    name          TEXT,
    lat           REAL    NOT NULL,
    lon           REAL    NOT NULL,
    heading       REAL,                 -- hướng áp dụng (độ, 0 = Bắc); NULL = cả hai chiều
    value         INTEGER,              -- km/h với biển/camera tốc độ
    source        TEXT    NOT NULL DEFAULT 'manual',
    confirmations INTEGER NOT NULL DEFAULT 1,
    confidence    REAL    NOT NULL DEFAULT 0.5,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    ext_id        TEXT UNIQUE           -- khoá ngoài (osm:node/123...) để nhập lại không trùng
);
CREATE INDEX IF NOT EXISTS idx_points_lat ON points(lat, lon);
CREATE INDEX IF NOT EXISTS idx_points_type ON points(type);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def confidence_for(source: str, confirmations: int) -> float:
    base = SOURCE_BASE_CONF.get(source, 0.5)
    return round(1.0 - (1.0 - base) * 0.5 ** (max(1, int(confirmations)) - 1), 4)


def direction_ok(point_heading: float | None, heading: float | None, tol_deg: float) -> bool:
    if point_heading is None or heading is None:
        return True
    return abs(angle_diff(point_heading, heading)) <= tol_deg


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class AlertPoint:
    type: str
    lat: float
    lon: float
    heading: float | None = None
    value: int | None = None
    code: str | None = None
    name: str | None = None
    source: str = "manual"
    confirmations: int = 1
    confidence: float | None = None
    created_at: str | None = None
    updated_at: str | None = None
    ext_id: str | None = None
    id: int | None = None

    @property
    def label(self) -> str:
        return self.name or POINT_TYPES.get(self.type, self.type)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["label"] = self.label
        d["lat"], d["lon"] = round(self.lat, 7), round(self.lon, 7)
        if d["heading"] is not None:
            d["heading"] = round(d["heading"], 1)
        return d


@dataclass
class Ahead:
    """Một điểm nằm phía trước xe."""
    point: AlertPoint
    dist_m: float
    rel_deg: float        # góc lệch so với hướng đi
    along_m: float        # khoảng cách dọc hướng đi
    cross_m: float        # lệch ngang (+ phải)


def _bbox(lat: float, lon: float, r: float) -> tuple[float, float, float, float]:
    dlat = r / 111_320.0
    dlon = r / (111_320.0 * max(0.05, math.cos(math.radians(lat))))
    return lat - dlat, lat + dlat, lon - dlon, lon + dlon


def _opt_float(v):
    return None if v in (None, "", "null", "None") else float(v)


def _opt_int(v):
    return None if v in (None, "", "null", "None") else int(round(float(v)))


def _opt_str(v):
    return None if v in (None, "", "null", "None") else str(v)


class PointDB:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock, self.conn:
            if self.path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            self.conn.execute("PRAGMA user_version=1")

    def close(self):
        with self._lock:
            self.conn.close()

    # ---------------- chuyển đổi ----------------
    @staticmethod
    def _row(r: sqlite3.Row) -> AlertPoint:
        return AlertPoint(type=r["type"], lat=r["lat"], lon=r["lon"], heading=r["heading"], value=r["value"],
                          code=r["code"], name=r["name"], source=r["source"], confirmations=r["confirmations"],
                          confidence=r["confidence"], created_at=r["created_at"], updated_at=r["updated_at"],
                          ext_id=r["ext_id"], id=r["id"])

    def _insert(self, p: AlertPoint) -> AlertPoint:
        ts = now_iso()
        p.created_at = p.created_at or ts
        p.updated_at = p.updated_at or ts
        if p.confidence is None:
            p.confidence = confidence_for(p.source, p.confirmations)
        cur = self.conn.execute(
            "INSERT INTO points(type, code, name, lat, lon, heading, value, source, confirmations, confidence,"
            " created_at, updated_at, ext_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (p.type, p.code, p.name, p.lat, p.lon, p.heading, p.value, p.source, p.confirmations, p.confidence,
             p.created_at, p.updated_at, p.ext_id))
        p.id = cur.lastrowid
        return p

    def _update(self, p: AlertPoint) -> AlertPoint:
        p.updated_at = now_iso()
        self.conn.execute(
            "UPDATE points SET type=?, code=?, name=?, lat=?, lon=?, heading=?, value=?, source=?, confirmations=?,"
            " confidence=?, updated_at=?, ext_id=? WHERE id=?",
            (p.type, p.code, p.name, p.lat, p.lon, p.heading, p.value, p.source, p.confirmations, p.confidence,
             p.updated_at, p.ext_id, p.id))
        return p

    # ---------------- CRUD ----------------
    def add(self, p: AlertPoint, dedupe_m: float = 3.0) -> AlertPoint:
        """Thêm điểm. Trùng ext_id -> cập nhật; trùng loại/mã/giá trị/hướng trong dedupe_m mét -> cập nhật."""
        return self.upsert(p, dedupe_m)[0]

    def upsert(self, p: AlertPoint, dedupe_m: float = 3.0) -> tuple[AlertPoint, bool]:
        """Như add(), trả thêm cờ True nếu là điểm mới."""
        if p.type not in POINT_TYPES:
            raise ValueError(f"Loại điểm không hợp lệ: {p.type}")
        if p.source not in SOURCES:
            raise ValueError(f"Nguồn không hợp lệ: {p.source}")
        with self._lock, self.conn:
            old = None
            if p.ext_id:
                r = self.conn.execute("SELECT * FROM points WHERE ext_id=?", (p.ext_id,)).fetchone()
                old = self._row(r) if r else None
            elif dedupe_m > 0:
                for q in self._within(p.lat, p.lon, dedupe_m):
                    if (q.type == p.type and q.code == p.code and q.value == p.value
                            and direction_ok(q.heading, p.heading, 10)):
                        old = q
                        break
            if old is None:
                return self._insert(p), True
            p.id, p.created_at = old.id, old.created_at
            p.ext_id = p.ext_id or old.ext_id
            p.confirmations = max(p.confirmations, old.confirmations)
            p.confidence = confidence_for(p.source, p.confirmations) if p.confidence is None else p.confidence
            return self._update(p), False

    def get(self, pid: int) -> AlertPoint | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM points WHERE id=?", (pid,)).fetchone()
            return self._row(r) if r else None

    def delete(self, pid: int) -> bool:
        with self._lock, self.conn:
            return self.conn.execute("DELETE FROM points WHERE id=?", (pid,)).rowcount > 0

    def delete_where(self, source: str | None = None, max_confidence: float | None = None) -> int:
        q, args = "DELETE FROM points WHERE 1=1", []
        if source:
            q += " AND source=?"
            args.append(source)
        if max_confidence is not None:
            q += " AND confidence<=?"
            args.append(max_confidence)
        with self._lock, self.conn:
            return self.conn.execute(q, args).rowcount

    def all(self, types: Iterable[str] | None = None) -> list[AlertPoint]:
        with self._lock:
            if types:
                types = list(types)
                rows = self.conn.execute(f"SELECT * FROM points WHERE type IN ({','.join('?' * len(types))})"
                                         " ORDER BY id", types).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM points ORDER BY id").fetchall()
            return [self._row(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) FROM points").fetchone()[0]

    def stats(self) -> dict:
        with self._lock:
            by_type = dict(self.conn.execute("SELECT type, COUNT(*) FROM points GROUP BY type").fetchall())
            by_src = dict(self.conn.execute("SELECT source, COUNT(*) FROM points GROUP BY source").fetchall())
        return {"total": sum(by_type.values()), "by_type": by_type, "by_source": by_src}

    def get_meta(self, key: str, default=None):
        with self._lock:
            r = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_meta(self, key: str, value) -> None:
        with self._lock, self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, json.dumps(value)))

    # ---------------- truy vấn không gian ----------------
    def _within(self, lat: float, lon: float, radius_m: float) -> list[AlertPoint]:
        s, n, w, e = _bbox(lat, lon, radius_m)
        rows = self.conn.execute("SELECT * FROM points WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                                 (s, n, w, e)).fetchall()
        return [p for p in map(self._row, rows) if haversine_m(lat, lon, p.lat, p.lon) <= radius_m]

    def near(self, lat: float, lon: float, radius_m: float) -> list[AlertPoint]:
        with self._lock:
            pts = self._within(lat, lon, radius_m)
        return sorted(pts, key=lambda p: haversine_m(lat, lon, p.lat, p.lon))

    def in_bbox(self, south: float, west: float, north: float, east: float, limit: int = 3000) -> list[AlertPoint]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM points WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?"
                                     " ORDER BY confidence DESC LIMIT ?", (south, north, west, east, limit)).fetchall()
        return [self._row(r) for r in rows]

    def corridor(self, lat: float, lon: float, heading: float, radius_m: float = 500.0,
                 half_angle_deg: float = 30.0, heading_tol_deg: float = 45.0, min_confidence: float = 0.0,
                 types: Iterable[str] | None = None) -> list[Ahead]:
        """Các điểm phía trước trong hành lang ±half_angle_deg, gần nhất trước."""
        types = set(types) if types else None
        with self._lock:
            cands = self._within(lat, lon, radius_m)
        out = []
        for p in cands:
            if types and p.type not in types:
                continue
            if (p.confidence or 0) < min_confidence:
                continue
            if not direction_ok(p.heading, heading, heading_tol_deg):
                continue
            d, rel, along, cross = relative_position(lat, lon, heading, p.lat, p.lon)
            if abs(rel) > half_angle_deg or along <= 0:
                continue
            out.append(Ahead(p, d, rel, along, cross))
        return sorted(out, key=lambda a: a.dist_m)

    # ---------------- tự học từ camera ----------------
    def learn(self, type: str, lat: float, lon: float, heading: float | None, value: int | None = None,
              code: str | None = None, name: str | None = None, radius_m: float = 30.0,
              heading_tol_deg: float = 45.0, source: str = "camera") -> tuple[AlertPoint, str]:
        """Ghi nhận một lần camera xác nhận biển. Trả về (điểm, 'new' | 'merged' | 'value_changed')."""
        with self._lock, self.conn:
            best, best_d = None, None
            for p in self._within(lat, lon, radius_m):
                if p.type != type or (code and p.code and p.code != code):
                    continue
                if not direction_ok(p.heading, heading, heading_tol_deg):
                    continue
                d = haversine_m(lat, lon, p.lat, p.lon)
                if best is None or d < best_d:
                    best, best_d = p, d
            if best is None:
                p = AlertPoint(type=type, lat=lat, lon=lon, heading=heading, value=value, code=code, name=name,
                               source=source, confirmations=1)
                return self._insert(p), "new"
            # trung bình vị trí theo trọng số số lần thấy (giới hạn 20 để điểm vẫn "trôi" theo dữ liệu mới)
            w = min(best.confirmations, 20)
            best.lat = (best.lat * w + lat) / (w + 1)
            best.lon = (best.lon * w + lon) / (w + 1)
            if heading is not None:
                best.heading = heading if best.heading is None else circular_mean_deg([best.heading, heading], [w, 1])
            best.code = best.code or code
            best.name = best.name or name
            if value is not None and best.value is not None and value != best.value:
                # biển đã đổi giá trị (hoặc dữ liệu cũ sai): tin quan sát mới nhất, đặt lại độ tin cậy
                best.value, best.confirmations, best.source, status = value, 1, source, "value_changed"
            else:
                best.value = best.value if best.value is not None else value
                best.confirmations += 1
                status = "merged"
            best.confidence = confidence_for(best.source, best.confirmations)
            return self._update(best), status

    # ---------------- nhập / xuất ----------------
    @staticmethod
    def to_csv(points: list[AlertPoint]) -> str:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for p in points:
            d = asdict(p)
            w.writerow({k: ("" if d.get(k) is None else d.get(k)) for k in CSV_FIELDS})
        return buf.getvalue()

    def export_csv(self, path: str | Path, points: list[AlertPoint] | None = None) -> int:
        points = self.all() if points is None else points
        # utf-8-sig: Excel mở đúng tiếng Việt
        Path(path).write_text(self.to_csv(points), encoding="utf-8-sig", newline="")
        return len(points)

    @staticmethod
    def to_geojson(points: list[AlertPoint]) -> dict:
        feats = []
        for p in points:
            props = {k: v for k, v in p.to_dict().items() if k not in ("lat", "lon")}
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(p.lon, 7), round(p.lat, 7)]},
                          "properties": props})
        return {"type": "FeatureCollection", "features": feats}

    def export_geojson(self, path: str | Path, points: list[AlertPoint] | None = None) -> int:
        points = self.all() if points is None else points
        Path(path).write_text(json.dumps(self.to_geojson(points), ensure_ascii=False, indent=1), encoding="utf-8")
        return len(points)

    def export(self, path: str | Path) -> int:
        return self.export_geojson(path) if str(path).lower().endswith((".geojson", ".json")) else self.export_csv(path)

    @staticmethod
    def _point_from_props(props: dict, lat: float, lon: float, default_source: str) -> AlertPoint:
        src = _opt_str(props.get("source")) or default_source
        conf_n = _opt_int(props.get("confirmations")) or 1
        return AlertPoint(type=str(props.get("type", "")).strip(), lat=float(lat), lon=float(lon),
                          heading=_opt_float(props.get("heading")), value=_opt_int(props.get("value")),
                          code=_opt_str(props.get("code")), name=_opt_str(props.get("name")),
                          source=src if src in SOURCES else default_source, confirmations=conf_n,
                          confidence=_opt_float(props.get("confidence")), created_at=_opt_str(props.get("created_at")),
                          ext_id=_opt_str(props.get("ext_id")))

    def import_points(self, points: Iterable[AlertPoint]) -> dict:
        added = updated = skipped = 0
        for p in points:
            if (p.type not in POINT_TYPES or p.source not in SOURCES
                    or not (-90 <= p.lat <= 90 and -180 <= p.lon <= 180)):
                skipped += 1
                continue
            _, created = self.upsert(p)
            if created:
                added += 1
            else:
                updated += 1
        return {"added": added, "updated": updated, "skipped": skipped}

    def import_csv(self, path: str | Path, default_source: str = "import") -> dict:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        pts = []
        for r in rows:
            try:
                pts.append(self._point_from_props(r, float(r["lat"]), float(r["lon"]), default_source))
            except (KeyError, TypeError, ValueError):
                pts.append(AlertPoint(type="", lat=0, lon=0))      # đếm là bỏ qua
        return self.import_points(pts)

    def import_geojson(self, path_or_obj, default_source: str = "import") -> dict:
        data = path_or_obj
        if not isinstance(data, dict):
            data = json.loads(Path(path_or_obj).read_text(encoding="utf-8"))
        pts = []
        for f in data.get("features") or []:
            g = f.get("geometry") or {}
            if g.get("type") != "Point":
                pts.append(AlertPoint(type="", lat=0, lon=0))
                continue
            lon, lat = g["coordinates"][:2]
            pts.append(self._point_from_props(f.get("properties") or {}, lat, lon, default_source))
        return self.import_points(pts)

    def import_file(self, path: str | Path, default_source: str = "import") -> dict:
        if str(path).lower().endswith((".geojson", ".json")):
            return self.import_geojson(path, default_source)
        return self.import_csv(path, default_source)


def point_fields() -> list[str]:
    return [f.name for f in fields(AlertPoint)]
