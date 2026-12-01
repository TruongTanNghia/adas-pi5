#!/usr/bin/env bash
# Mở giao diện toàn màn hình (Chromium kiosk) sau khi máy chủ sẵn sàng.
URL="${1:-http://localhost:8000}"
for _ in $(seq 1 90); do
  curl -sf "$URL/api/config" >/dev/null && break
  sleep 1
done
BROWSER="$(command -v chromium || command -v chromium-browser)"
exec "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
  --password-store=basic --check-for-update-interval=31536000 \
  --autoplay-policy=no-user-gesture-required "$URL"
