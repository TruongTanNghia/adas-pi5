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

# Màn hình kiosk – cài cho cả 3 kiểu desktop của Raspberry Pi OS (chỉ kiểu đang dùng mới chạy):
# labwc (mặc định từ Bookworm cuối 2024 & Trixie, cả Pi 4 lẫn Pi 5)
AUTOSTART=~/.config/labwc/autostart
mkdir -p "$(dirname "$AUTOSTART")"
LINE="$DIR/deploy/kiosk.sh &"
grep -qF "$LINE" "$AUTOSTART" 2>/dev/null || echo "$LINE" >> "$AUTOSTART"

# wayfire (Bookworm bản cũ hơn, hay gặp trên Pi 4)
WAYFIRE=~/.config/wayfire.ini
if [[ -f "$WAYFIRE" ]] && ! grep -qF "deploy/kiosk.sh" "$WAYFIRE"; then
  if grep -q "^\[autostart\]" "$WAYFIRE"; then
    sed -i "/^\[autostart\]/a adas_kiosk = $DIR/deploy/kiosk.sh" "$WAYFIRE"
  else
    printf '\n[autostart]\nadas_kiosk = %s/deploy/kiosk.sh\n' "$DIR" >> "$WAYFIRE"
  fi
fi

# X11 / LXDE (khi chọn X11 trong raspi-config)
LXDE=~/.config/lxsession/LXDE-pi/autostart
if [[ -d /etc/xdg/lxsession/LXDE-pi ]]; then
  mkdir -p "$(dirname "$LXDE")"
  [[ -f "$LXDE" ]] || cp /etc/xdg/lxsession/LXDE-pi/autostart "$LXDE" 2>/dev/null || true
  grep -qF "deploy/kiosk.sh" "$LXDE" 2>/dev/null || echo "@$DIR/deploy/kiosk.sh" >> "$LXDE"
fi

echo "Đã bật. Xem log:  journalctl --user -u adas -f
Tắt tự khởi động: systemctl --user disable --now adas && sed -i '\\#kiosk.sh#d' $AUTOSTART $WAYFIRE $LXDE 2>/dev/null"
