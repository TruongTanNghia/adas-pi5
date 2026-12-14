#!/usr/bin/env bash
# Cài đặt Thiết bị cảnh báo giao thông (kiểu Vietmap) trên Raspberry Pi 5 / Pi 4 (Raspberry Pi OS 64-bit Bookworm/Trixie)
#   chmod +x install.sh && ./install.sh            # cài cơ bản
#   ./install.sh --uart                            # + bật UART cho module GPS nối chân 8 (TXD) / 10 (RXD)
set -euo pipefail
cd "$(dirname "$0")"
GREEN='\033[1;32m'; YEL='\033[1;33m'; NC='\033[0m'
step() { echo -e "\n${GREEN}==> $*${NC}"; }
warn() { echo -e "${YEL}[!] $*${NC}"; }

# Pi 4 chạy Raspberry Pi OS 32-bit vẫn dùng kernel 64-bit (uname -m = aarch64) -> phải xem bitness của hệ điều hành
LITE=0
if [[ "$(getconf LONG_BIT 2>/dev/null)" == "32" ]]; then
  LITE=1
  warn "Hệ điều hành 32-bit ($(dpkg --print-architecture 2>/dev/null || uname -m)): PyTorch/Ultralytics không có bản 32-bit."
  warn "-> Cài BẢN GỌN: GPS + cảnh báo tốc độ/camera phạt nguội + camera + AI (chạy model NCNN bằng ncnn,"
  warn "   không cần PyTorch) + giọng đọc Piper tạo sẵn + giao diện web."
elif [[ "$(uname -m)" != "aarch64" ]]; then
  warn "Không phải ARM64 – script viết cho Raspberry Pi OS 64-bit."
fi
MODEL=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo "không rõ")
echo "Máy: $MODEL"

step "1/6 Gói hệ thống (camera, âm thanh, giọng đọc dự phòng)"
sudo apt update
sudo apt install -y python3-venv python3-pip python3-picamera2 python3-libcamera rpicam-apps \
    espeak-ng alsa-utils curl
if [[ $LITE == 1 ]]; then sudo apt install -y python3-numpy python3-yaml python3-opencv; fi  # OpenCV apt: hiện video camera

step "2/6 Môi trường Python (.venv, dùng chung picamera2 của hệ thống)"
if [[ ! -d .venv ]]; then
  /usr/bin/python3 -m venv --system-site-packages .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip wheel
if [[ $LITE == 1 ]]; then
  pip install -r requirements-lite.txt
  if ! python -c "import cv2, numpy, fastapi, uvicorn, websockets, serial, pynmea2, yaml"; then
    warn "Cài gói Python chưa xong – xem lỗi pip ở trên rồi chạy lại ./install.sh"
    exit 1
  fi
  echo "Python OK (bản gọn 32-bit)"
  # AI nhận diện trên 32-bit: thư viện ncnn có bản ARM 32-bit, chạy thẳng model *_ncnn_model (không PyTorch)
  if pip install ncnn && python -c "import ncnn"; then
    echo "ncnn OK – camera có nhận diện (đèn tín hiệu, biển STOP, người/xe khi bật risk.enabled)"
  else
    warn "Không cài được ncnn – camera chỉ hiện video, không nhận diện"
  fi
else
# PyTorch (ultralytics cần): bản trên PyPI kéo theo vài GB thư viện CUDA (nvidia-*) – vô dụng trên Pi, làm đầy
# thẻ nhớ / cài hỏng giữa chừng (=> thiếu cả cv2, ultralytics). Luôn cài bản CPU từ kho của PyTorch.
TORCH_CPU=https://download.pytorch.org/whl/cpu
if ! python -c "import sys, torch; sys.exit('+cpu' not in torch.__version__)" 2>/dev/null; then
  pip uninstall -y torch torchvision >/dev/null 2>&1 || true
  pip install torch torchvision --index-url "$TORCH_CPU"
fi
NV=$(pip list --format=freeze 2>/dev/null | grep -i '^nvidia-' | cut -d= -f1 || true)
if [[ -n "$NV" ]]; then
  echo "Gỡ thư viện CUDA thừa từ lần cài trước: $(echo $NV | tr '\n' ' ')"
  # shellcheck disable=SC2086
  pip uninstall -y $NV >/dev/null || true
  pip cache remove 'nvidia*' >/dev/null 2>&1 || true
fi
pip install -r requirements.txt
if ! python -c "import cv2, numpy, torch, ultralytics, ncnn, fastapi, uvicorn, serial, pynmea2, yaml" ; then
  warn "Cài gói Python chưa xong – xem lỗi pip ở trên (thường do mất mạng / đầy thẻ nhớ: df -h /),"
  warn "rồi chạy lại ./install.sh. Dọn bộ nhớ đệm pip nếu thiếu chỗ:  .venv/bin/pip cache purge"
  exit 1
fi
python -c "import cv2, torch; print(f'Python OK: opencv {cv2.__version__}, torch {torch.__version__}')"
fi
python -c "import picamera2" 2>/dev/null && echo "picamera2 OK" || warn "venv không import được picamera2 – sẽ tự dùng rpicam-vid thay thế."

step "3/6 Model nhận diện người/xe/động vật (YOLO26n – NCNN)"
if [[ $LITE == 1 ]]; then
  echo "Dùng model NCNN có sẵn trong repo (models/yolo26n_320_ncnn_model) – không cần xuất lại"
elif [[ -f models/yolo26n_ncnn_model/model.ncnn.param ]]; then
  echo "Đã có models/yolo26n_ncnn_model"
else
  python tools/export_models.py || warn "Xuất NCNN lỗi – chương trình sẽ dùng tạm yolo26n.pt (chậm hơn)."
fi
if [[ $LITE == 0 && "$MODEL" != *"Raspberry Pi 5"* && ! -f models/yolo26n_320_ncnn_model/model.ncnn.param ]]; then
  python tools/export_models.py --name yolo26n_320 --imgsz 320 || warn "Xuất model 320 cho Pi 4 lỗi."
fi
[[ $LITE == 1 || -f models/signs_ncnn_model/model.ncnn.param ]] || warn "Chưa có model biển báo VN – xem training/README.md (tạm dùng biển STOP của COCO; cảnh báo tốc độ/camera vẫn chạy từ CSDL)."

step "4/6 Giọng đọc tiếng Việt (Piper vi_VN-vais1000-medium – đã kèm sẵn trong repo)"
mkdir -p models/voices
if [[ $LITE == 1 ]]; then
  echo "Bản gọn 32-bit: dùng giọng Piper đọc sẵn (models/voices/vi_pack.zip), espeak-ng chỉ đọc tên đường lạ"
elif [[ -f models/voices/vi_VN-vais1000-medium.onnx ]]; then
  echo "Đã có models/voices/vi_VN-vais1000-medium.onnx"
else
  python -m piper.download_voices vi_VN-vais1000-medium --download-dir models/voices \
    || warn "Không tải được giọng Piper – sẽ dùng espeak-ng."
fi

step "5/6 Quyền truy cập cổng GPS / camera"
sudo usermod -aG dialout,video "$USER" || true

if [[ "${1:-}" == "--uart" ]]; then
  step "6/6 Bật UART chân 8 (GPIO14 TXD) / chân 10 (GPIO15 RXD) cho module GPS"
  CFG=/boot/firmware/config.txt
  [[ -f "$CFG" ]] || CFG=/boot/config.txt               # Raspberry Pi OS cũ (Bullseye)
  sudo raspi-config nonint do_serial_cons 1 || true   # tắt console trên cổng serial
  sudo raspi-config nonint do_serial_hw 0 || true     # bật phần cứng serial (enable_uart=1)
  if [[ "$MODEL" == *"Raspberry Pi 5"* ]]; then
    grep -q "^dtparam=uart0=on" "$CFG" || echo "dtparam=uart0=on" | sudo tee -a "$CFG" >/dev/null
    warn "Cần khởi động lại (sudo reboot). GPS sẽ ở /dev/ttyAMA0."
  else
    # Pi 4/3: UART chuẩn (PL011, /dev/ttyAMA0) mặc định dành cho Bluetooth, chân 8/10 chỉ có mini-UART
    # (tốc độ phụ thuộc xung GPU, dễ mất dữ liệu). Chuyển PL011 sang chân 8/10 và tắt Bluetooth onboard.
    grep -q "^enable_uart=1" "$CFG" || echo "enable_uart=1" | sudo tee -a "$CFG" >/dev/null
    grep -q "^dtoverlay=disable-bt" "$CFG" || echo "dtoverlay=disable-bt" | sudo tee -a "$CFG" >/dev/null
    sudo systemctl disable hciuart 2>/dev/null || true
    warn "Cần khởi động lại (sudo reboot). GPS sẽ ở /dev/serial0 (= /dev/ttyAMA0)."
    warn "Bluetooth onboard đã tắt – dùng loa qua jack 3.5 mm, USB hoặc HDMI."
  fi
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
