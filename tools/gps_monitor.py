"""Kiểm tra module GPS:  python tools/gps_monitor.py [--port /dev/ttyAMA0] [--baud 9600] [--raw]

Lần đầu bật ngoài trời, module cần 30 giây – vài phút để bắt vệ tinh (đèn PPS trên module nhấp nháy = đã fix).
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.config import load_config  # noqa: E402
from adas.gps import SerialGps  # noqa: E402


def main():
    cfg = load_config(ROOT / "config.yaml")["gps"]
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=cfg["port"])
    ap.add_argument("--baud", type=int, default=cfg["baud"])
    ap.add_argument("--raw", action="store_true", help="in câu NMEA thô")
    a = ap.parse_args()
    if a.raw:
        import serial
        with serial.Serial(a.port, a.baud, timeout=1) as s:
            while True:
                print(s.readline().decode("ascii", errors="ignore").rstrip())
    g = SerialGps(a.port, a.baud).start()
    print(f"Đang đọc {a.port} @{a.baud} (Ctrl+C để thoát)")
    while True:
        f = g.latest()
        state = "FIX" if f.valid else "chưa fix"
        print(f"\r[{state:8s}] {f.lat:.6f}, {f.lon:.6f}  {f.speed_kmh:5.1f} km/h  hướng {f.heading or 0:5.1f}°  "
              f"vệ tinh {f.sats:2d}  hdop {f.hdop or 0:.1f}   ", end="", flush=True)
        time.sleep(1)


if __name__ == "__main__":
    main()
