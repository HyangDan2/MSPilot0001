#!/usr/bin/env bash
# Build the MSPilot0001 Linux release bundle (source + docs + deploy scripts).
# The frontend static build is included when frontend/dist exists; otherwise
# build it first (cd frontend && npm ci && npm run build).
# No data, credentials, venv, or node_modules ever enter the bundle.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(grep -m1 '^version' "$ROOT/backend/pyproject.toml" | cut -d'"' -f2)"
OUT="${1:-$ROOT/dist-bundle/MSPilot0001-$VERSION.tar.gz}"
mkdir -p "$(dirname "$OUT")"

tar -czf "$OUT" -C "$ROOT" \
  --exclude .git --exclude data --exclude node_modules --exclude .venv \
  --exclude __pycache__ --exclude .ruff_cache --exclude .pytest_cache \
  --exclude dist-bundle --exclude '*.duckdb*' --exclude '*.sqlite*' \
  --exclude '.vault_key' --exclude '.env' --exclude '.env.local' --exclude '.env.production' \
  --exclude 'meta.sqlite*' --exclude '*.parquet' \
  .
sha256sum "$OUT" > "$OUT.sha256"
echo "Bundle: $OUT"
cat "$OUT.sha256"
