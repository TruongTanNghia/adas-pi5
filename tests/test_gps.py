"""Test GPS: lệnh cấu hình u-blox, tự dò cổng/baud (Pi 4 / Pi 5), đo tần số cập nhật, cấu hình theo loại Pi."""
import struct
import time

import pytest

import adas.gps as gpsmod
from adas.config import detect_board, load_config
from adas.gps import (GpsFix, RateMeter, SerialGps, SimGps, candidate_ports, nmea_checksum_ok, nmea_sentence,
                      ubx_packet, ublox_baud_command, ublox_setup_commands)

RMC = nmea_sentence("GNRMC,083559.00,A,1046.78800,N,10641.94000,E,21.60,135.0,011226,,,A")


def test_ublox_commands_match_known_packets():
    # gói chuẩn hay dùng: đặt 5 Hz / 1 Hz, tắt GLL, đổi baud 38400
    assert ubx_packet(0x06, 0x08, struct.pack("<HHH", 200, 1, 1)) == bytes.fromhex("B562060806 00C800010001 00DE6A".replace(" ", ""))
    assert ubx_packet(0x06, 0x08, struct.pack("<HHH", 1000, 1, 1)).hex().upper().endswith("0139")
    assert nmea_sentence("PUBX,40,GLL,0,0,0,0,0,0") == "$PUBX,40,GLL,0,0,0,0,0,0*5C"
    assert ublox_baud_command(38400) == b"$PUBX,41,1,0007,0003,38400,0*20\r\n"
    cmds = ublox_setup_commands(5)
    assert [c[:12] for c in cmds[:4]] == [b"$PUBX,40,GSV", b"$PUBX,40,GSA", b"$PUBX,40,GLL", b"$PUBX,40,VTG"]
    assert cmds[4] == ubx_packet(0x06, 0x08, struct.pack("<HHH", 200, 1, 1))
    assert cmds[5][2:4] == b"\x06\x24" and cmds[5][8] == 4          # CFG-NAV5 dynModel = 4 (ô tô)
    assert len(ublox_setup_commands(10, automotive=False)) == 5


def test_nmea_checksum_and_rate_meter():
    assert nmea_checksum_ok(RMC) and not nmea_checksum_ok(RMC[:-1] + "0") and not nmea_checksum_ok("rác $G")
    r = RateMeter()
    for i in range(11):
        r.tick(100 + i * 0.2)
    assert r.hz(now=102.1) == 5.0
    assert r.hz(now=106.0) == 0.0                                   # > 3 s không có câu mới


def test_candidate_ports_per_board():
    have = {"/dev/serial0", "/dev/ttyAMA0", "/dev/ttyUSB0"}.__contains__
    pi4 = candidate_ports("auto", "pi4", exists=have)
    assert pi4[0] == "/dev/ttyUSB0" and pi4.index("/dev/serial0") < pi4.index("/dev/ttyAMA0")
    pi5 = candidate_ports("auto", "pi5", exists=have)
    assert pi5.index("/dev/ttyAMA0") < pi5.index("/dev/serial0")
    assert candidate_ports("/dev/ttyS0", "pi4") == ["/dev/ttyS0"]  # cấu hình cổng cụ thể -> chỉ thử cổng đó


class FakeModule:
    """Module u-blox giả trên một cổng serial: trả NMEA đúng baud hiện tại, nhận lệnh đổi baud."""

    def __init__(self, port, baud):
        self.port, self.baud, self.writes = port, baud, []
        mod = self

        class Serial:
            def __init__(self, port, baud, timeout=1):
                self.p, self.b = port, baud

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def readline(self):
                if self.p == mod.port and self.b == mod.baud:
                    return b"\xb5\x62\x05\x01" + RMC.encode() + b"\r\n"   # có byte UBX dính đầu dòng
                return b"\x00\xff\x13garbage\r\n"

            def write(self, data):
                mod.writes.append(data)
                if data.startswith(b"$PUBX,41"):
                    mod.baud = int(data.split(b",")[5])

            def flush(self):
                pass

        self.Serial = Serial


def test_autodetect_port_baud_and_configure(monkeypatch):
    fake = FakeModule("/dev/serial0", 9600)                         # Pi 4: GPS nối chân 8/10
    monkeypatch.setattr(gpsmod, "candidate_ports", lambda port, board=None: ["/dev/ttyUSB0", "/dev/serial0"])
    g = SerialGps("auto", 9600, {"enabled": True, "rate_hz": 5, "baud": 38400})
    g.probe_s = 0.05
    assert g._find(fake) == ("/dev/serial0", 9600)
    assert g._configure(fake, "/dev/serial0", 9600) == 38400 and fake.baud == 38400
    assert any(w.startswith(b"\xb5\x62\x06\x08") for w in fake.writes)    # đã gửi CFG-RATE
    # lần chạy sau module còn giữ 38400 (pin nuôi bộ nhớ) -> vẫn dò ra
    assert g._find(fake) == ("/dev/serial0", 38400)
    # không thấy GPS ở đâu
    assert g._find(FakeModule("/dev/khong-co", 9600)) is None


def test_serial_fix_reports_rate_and_port():
    g = SerialGps("/dev/serial0", 38400)
    for _ in range(3):
        g.feed(RMC)
        time.sleep(0.05)
    f = g.latest()
    assert f.valid and f.port == "/dev/serial0@38400" and f.rate_hz > 5
    assert f.to_dict()["rate_hz"] == f.rate_hz
    sim = SimGps((10.0, 106.0), 30, hz=5).start()
    time.sleep(0.5)
    assert sim.latest().rate_hz == 5 and sim.latest().port == "sim"
    sim.stop()


def test_board_detect_and_pi4_profile(tmp_path):
    m = tmp_path / "model"
    m.write_bytes(b"Raspberry Pi 4 Model B Rev 1.4\x00")
    assert detect_board(str(m)) == "pi4"
    m.write_bytes(b"Raspberry Pi 5 Model B Rev 1.0\x00")
    assert detect_board(str(m)) == "pi5"
    assert detect_board(str(tmp_path / "khong-co")) == "other"
    cfg4 = tmp_path / "pi4.yaml"
    cfg4.write_text("board: pi4\n", encoding="utf-8")
    c = load_config(cfg4)
    assert c["_board"] == "pi4" and c["models"]["objects"]["path"] == "models/yolo26n_320_int8_ncnn_model"
    assert c["models"]["objects"]["imgsz"] == 320 and c["models"]["signs"]["every_n_frames"] == 2
    assert c["web"]["stream_fps"] == 10
    assert c["models"]["signs"]["iou"] == 0.5                      # khoá không có trong profile giữ nguyên
    assert c["models"]["signs"]["imgsz"] == 512                    # Pi 4: model biển báo bản 512x352
    cfg5 = tmp_path / "pi5.yaml"
    cfg5.write_text("board: pi5\n", encoding="utf-8")
    assert load_config(cfg5)["models"]["objects"]["path"] == "models/yolo26n_ncnn_model"
    assert c["gps"]["port"] == "auto" and c["gps"]["ublox"]["rate_hz"] == 5


@pytest.mark.parametrize("cfg_file", ["config.yaml"])
def test_repo_config_has_pi4_profile(cfg_file):
    from adas.config import ROOT
    c = load_config(ROOT / cfg_file)
    assert c["profiles"]["pi4"]["models"]["objects"]["path"] == "models/yolo26n_320_ncnn_model"
    assert (ROOT / "models/yolo26n_320_ncnn_model/model.ncnn.param").exists()


# ---------- chống vị trí sai: câu hỏng, tọa độ vô lý, số vệ tinh đang thấy, vị trí cuối khi chưa fix ----------
def test_rejects_corrupted_and_implausible_sentences():
    g = SerialGps("/dev/serial0", 9600)
    broken = RMC.replace("1046.78800", "146.78800")             # rơi 1 byte giữa câu: checksum không khớp
    g.feed(broken)
    g.feed(RMC.split("*")[0])                                    # câu mất đuôi checksum
    assert not g.latest().valid and g.bad_lines == 2
    g.feed(nmea_sentence("GNRMC,083559.00,A,0000.00000,N,00000.00000,E,0.0,,011226,,,A"))   # (0, 0)
    assert not g.latest().valid and g.bad_lines == 3
    g.feed(RMC)
    f = g.latest()
    assert f.valid and abs(f.lat - 10.7798) < 1e-4 and abs(f.lon - 106.699) < 1e-3


def test_satellites_in_view_from_gsv():
    g = SerialGps("/dev/serial0", 9600)
    """Chỉ đếm vệ tinh có sóng; "11 in view" theo lịch vệ tinh thì trong nhà cũng có."""
    g.feed(nmea_sentence("GPGSV,2,1,06,01,40,083,20,02,17,308,,03,07,344,31,04,22,228,"))
    assert g.latest().sats_view == 0                              # nhóm câu chưa đủ
    g.feed(nmea_sentence("GPGSV,2,2,06,05,40,083,18,06,17,308,"))
    g.feed(nmea_sentence("GLGSV,1,1,04,65,30,100,25,66,45,200,,67,10,300,,68,05,050,"))
    f = g.latest()
    assert f.sats_view == 4 and not f.valid and f.to_dict()["sats_view"] == 4


def test_configure_turns_gsv_back_on_at_low_rate():
    fake = FakeModule("/dev/serial0", 9600)
    g = SerialGps("/dev/serial0", 9600, {"enabled": True, "rate_hz": 5, "baud": 38400})
    g.probe_s = 0.05
    assert g._configure(fake, "/dev/serial0", 9600) == 38400
    assert fake.writes[-1] == (nmea_sentence("PUBX,40,GSV,0,5,0,5,0,0") + "\r\n").encode()     # 1 lần/giây ở 5 Hz

    class Stubborn(FakeModule):                                  # module không nhận lệnh đổi baud -> giữ 9600
        def __init__(self, port, baud):
            super().__init__(port, baud)
            base = self.Serial

            class Serial(base):
                def write(self, data):
                    if not data.startswith(b"$PUBX,41"):
                        super().write(data)
            self.Serial = Serial

    slow = Stubborn("/dev/serial0", 9600)
    assert g._configure(slow, "/dev/serial0", 9600) == 9600
    assert slow.writes[-1] == (nmea_sentence("PUBX,40,GSV,0,25,0,25,0,0") + "\r\n").encode()  # 5 giây/lần


def test_state_sends_last_known_position_when_no_fix():
    from adas.state import SharedState
    from adas.web import AppContext

    class Gps:
        fix = GpsFix(valid=False, source="serial")

        def latest(self):
            return self.fix

    class Nav:
        last_pos = (10.8506, 106.7719)

        def snapshot(self):
            return {"status": "idle"}

    class Alerts:
        overspeed = {"level": 0}

        def recent(self, n):
            return []

    gps = Gps()
    ctx = AppContext(load_config(None), SharedState(), gps, Nav(), Alerts())
    assert ctx.snapshot()["gps"]["last"] == [10.8506, 106.7719]
    gps.fix = GpsFix(lat=10.85, lon=106.77, valid=True, source="serial", ts=time.monotonic())
    assert "last" not in ctx.snapshot()["gps"]


# ---------------- lọc vị trí ----------------
def _rmc(lat, lon, kmh, course=90.0):
    from adas.gps import nmea_sentence

    def dm(v, w):
        d = int(v)
        return f"{d:0{w}d}{(v - d) * 60:08.5f}"
    return nmea_sentence(f"GPRMC,120000.00,A,{dm(lat, 2)},N,{dm(lon, 3)},E,{kmh / 1.852:.3f},{course:.1f},141226,,,A")


def _drive(points, gga=None):
    from adas.gps import SerialGps, nmea_sentence
    g = SerialGps(port="x")
    if gga:
        g.feed(nmea_sentence(gga), now=99.9)
    out = []
    for i, (lat, lon, kmh, *c) in enumerate(points):
        g.feed(_rmc(lat, lon, kmh, *(c or [90.0])), now=100.0 + i * 0.2)
        out.append(g._fix)
    return g, out


def test_parked_car_does_not_drift():
    pts = [(10.77, 106.70, 0.4)] + [(10.77 + 0.00002 * (i % 4), 106.70 - 0.00002 * (i % 3), 2.5, i * 40 % 360) for i in range(40)]
    _, fixes = _drive(pts)
    assert len({(f.lat, f.lon) for f in fixes}) == 1 and all(f.speed_kmh == 0 for f in fixes)


def test_car_moves_again_after_stop():
    pts = [(10.77, 106.70, 0.4)] * 5 + [(10.77, 106.70 + 0.00002 * i, 20.0) for i in range(1, 20)]
    _, fixes = _drive(pts)
    assert fixes[-1].lon > 106.7003 and fixes[-1].speed_kmh > 18


def test_single_jump_is_dropped_but_real_relocation_accepted():
    road = [(10.77, 106.70 + 0.00002 * i, 40.0) for i in range(60)]
    road[20] = (10.775, 106.70, 40.0)                              # nhảy 550 m rồi về
    g, fixes = _drive(road)
    assert max(f.lat for f in fixes) < 10.7701 and g._filter.jumps == 1
    moved = road[:10] + [(10.78, 106.71 + 0.00002 * i, 40.0) for i in range(30)]   # ra khỏi hầm ở chỗ khác
    _, fixes = _drive(moved)
    assert fixes[12].lat < 10.7701 and abs(fixes[-1].lat - 10.78) < 1e-5


def test_fast_car_is_not_mistaken_for_jump():
    step = 120 / 3.6 * 0.2 / (111320 * 0.982)
    g, fixes = _drive([(10.77, 106.70 + step * i, 120.0) for i in range(50)])
    assert g._filter.jumps == 0 and abs(fixes[-1].lon - (106.70 + step * 49)) < 1e-5


def test_too_few_satellites_is_not_a_fix():
    p = [(10.77, 106.70, 30.0)]
    assert not _drive(p, "GPGGA,120000,1046.2,N,10642.0,E,1,03,4.0,5,M,,M,,")[1][0].valid
    assert not _drive(p, "GPGGA,120000,1046.2,N,10642.0,E,1,05,20.0,5,M,,M,,")[1][0].valid
    assert _drive(p, "GPGGA,120000,1046.2,N,10642.0,E,1,06,1.5,5,M,,M,,")[1][0].valid
