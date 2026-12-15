"""Ô bản đồ qua Pi: lưu đệm, mất mạng dùng bản cũ, không dồn yêu cầu khi mất mạng."""
import os
import time

from adas.tile_cache import TileCache

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 100


class Net:
    def __init__(self):
        self.up = True
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append(url)
        if not self.up:
            raise ConnectionError("mất mạng")
        return PNG


def cache(tmp_path, net, **k):
    return TileCache("https://tile.example/{z}/{x}/{y}.png", tmp_path / "tiles", fetch=net, **k)


def test_downloads_once_then_serves_from_card(tmp_path):
    net = Net()
    c = cache(tmp_path, net)
    assert c.get(16, 52234, 30780) == PNG
    assert net.calls == ["https://tile.example/16/52234/30780.png"]
    net.up = False                              # đoạn đường đã đi qua: mất mạng vẫn có bản đồ
    assert c.get(16, 52234, 30780) == PNG
    assert len(net.calls) == 1 and c.stats["hit"] == 1


def test_old_tile_used_when_refresh_fails(tmp_path):
    net = Net()
    c = cache(tmp_path, net, max_age_days=1)
    c.get(15, 100, 200)
    old = time.time() - 3 * 86400
    os.utime(c.path(15, 100, 200), (old, old))
    net.up = False
    assert c.get(15, 100, 200) == PNG and c.stats["stale"] == 1


def test_offline_backs_off_instead_of_piling_up(tmp_path):
    net = Net()
    net.up = False
    c = cache(tmp_path, net, offline_backoff_s=60)
    assert c.get(16, 1, 1) is None
    for i in range(20):                         # cả màn hình ô bản đồ: chỉ 1 lần chờ mạng, không 21 lần
        assert c.get(16, 2, i) is None
    assert len(net.calls) == 1


def test_bad_coords_and_non_png_rejected(tmp_path):
    net = Net()
    c = cache(tmp_path, net)
    assert c.get(3, 8, 0) is None and c.get(20, 0, 0) is None and net.calls == []
    c2 = TileCache("u/{z}/{x}/{y}", tmp_path / "t2", fetch=lambda u, t: b"<html>blocked</html>")
    assert c2.get(1, 0, 0) is None and not c2.path(1, 0, 0).exists()


def test_prune_keeps_newest(tmp_path):
    net = Net()
    c = cache(tmp_path, net, max_mb=0.0005)     # ~520 byte: chỉ đủ khoảng 4 ô
    for i in range(10):
        c.get(10, 0, i)
        t = time.time() - 100 + i
        os.utime(c.path(10, 0, i), (t, t))
    assert c.prune() > 0
    left = sorted(int(p.stem) for p in (tmp_path / "tiles" / "10" / "0").glob("*.png"))
    assert left and left[-1] == 9 and 0 not in left


def test_web_serves_tiles_through_pi(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import adas.tile_cache as tc
    from adas.config import load_config
    from adas.state import SharedState
    from adas.web import AppContext, create_app

    monkeypatch.setattr(tc.TileCache, "_http_get", staticmethod(lambda url, timeout: PNG))
    cfg = load_config(None)
    cfg["navigation"]["osm"]["tile_cache"]["dir"] = str(tmp_path / "tiles")

    class Gps:
        source = "sim"

    class Nav:
        provider = "osm"

    client = TestClient(create_app(AppContext(cfg, SharedState(), Gps(), Nav(), None)))
    assert client.get("/api/config").json()["tiles_url"] == "/tiles/{z}/{x}/{y}.png"
    r = client.get("/tiles/16/52234/30780.png")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert client.get("/tiles/2/9/9.png").status_code == 503
    cfg["navigation"]["osm"]["tile_cache"]["enabled"] = False      # tắt: trình duyệt tải thẳng từ OSM
    client = TestClient(create_app(AppContext(cfg, SharedState(), Gps(), Nav(), None)))
    assert client.get("/api/config").json()["tiles_url"].startswith("https://")
