#!/usr/bin/env bash
# Chạy chương trình trong venv. Mọi tham số được chuyển cho adas.main (xem: ./run.sh --help)
cd "$(dirname "$0")"
# shellcheck disable=SC1091
[[ -f .venv/bin/activate ]] && source .venv/bin/activate
# Đặt API key ở file .env (không commit):  GOOGLE_ROUTES_API_KEY=...  GOOGLE_MAPS_JS_KEY=...
if [[ -f .env ]]; then set -a; source .env; set +a; fi
exec python -m adas.main "$@"
