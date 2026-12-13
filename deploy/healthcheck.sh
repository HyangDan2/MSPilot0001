#!/usr/bin/env bash
# MSPilot0001 health check: exit 0 only when /api/v1/health reports ok.
set -euo pipefail

HOST="${MSP_HOST:-127.0.0.1}"
PORT="${MSP_PORT:-8000}"
URL="http://$HOST:$PORT/api/v1/health"

for attempt in 1 2 3 4 5; do
  if body="$(curl -fsS --max-time 5 "$URL" 2>/dev/null)"; then
    echo "$body"
    echo "$body" | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"' && exit 0
  fi
  sleep 2
done
echo "UNHEALTHY: $URL did not report ok" >&2
exit 1
