#!/usr/bin/env bash
# MSPilot0001 install (operator-run; never run by CI/agent against production).
# Layout: /opt/MSPilot0001 (code), /var/lib/mspilot (data), /etc/mspilot/mspilot.env
# Defaults avoid HD2LAB service conflicts: bind 127.0.0.1:8000, own user/dir.
set -euo pipefail

PREFIX="${MSP_PREFIX:-/opt/MSPilot0001}"
DATA_DIR="${MSP_DATA_DIR:-/var/lib/mspilot}"
ENV_FILE="${MSP_ENV_FILE:-/etc/mspilot/mspilot.env}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"

echo "Installing MSPilot0001 from $SRC to $PREFIX (data: $DATA_DIR)"
id mspilot >/dev/null 2>&1 || sudo useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin mspilot
sudo mkdir -p "$PREFIX" "$DATA_DIR" "$(dirname "$ENV_FILE")"
sudo rsync -a --delete \
  --exclude .git --exclude data --exclude node_modules --exclude .venv \
  --exclude frontend/dist --exclude __pycache__ \
  "$SRC"/ "$PREFIX"/

# Backend venv (Python >=3.12,<3.13; works on Pi 5 ARM64 and x86_64).
sudo python3 -m venv "$PREFIX/backend/.venv"
sudo "$PREFIX/backend/.venv/bin/pip" install --upgrade pip
sudo "$PREFIX/backend/.venv/bin/pip" install "$PREFIX/backend"

# Frontend static build (Node >= 20, build-time only).
if command -v npm >/dev/null 2>&1; then
  (cd "$PREFIX/frontend" && sudo npm ci && sudo npm run build)
else
  echo "WARNING: npm not found; frontend/dist not built. Build on a Node>=20 machine and copy dist/." >&2
fi

# Config template (never overwrite an existing env file).
if [ ! -f "$ENV_FILE" ]; then
  sudo cp "$SRC/.env.example" "$ENV_FILE"
  sudo chmod 600 "$ENV_FILE"
  echo "Wrote $ENV_FILE from template — review MSP_HOST/MSP_PORT/MSP_DATA_DIR before starting."
fi

sudo chown -R mspilot:mspilot "$DATA_DIR"
sudo cp "$SRC/deploy/mspilot-backend.service" /etc/systemd/system/
sudo systemctl daemon-reload
echo "Installed. Start with: sudo systemctl enable --now mspilot-backend"
echo "Health: curl http://127.0.0.1:8000/api/v1/health"
