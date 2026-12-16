#!/usr/bin/env sh
set -eu
HOST="${HOST:-127.0.0.1}"
case "$HOST" in
  127.0.0.1|localhost|::1) ;;
  *)
    if [ "${ENV:-dev}" != "prod" ] && [ "${AUTH_REQUIRED:-false}" != "true" ]; then
      echo "refusing to bind $HOST without AUTH_REQUIRED=true or ENV=prod" >&2
      exit 1
    fi
    ;;
esac
exec python -m uvicorn backend.app:app \
  --host "$HOST" \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}"
