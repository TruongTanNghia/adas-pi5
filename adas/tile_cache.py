"""Ô bản đồ OpenStreetMap qua Pi, lưu lại trên thẻ nhớ.

Trình duyệt tự tải ô bản đồ thì mạng 4G chập chờn một chút là thiếu ô, bản đồ lúc có lúc không.
Ở đây Pi tải hộ và lưu lại: đoạn đường đã đi qua thì lần sau mất mạng vẫn có bản đồ; ô quá hạn mà
không tải mới được thì dùng tạm bản cũ. Mất mạng thì nghỉ vài giây mới thử lại, không để hàng trăm
yêu cầu cùng chờ hết giờ làm nghẽn máy chủ web.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from .osm_nav import USER_AGENT

log = logging.getLogger(__name__)


class TileCache:
    def __init__(self, url_template: str, cache_dir: str | os.PathLike, max_mb: float = 300.0,
                 max_age_days: float = 30.0, timeout_s: float = 5.0, max_parallel: int = 4,
                 offline_backoff_s: float = 5.0, fetch=None):
        self.url_template = url_template
        self.dir = Path(cache_dir)
        self.max_bytes = int(max_mb * 1024 * 1024)
        self.max_age_s = max_age_days * 86400
        self.timeout_s = timeout_s
        self.offline_backoff_s = offline_backoff_s
        self._sem = threading.BoundedSemaphore(max_parallel)
        self._lock = threading.Lock()
        self._offline_until = 0.0
        self._writes = 0
        self._fetch = fetch or self._http_get
        self.stats = {"hit": 0, "net": 0, "stale": 0, "miss": 0}

    # ---------------- đường dẫn, kiểm tra ----------------
    @staticmethod
    def valid(z: int, x: int, y: int) -> bool:
        return 0 <= z <= 19 and 0 <= x < 2 ** z and 0 <= y < 2 ** z

    def path(self, z: int, x: int, y: int) -> Path:
        return self.dir / str(z) / str(x) / f"{y}.png"

    def url(self, z: int, x: int, y: int) -> str:
        return self.url_template.format(z=z, x=x, y=y, s="a")

    # ---------------- lấy ô ----------------
    def get(self, z: int, x: int, y: int) -> bytes | None:
        """Ô bản đồ dạng PNG, hoặc None nếu chưa từng lưu và hiện không tải được."""
        if not self.valid(z, x, y):
            return None
        p = self.path(z, x, y)
        try:
            st = p.stat()
            if time.time() - st.st_mtime < self.max_age_s:
                self.stats["hit"] += 1
                return p.read_bytes()
        except OSError:
            st = None
        data = self._download(z, x, y)
        if data:
            self.stats["net"] += 1
            self._store(p, data)
            return data
        if st is not None:                      # quá hạn nhưng còn hơn không có gì
            try:
                self.stats["stale"] += 1
                return p.read_bytes()
            except OSError:
                pass
        self.stats["miss"] += 1
        return None

    def _download(self, z, x, y) -> bytes | None:
        if time.monotonic() < self._offline_until:
            return None
        # tối đa vài kết nối cùng lúc (quy định của OSM); mạng chậm thì không xếp hàng chờ mãi, để các
        # yêu cầu khác của giao diện không bị nghẽn – trình duyệt sẽ hỏi lại ô này sau
        if not self._sem.acquire(timeout=self.timeout_s):
            return None
        try:
            if time.monotonic() < self._offline_until:
                return None
            data = self._fetch(self.url(z, x, y), self.timeout_s)
        except Exception as e:  # mất mạng, DNS, hết giờ, lỗi HTTP
            with self._lock:
                self._offline_until = time.monotonic() + self.offline_backoff_s
            log.debug("Không tải được ô bản đồ %s/%s/%s: %s", z, x, y, e)
            return None
        finally:
            self._sem.release()
        return data if data and data[:4] == b"\x89PNG" else None

    @staticmethod
    def _http_get(url: str, timeout: float) -> bytes:
        import requests
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        r.raise_for_status()
        return r.content

    # ---------------- lưu, dọn ----------------
    def _store(self, p: Path, data: bytes) -> None:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f"{p.name}.{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, p)                  # mất điện giữa chừng không để lại ô hỏng
        except OSError as e:
            log.debug("Không lưu được ô bản đồ %s: %s", p, e)
            return
        with self._lock:
            self._writes += 1
            prune = self._writes % 200 == 0
        if prune:
            self.prune()

    def prune(self) -> int:
        """Quá dung lượng thì xóa các ô cũ nhất, còn 80%. Trả về số ô đã xóa."""
        files = []
        total = 0
        for f in self.dir.rglob("*.png"):
            try:
                st = f.stat()
            except OSError:
                continue
            files.append((st.st_mtime, st.st_size, f))
            total += st.st_size
        if total <= self.max_bytes:
            return 0
        files.sort()
        removed = 0
        for _, size, f in files:
            if total <= 0.8 * self.max_bytes:
                break
            try:
                f.unlink()
                total -= size
                removed += 1
            except OSError:
                pass
        log.info("Dọn bộ đệm bản đồ: xóa %d ô cũ", removed)
        return removed
