#!/usr/bin/env bash
# MSPilot0001 update: backup first, sync code, reinstall, restart, health-check.
# Rollback: restore the backup (deploy/restore.sh) and re-run install.sh
# from the previous release bundle.
set -euo pipefail

PREFIX="${MSP_PREFIX:-/opt/MSPilot0001}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"

"$SRC/deploy/backup.sh"
sudo systemctl stop mspilot-backend || true
MSP_PREFIX="$PREFIX" "$SRC/deploy/install.sh"
sudo systemctl start mspilot-backend
"$SRC/deploy/healthcheck.sh"
echo "Update complete."
