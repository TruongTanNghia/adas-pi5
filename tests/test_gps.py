"""Test GPS: lệnh cấu hình u-blox, tự dò cổng/baud (Pi 4 / Pi 5), đo tần số cập nhật, cấu hình theo loại Pi."""
import struct
import time

import pytest

import adas.gps as gpsmod
from adas.config import detect_board, load_config
from adas.gps import (RateMeter, SerialGps, SimGps, candidate_ports, nmea_checksum_ok, nmea_sentence,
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
    assert c["_board"] == "pi4" and c["models"]["objects"]["path"] == "models/yolo26n_320_ncnn_model"
    assert c["models"]["objects"]["imgsz"] == 320 and c["models"]["signs"]["every_n_frames"] == 3
    assert c["web"]["stream_fps"] == 10
    assert c["models"]["signs"]["conf"] == 0.5                     # khoá không có trong profile giữ nguyên
    assert c["models"]["signs"]["imgsz"] == 416                    # Pi 4: model biển báo bản 416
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
