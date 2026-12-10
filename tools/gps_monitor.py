"""Kiểm tra module GPS – vị trí có cập nhật liên tục không, bao nhiêu lần/giây.

    python tools/gps_monitor.py                  # tự dò cổng + baud, cấu hình u-blox 5 Hz như chương trình chính
    python tools/gps_monitor.py --no-config      # giữ nguyên cấu hình module (mặc định u-blox: 1 Hz)
    python tools/gps_monitor.py --rate 10        # thử tần số khác (giới hạn tối đa tuỳ module – xem datasheet)
    python tools/gps_monitor.py --raw            # in câu NMEA thô
    python tools/gps_monitor.py --port /dev/serial0 --baud 9600

Lần đầu bật ngoài trời, module cần 30 giây – vài phút để bắt vệ tinh (đèn PPS trên module nhấp nháy = đã fix).
Cột "Hz" là số vị trí mới nhận được mỗi giây: ~1 khi chưa cấu hình, ~5 sau khi cấu hình.
"vệ tinh dùng/thấy": thấy dưới 4 hoặc dùng 0 -> anten chưa nhìn thấy trời (trong nhà), đưa ra ngoài trời.
"câu lỗi" tăng liên tục -> dây/UART nhiễu hoặc console Linux còn bật trên cổng serial (./install.sh --uart rồi reboot).
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.config import load_config  # noqa: E402
from adas.gps import SerialGps, candidate_ports  # noqa: E402


def main():
    cfg = load_config(ROOT / "config.yaml")
    g = cfg["gps"]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=g.get("port", "auto"))
    ap.add_argument("--baud", type=int, default=g.get("baud", 9600))
    ap.add_argument("--rate", type=float, default=g.get("ublox", {}).get("rate_hz", 5))
    ap.add_argument("--no-config", action="store_true", help="không gửi lệnh cấu hình u-blox")
    ap.add_argument("--raw", action="store_true", help="in câu NMEA thô")
    a = ap.parse_args()

    ublox = dict(g.get("ublox") or {}, rate_hz=a.rate, enabled=not a.no_config)
    print(f"Máy: {cfg['_board']} · cổng thử: {', '.join(candidate_ports(a.port)) or '(không có cổng serial nào)'}")
    gps = SerialGps(a.port, a.baud, ublox)
    if a.raw:
        import serial
        found = gps._find(serial)
        if not found:
            sys.exit("Không thấy câu NMEA ở cổng nào – kiểm tra dây TX↔RX, nguồn, cấu hình UART (xem README).")
        port, baud = found
        if ublox["enabled"]:
            baud = gps._configure(serial, port, baud)
        print(f"== {port} @{baud} ==")
        with serial.Serial(port, baud, timeout=1) as s:
            while True:
                print(s.readline().decode("ascii", errors="ignore").rstrip())
    gps.start()
    print("Đang dò GPS… (Ctrl+C để thoát)")
    while True:
        f = gps.latest()
        state = "FIX" if f.valid else ("chưa fix" if f.rate_hz else gps.status)
        print(f"\r[{state:10s}] {f.port:<22s} {f.rate_hz:4.1f} Hz  {f.lat:.6f}, {f.lon:.6f}  {f.speed_kmh:5.1f} km/h  "
              f"hướng {f.heading or 0:5.1f}°  vệ tinh dùng {f.sats:2d}/thấy {f.sats_view:2d}  hdop {f.hdop or 0:.1f}  "
              f"câu lỗi {gps.bad_lines}   ", end="", flush=True)
        time.sleep(0.5)


if __name__ == "__main__":
    main()
