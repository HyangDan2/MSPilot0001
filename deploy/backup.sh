#!/usr/bin/env bash
# MSPilot0001 backup: data dir (DuckDB + SQLite WAL + Parquet datasets +
# vault key file) into a timestamped tar.gz. Stop the service first for a
# fully consistent copy, or accept WAL-consistent SQLite + DuckDB checkpoint
# semantics on a live copy.
set -euo pipefail

DATA_DIR="${MSP_DATA_DIR:-/var/lib/mspilot}"
BACKUP_DIR="${MSP_BACKUP_DIR:-/var/backups/mspilot}"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="$BACKUP_DIR/mspilot-data-$STAMP.tar.gz"

sudo mkdir -p "$BACKUP_DIR"
sudo tar -czf "$OUT" -C "$(dirname "$DATA_DIR")" "$(basename "$DATA_DIR")"
sudo sha256sum "$OUT" | sudo tee "$OUT.sha256" > /dev/null
echo "Backup written: $OUT"
cat "$OUT.sha256"
