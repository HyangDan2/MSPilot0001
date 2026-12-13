#!/usr/bin/env bash
# MSPilot0001 restore from a backup.sh tarball (rollback path).
# Usage: deploy/restore.sh /var/backups/mspilot/mspilot-data-YYYYMMDD-HHMMSS.tar.gz
set -euo pipefail

DATA_DIR="${MSP_DATA_DIR:-/var/lib/mspilot}"
ARCHIVE="${1:?usage: restore.sh <backup.tar.gz>}"

# Safety guards (independent QA P2-2): refuse dangerous data dirs and
# archives containing absolute or parent-traversing paths.
case "$DATA_DIR" in
  /|/etc|/etc/*|/usr|/usr/*|/var|/home|/root|/opt|/boot|/sys|/proc)
    echo "REFUSING: MSP_DATA_DIR=$DATA_DIR is a system path" >&2; exit 1 ;;
esac
case "$DATA_DIR" in
  *mspilot*) ;;
  *) echo "REFUSING: MSP_DATA_DIR=$DATA_DIR does not look like an MSPilot data dir (must contain 'mspilot'); set MSP_RESTORE_FORCE=1 to override" >&2
     [ "${MSP_RESTORE_FORCE:-}" = "1" ] || exit 1 ;;
esac
if tar -tzf "$ARCHIVE" | grep -qE '^(/|\.\./|.*/\.\./)'; then
  echo "REFUSING: archive contains absolute or traversing paths" >&2; exit 1
fi
if [ -f "$ARCHIVE.sha256" ]; then
  (cd "$(dirname "$ARCHIVE")" && sha256sum -c "$(basename "$ARCHIVE").sha256")
fi
sudo systemctl stop mspilot-backend || true
sudo rm -rf "$DATA_DIR"
sudo mkdir -p "$(dirname "$DATA_DIR")"
sudo tar -xzf "$ARCHIVE" -C "$(dirname "$DATA_DIR")"
sudo chown -R mspilot:mspilot "$DATA_DIR"
sudo systemctl start mspilot-backend
"$(dirname "$0")/healthcheck.sh"
echo "Restore complete from $ARCHIVE"
