"""GPS: đọc NMEA từ module UART/USB (NEO-6M, NEO-M8N...) hoặc mô phỏng chạy theo tuyến.

Module u-blox gửi vị trí LIÊN TỤC (mặc định 1 lần/giây = 1 Hz). Khi khởi động, chương trình:
  1. tự dò cổng (port: auto) và tốc độ baud có câu NMEA hợp lệ – Pi 4 và Pi 5 đặt UART chân 8/10 ở
     tên thiết bị khác nhau (Pi 4: /dev/serial0; /dev/ttyAMA0 của Pi 4 là Bluetooth);
  2. (ublox.enabled) cấu hình module: chỉ giữ câu RMC + GGA, tần số 5 Hz, chế độ động học "ô tô",
     đổi baud lên 38400 cho đủ băng thông; mất nguồn thì module về mặc định – mỗi lần chạy cấu hình lại.
"""
from __future__ import annotations

import logging
import math
import os
import random
import struct
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, replace

from .geo import haversine_m, interpolate_along

log = logging.getLogger(__name__)

USB_PORTS = ["/dev/ttyACM0", "/dev/ttyUSB0", "/dev/ttyACM1", "/dev/ttyUSB1"]
# UART chân 8 (TXD) / 10 (RXD): Pi 5 -> ttyAMA0 (dtparam=uart0=on); Pi 4/3 -> serial0
UART_PORTS = {"pi5": ["/dev/ttyAMA0", "/dev/serial0"], "default": ["/dev/serial0", "/dev/ttyS0", "/dev/ttyAMA0"]}
BAUDS = [9600, 38400, 115200]


def nmea_checksum_ok(line: str) -> bool:
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return False
    body, _, cs = line[1:].partition("*")
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    try:
        return calc == int(cs[:2], 16)
    except ValueError:
        return False


def nmea_sentence(body: str) -> str:
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return f"${body}*{cs:02X}"


def ubx_packet(cls: int, mid: int, payload: bytes) -> bytes:
    """Gói nhị phân UBX của u-blox (checksum Fletcher-8)."""
    body = bytes([cls, mid]) + struct.pack("<H", len(payload)) + payload
    a = b = 0
    for x in body:
        a = (a + x) & 0xFF
        b = (b + a) & 0xFF
    return b"\xb5\x62" + body + bytes([a, b])


def ublox_setup_commands(rate_hz: float = 5.0, automotive: bool = True) -> list[bytes]:
    """Tắt câu không dùng (GSV/GSA/GLL/VTG), đặt tần số cập nhật, chế độ động học ô tô."""
    cmds = [(nmea_sentence(f"PUBX,40,{m},0,0,0,0,0,0") + "\r\n").encode() for m in ("GSV", "GSA", "GLL", "VTG")]
    meas_ms = int(round(1000.0 / max(0.5, min(10.0, float(rate_hz)))))
    cmds.append(ubx_packet(0x06, 0x08, struct.pack("<HHH", meas_ms, 1, 1)))          # UBX-CFG-RATE
    if automotive:                                                                       # UBX-CFG-NAV5 dynModel=4
        cmds.append(ubx_packet(0x06, 0x24, struct.pack("<HBB", 0x0001, 4, 0) + bytes(32)))
    return cmds


def ublox_baud_command(baud: int) -> bytes:
    """Đổi baud UART1 (vào: UBX+NMEA+RTCM, ra: UBX+NMEA)."""
    return (nmea_sentence(f"PUBX,41,1,0007,0003,{int(baud)},0") + "\r\n").encode()


def candidate_ports(port: str, board: str | None = None, exists=os.path.exists) -> list[str]:
    if port and port != "auto":
        return [port]
    if board is None:
        from .config import detect_board
        board = detect_board()
    seen, out = set(), []
    for p in USB_PORTS + UART_PORTS.get(board, UART_PORTS["default"]):
        real = os.path.realpath(p) if exists(p) else None
        if real and real not in seen:          # serial0 có thể trỏ tới ttyAMA0 -> không thử 2 lần
            seen.add(real)
            out.append(p)
    return out


def plausible(lat: float, lon: float) -> bool:
    """Tọa độ hợp lệ: trong phạm vi Trái Đất và không phải (0, 0) – vị trí rỗng của module chưa định vị."""
    return (math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= 90 and abs(lon) <= 180
            and not (abs(lat) < 1e-6 and abs(lon) < 1e-6))


class FixFilter:
    """Làm sạch vị trí GPS trước khi cảnh báo / dẫn đường / tự học biển dùng tới.

    - Xe đứng yên: GPS vẫn trôi vài mét và báo 1–3 km/h -> giữ nguyên vị trí, hướng, tốc độ 0.
    - Điểm nhảy bất thường (sóng dội nhà cao tầng): xa hơn mức xe có thể đi được -> bỏ; nếu các điểm sau vẫn
      nhất quán ở chỗ mới suốt `jump_hold_s` thì đó là vị trí đúng (vd vừa ra khỏi hầm) -> nhận.
    """

    def __init__(self, stop_kmh=1.5, go_kmh=3.5, leave_m=15.0, jump_margin_m=25.0, jump_hold_s=2.0):
        self.stop_kmh, self.go_kmh, self.leave_m = stop_kmh, go_kmh, leave_m
        self.jump_margin_m, self.jump_hold_s = jump_margin_m, jump_hold_s
        self.jumps = 0                                  # số điểm nhảy đã bỏ
        self.reset()

    def reset(self) -> None:
        self._pos = None
        self._t = 0.0
        self._still = False
        self._cand = None                               # (vị trí, lúc nhận, lúc bắt đầu) của chỗ mới đang nghi ngờ

    def _reach(self, dt: float, kmh: float) -> float:
        return self.jump_margin_m + (kmh / 3.6 + 5.0) * 1.5 * dt

    def update(self, lat: float, lon: float, kmh: float, now: float):
        """-> (lat, lon, đứng yên?) hoặc None nếu điểm này phải bỏ."""
        new = (lat, lon)
        if self._pos is None or now - self._t > 10.0:   # vừa có tín hiệu / mất sóng lâu: không có gì để so
            self._pos, self._t, self._cand, self._still = new, now, None, kmh < self.stop_kmh
            return lat, lon, self._still
        if haversine_m(*self._pos, lat, lon) > self._reach(now - self._t, kmh):
            c = self._cand
            if c is None or haversine_m(*c[0], lat, lon) > self._reach(now - c[1], kmh):
                self._cand = (new, now, now)
                self.jumps += 1
                return None
            self._cand = (new, now, c[2])
            if now - c[2] < self.jump_hold_s:
                self.jumps += 1
                return None
            self._still = False                         # chỗ mới ổn định -> chấp nhận
        self._cand = None
        if self._still:
            if kmh < self.go_kmh and haversine_m(*self._pos, lat, lon) < self.leave_m:
                self._t = now
                return (*self._pos, True)
            self._still = False
        elif kmh < self.stop_kmh:
            self._still = True
        self._pos, self._t = new, now
        return lat, lon, self._still


class RateMeter:
    """Tần số cập nhật vị trí thực tế (Hz) từ thời điểm nhận các câu RMC."""

    def __init__(self, n: int = 11):
        self.ts: deque = deque(maxlen=n)

    def tick(self, now: float) -> None:
        self.ts.append(now)

    def hz(self, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        if len(self.ts) < 2 or now - self.ts[-1] > 3.0:
            return 0.0
        span = self.ts[-1] - self.ts[0]
        return round((len(self.ts) - 1) / span, 1) if span > 0 else 0.0


@dataclass
class GpsFix:
    lat: float = 0.0
    lon: float = 0.0
    speed_kmh: float = 0.0
    heading: float | None = None
    sats: int = 0                 # số vệ tinh đang dùng để định vị (GGA)
    sats_view: int = 0            # số vệ tinh module đang thấy (GSV) – có trước khi fix, để biết anten có bắt sóng không
    hdop: float | None = None
    valid: bool = False
    ts: float = 0.0
    source: str = "none"
    rate_hz: float = 0.0          # tần số cập nhật vị trí đo được
    port: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["age_s"] = round(time.monotonic() - self.ts, 1) if self.ts else None
        for k in ("lat", "lon"):
            d[k] = round(d[k], 6)
        d["speed_kmh"] = round(d["speed_kmh"], 1)
        return d


class BaseGps:
    source = "none"

    def __init__(self):
        self._lock = threading.Lock()
        self._fix = GpsFix(source=self.source)

    def latest(self) -> GpsFix:
        with self._lock:
            f = self._fix
            # quá 3 giây không cập nhật -> coi như mất fix
            if f.valid and time.monotonic() - f.ts > 3.0:
                return GpsFix(**{**asdict(f), "valid": False})
            return f

    def speed_kmh(self) -> float | None:
        f = self.latest()
        return f.speed_kmh if f.valid else None

    def start(self):
        return self

    def stop(self):
        pass


class NullGps(BaseGps):
    source = "none"


class SerialGps(BaseGps):
    """Đọc NMEA (RMC + GGA) qua pyserial: tự dò cổng/baud, cấu hình u-blox, tự kết nối lại khi rút cáp."""
    source = "serial"

    def __init__(self, port: str = "auto", baud: int = 9600, ublox: dict | None = None, board: str | None = None):
        super().__init__()
        self.port_cfg, self.baud_cfg, self.board = port or "auto", int(baud), board
        self.port, self.baud = (None if self.port_cfg == "auto" else self.port_cfg), int(baud)
        self.ublox = {"enabled": False, "rate_hz": 5, "baud": 38400, "automotive": True, **(ublox or {})}
        self.status = "đang tìm GPS"
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="gps", daemon=True)
        self._speed_ema: float | None = None
        self._rate = RateMeter()
        self._sv: dict[str, tuple[int, float]] = {}   # hệ vệ tinh (GP, GL, GA, GB…) -> (số vệ tinh thấy, lúc nhận)
        self._sv_acc: dict[str, int] = {}             # đang đếm dở trong một nhóm câu GSV
        self._filter = FixFilter()
        self.bad_lines = 0                            # câu sai checksum / tọa độ vô lý đã bỏ qua

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._running = False

    def latest(self) -> GpsFix:
        now = time.monotonic()
        with self._lock:
            view = sum(n for n, t in self._sv.values() if now - t < 5.0)
        return replace(super().latest(), rate_hz=self._rate.hz(), port=f"{self.port or '?'}@{self.baud}",
                       sats_view=view)

    # ---------- dò cổng / baud ----------
    probe_s = 2.2   # thời gian chờ câu NMEA khi dò mỗi cặp cổng/baud (module 1 Hz cần > 1 s)

    def _probe(self, serial_mod, port: str, baud: int) -> bool:
        """Có câu NMEA đúng checksum trong probe_s giây không."""
        try:
            with serial_mod.Serial(port, baud, timeout=0.4) as s:
                end = time.monotonic() + self.probe_s
                while time.monotonic() < end and self._running:
                    line = s.readline().decode("ascii", errors="ignore")
                    i = line.find("$")
                    if i >= 0 and nmea_checksum_ok(line[i:]):
                        return True
        except Exception as e:
            log.debug("GPS dò %s@%d: %s", port, baud, e)
        return False

    def _find(self, serial_mod):
        bauds = list(dict.fromkeys([self.baud_cfg, int(self.ublox.get("baud") or 0) or self.baud_cfg] + BAUDS))
        for port in candidate_ports(self.port_cfg, self.board):
            usb = "ttyACM" in port            # GPS USB-CDC: baud không có ý nghĩa
            for baud in (bauds[:1] if usb else bauds):
                if self._probe(serial_mod, port, baud):
                    return port, baud
        return None

    def _configure(self, serial_mod, port: str, baud: int) -> int:
        """Gửi lệnh cấu hình u-blox; trả về baud dùng sau cấu hình."""
        u = self.ublox
        target = int(u.get("baud") or baud)
        change = target != baud and "ttyACM" not in port
        try:
            with serial_mod.Serial(port, baud, timeout=0.5) as s:
                for cmd in ublox_setup_commands(u.get("rate_hz", 5), u.get("automotive", True)):
                    s.write(cmd)
                    s.flush()
                    time.sleep(0.05)
                if change:
                    s.write(ublox_baud_command(target))
                    s.flush()
                    time.sleep(0.3)
        except Exception as e:
            log.warning("GPS: không gửi được lệnh cấu hình (%s)", e)
            return baud
        if change:
            if self._probe(serial_mod, port, target):
                baud = target
            else:
                log.warning("GPS: module không nhận lệnh đổi baud – giữ %d", baud)
        # bật lại câu GSV (số vệ tinh đang thấy) ở tần số thấp: 1 lần/giây, ở 9600 baud 5 giây/lần cho đủ băng thông
        n = max(1, round(float(u.get("rate_hz", 5)))) * (1 if baud >= 38400 else 5)
        try:
            with serial_mod.Serial(port, baud, timeout=0.5) as s:
                s.write((nmea_sentence(f"PUBX,40,GSV,0,{n},0,{n},0,0") + "\r\n").encode())
                s.flush()
        except Exception as e:
            log.debug("GPS: không bật được GSV (%s)", e)
        log.info("GPS u-blox: %s Hz, chỉ RMC+GGA%s, %s @%d", u.get("rate_hz"),
                 ", chế độ ô tô" if u.get("automotive", True) else "", port, baud)
        return baud

    def _loop(self):
        import pynmea2
        import serial

        warned = False
        while self._running:
            found = self._find(serial)
            if not found:
                self.status = "không thấy GPS"
                if not warned:
                    log.warning("GPS: chưa thấy dữ liệu NMEA ở %s – kiểm tra dây TX/RX, nguồn, cấu hình UART "
                                "(Pi 4: GPS ở /dev/serial0). Tiếp tục dò…", self.port_cfg)
                    warned = True
                time.sleep(3.0)
                continue
            warned = False
            port, baud = found
            if self.ublox.get("enabled"):
                baud = self._configure(serial, port, baud)
            self.port, self.baud = port, baud
            try:
                with serial.Serial(port, baud, timeout=1) as ser:
                    log.info("GPS: đọc %s @%d", port, baud)
                    self.status = "đang đọc"
                    last = time.monotonic()
                    while self._running:
                        line = ser.readline().decode("ascii", errors="ignore")
                        i = line.find("$")             # bỏ byte UBX (phản hồi lệnh cấu hình) dính đầu dòng
                        if i >= 0:
                            self.feed(line[i:].strip(), pynmea2)
                            last = time.monotonic()
                        elif time.monotonic() - last > 5.0:
                            raise RuntimeError("5 giây không có dữ liệu")
            except Exception as e:
                self.status = f"lỗi: {e}"
                log.warning("GPS %s lỗi (%s) – dò lại sau 2s", port, e)
                time.sleep(2.0)

    MIN_SATS, MAX_HDOP = 4, 12.0      # dưới mức này vị trí lệch tới cả trăm mét -> coi như chưa định vị

    def feed(self, line: str, pynmea2=None, now: float | None = None) -> None:
        """Xử lý một câu NMEA (tách riêng để test được).

        Chỉ nhận câu đúng checksum: UART bị nhiễu, rơi byte hoặc bị console Linux đọc chung làm câu bị cắt/ghép,
        nếu vẫn đọc sẽ ra tọa độ sai lệch (xe nhảy lung tung, bản đồ trống)."""
        if pynmea2 is None:
            import pynmea2
        if not nmea_checksum_ok(line):
            self.bad_lines += 1
            return
        try:
            msg = pynmea2.parse(line)
        except Exception:
            self.bad_lines += 1
            return
        st = msg.sentence_type
        now = time.monotonic() if now is None else now
        with self._lock:
            f = self._fix
            if st == "RMC":
                self._rate.tick(now)
                valid = getattr(msg, "status", "V") == "A"
                try:
                    lat, lon = float(msg.latitude), float(msg.longitude)
                except (TypeError, ValueError):
                    lat = lon = 0.0
                if valid and not plausible(lat, lon):
                    self.bad_lines += 1
                    valid = False
                if valid and (0 < f.sats < self.MIN_SATS or (f.hdop or 0.0) > self.MAX_HDOP):
                    valid = False
                if valid:
                    spd = float(msg.spd_over_grnd or 0.0) * 1.852
                    good = self._filter.update(lat, lon, spd, now)
                    if good is None:
                        return                         # điểm nhảy: giữ vị trí cũ, quá 3 s thì latest() báo mất fix
                    lat, lon, still = good
                    if still:
                        spd = 0.0
                    self._speed_ema = spd if self._speed_ema is None or still else 0.6 * spd + 0.4 * self._speed_ema
                    heading = f.heading
                    if msg.true_course not in (None, "") and spd > 3.0:
                        heading = float(msg.true_course)
                    self._fix = GpsFix(lat=lat, lon=lon,
                                       speed_kmh=self._speed_ema, heading=heading, sats=f.sats,
                                       hdop=f.hdop, valid=True, ts=now, source=self.source)
                else:
                    self._speed_ema = None
                    self._fix = GpsFix(**{**asdict(f), "valid": False})
            elif st == "GGA":
                try:
                    f.sats = int(msg.num_sats or 0)
                    f.hdop = float(msg.horizontal_dil) if msg.horizontal_dil else None
                except (TypeError, ValueError):
                    pass
            elif st == "GSV":
                try:
                    # Chỉ đếm vệ tinh có sóng (SNR). num_sv_in_view gồm cả vệ tinh tính theo lịch mà không bắt
                    # được, nên trong nhà vẫn ra vài chục, tưởng anten tốt.
                    n = sum(1 for i in range(1, 5) if str(getattr(msg, f"snr_{i}", "") or "").strip("0 "))
                    if int(msg.msg_num or 1) == 1:
                        self._sv_acc[msg.talker] = 0
                    self._sv_acc[msg.talker] = self._sv_acc.get(msg.talker, 0) + n
                    if int(msg.msg_num or 1) >= int(msg.num_messages or 1):
                        self._sv[msg.talker] = (self._sv_acc[msg.talker], time.monotonic())
                except (TypeError, ValueError):
                    pass


class SimGps(BaseGps):
    """GPS giả lập: đứng yên tại sim_start, hoặc chạy dọc tuyến đường đang dẫn đường."""
    source = "sim"

    def __init__(self, start: tuple[float, float], speed_kmh: float = 35.0, noise_m: float = 0.0,
                 hz: float = 5.0):
        super().__init__()
        self.pos = tuple(start)
        self.speed_target = float(speed_kmh)
        self.noise_m = noise_m
        self.hz = hz
        self.route_provider = None   # callable -> (version, points, cum) | None
        self._route_ver = None
        self._s = 0.0
        self._running = True
        self.paused = False
        self._thread = threading.Thread(target=self._loop, name="gps-sim", daemon=True)
        self._fix = GpsFix(lat=start[0], lon=start[1], valid=True, ts=time.monotonic(), sats=9,
                           source=self.source)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._running = False

    def move_to(self, lat: float, lon: float):
        """Đặt xe giả lập ở vị trí khác (vd vị trí GPS thật cuối cùng thay cho sim_start)."""
        self.pos = (float(lat), float(lon))
        with self._lock:
            self._fix = replace(self._fix, lat=self.pos[0], lon=self.pos[1], ts=time.monotonic())

    def set_speed(self, kmh: float):
        self.speed_target = max(0.0, float(kmh))

    def _loop(self):
        dt = 1.0 / self.hz
        heading = 0.0
        while self._running:
            time.sleep(dt)
            route = self.route_provider() if self.route_provider else None
            # tab Camera dừng xe giả lập (không báo quá tốc độ giả); đang dẫn đường thật thì xe vẫn chạy theo tuyến
            speed = 0.0 if self.paused and not route else self.speed_target
            lat, lon = self.pos
            if route:
                ver, pts, cum = route
                if ver != self._route_ver:
                    self._route_ver, self._s = ver, 0.0
                if len(pts) >= 2:
                    self._s = min(cum[-1], self._s + speed / 3.6 * dt)
                    (lat, lon), heading = interpolate_along(pts, cum, self._s)
                    if self._s >= cum[-1]:
                        speed = 0.0
            if self.noise_m > 0:
                lat += random.gauss(0, self.noise_m) / 111_320.0
                lon += random.gauss(0, self.noise_m) / (111_320.0 * math.cos(math.radians(lat)))
            self.pos = (lat, lon)
            with self._lock:
                self._fix = GpsFix(lat=lat, lon=lon, speed_kmh=speed, heading=heading, sats=9, hdop=0.9,
                                   valid=True, ts=time.monotonic(), source=self.source, rate_hz=self.hz,
                                   port="sim")


def make_gps(gps_cfg: dict, override: str | None = None) -> BaseGps:
    kind = override or gps_cfg.get("source", "serial")
    if kind == "sim":
        return SimGps(tuple(gps_cfg["sim_start"]), gps_cfg.get("sim_speed_kmh", 35.0),
                      gps_cfg.get("sim_noise_m", 0.0))
    if kind == "serial":
        return SerialGps(gps_cfg.get("port", "auto"), int(gps_cfg.get("baud", 9600)), gps_cfg.get("ublox"))
    return NullGps()
