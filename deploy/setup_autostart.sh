#!/usr/bin/env bash
# Bật tự khởi động: chương trình chạy nền (systemd --user) + màn hình kiosk khi vào desktop.
# Yêu cầu: dự án nằm ở ~/adas-pi5, Raspberry Pi OS desktop bật tự đăng nhập (raspi-config > System > Boot/Auto login).
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "$DIR" != "$HOME/adas-pi5" ]]; then
  echo "Hãy đặt dự án ở $HOME/adas-pi5 (hiện tại: $DIR) hoặc sửa WorkingDirectory trong deploy/adas.service"
  exit 1
fi
mkdir -p ~/.config/systemd/user
cp "$DIR/deploy/adas.service" ~/.config/systemd/user/adas.service
systemctl --user daemon-reload
systemctl --user enable --now adas.service
sudo loginctl enable-linger "$USER"

# labwc (mặc định từ Bookworm cuối 2024 & Trixie)
AUTOSTART=~/.config/labwc/autostart
mkdir -p "$(dirname "$AUTOSTART")"
LINE="$DIR/deploy/kiosk.sh &"
grep -qF "$LINE" "$AUTOSTART" 2>/dev/null || echo "$LINE" >> "$AUTOSTART"

echo "Đã bật. Xem log:  journalctl --user -u adas -f
Tắt tự khởi động: systemctl --user disable --now adas && sed -i '\\#kiosk.sh#d' $AUTOSTART"
