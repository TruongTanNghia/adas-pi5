#!/usr/bin/env bash
# Cài đặt Thiết bị cảnh báo giao thông (kiểu Vietmap) trên Raspberry Pi 5 (Raspberry Pi OS 64-bit Bookworm/Trixie)
#   chmod +x install.sh && ./install.sh            # cài cơ bản
#   ./install.sh --uart                            # + bật UART cho module GPS nối GPIO14/15
set -euo pipefail
cd "$(dirname "$0")"
GREEN='\033[1;32m'; YEL='\033[1;33m'; NC='\033[0m'
step() { echo -e "\n${GREEN}==> $*${NC}"; }
warn() { echo -e "${YEL}[!] $*${NC}"; }

[[ "$(uname -m)" == "aarch64" ]] || warn "Không phải ARM64 – script viết cho Raspberry Pi OS 64-bit."

step "1/6 Gói hệ thống (camera, âm thanh, giọng đọc dự phòng)"
sudo apt update
sudo apt install -y python3-venv python3-pip python3-picamera2 python3-libcamera rpicam-apps \
    espeak-ng alsa-utils curl

step "2/6 Môi trường Python (.venv, dùng chung picamera2 của hệ thống)"
if [[ ! -d .venv ]]; then
  /usr/bin/python3 -m venv --system-site-packages .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip wheel
pip install -r requirements.txt
python -c "import picamera2" 2>/dev/null && echo "picamera2 OK" || warn "venv không import được picamera2 – sẽ tự dùng rpicam-vid thay thế."

step "3/6 Model nhận diện người/xe/động vật (YOLO26n – NCNN)"
if [[ -f models/yolo26n_ncnn_model/model.ncnn.param ]]; then
  echo "Đã có models/yolo26n_ncnn_model"
else
  python tools/export_models.py || warn "Xuất NCNN lỗi – chương trình sẽ dùng tạm yolo26n.pt (chậm hơn)."
fi
[[ -f models/signs_ncnn_model/model.ncnn.param ]] || warn "Chưa có model biển báo VN – xem training/README.md (tạm dùng biển STOP của COCO; cảnh báo tốc độ/camera vẫn chạy từ CSDL)."

step "4/6 Giọng đọc tiếng Việt (Piper vi_VN-vais1000-medium – đã kèm sẵn trong repo)"
mkdir -p models/voices
if [[ -f models/voices/vi_VN-vais1000-medium.onnx ]]; then
  echo "Đã có models/voices/vi_VN-vais1000-medium.onnx"
else
  python -m piper.download_voices vi_VN-vais1000-medium --download-dir models/voices \
    || warn "Không tải được giọng Piper – sẽ dùng espeak-ng."
fi

step "5/6 Quyền truy cập cổng GPS / camera"
sudo usermod -aG dialout,video "$USER" || true

if [[ "${1:-}" == "--uart" ]]; then
  step "6/6 Bật UART0 (GPIO14 TXD / GPIO15 RXD) cho module GPS"
  CFG=/boot/firmware/config.txt
  sudo raspi-config nonint do_serial_cons 1 || true   # tắt console trên cổng serial
  sudo raspi-config nonint do_serial_hw 0 || true     # bật phần cứng serial
  grep -q "^dtparam=uart0=on" "$CFG" || echo "dtparam=uart0=on" | sudo tee -a "$CFG" >/dev/null
  warn "Cần khởi động lại (sudo reboot). GPS sẽ ở /dev/ttyAMA0."
else
  step "6/6 Bỏ qua cấu hình UART (chạy lại với --uart nếu GPS nối chân GPIO)"
fi

chmod +x run.sh deploy/*.sh 2>/dev/null || true
echo -e "\n${GREEN}Xong!${NC}
  Mô phỏng toàn bộ luồng cảnh báo:  python tools/simulate_drive.py
  Chạy thử không cần camera     :  ./run.sh --source none --gps sim --demo-route
  Nạp camera/biển tốc độ từ OSM :  python tools/import_osm.py --area "Hồ Chí Minh"
  Chạy thật trên xe            :  ./run.sh
  Mở giao diện                 :  http://localhost:8000  (hoặc http://$(hostname -I | awk '{print $1}'):8000 từ điện thoại)
  Tự khởi động khi bật xe      :  ./deploy/setup_autostart.sh"
