# DEPLOYMENT_GUIDE.md — MSPilot0001 (PoC B0.1)

Applies to Raspberry Pi 5 (4 GB / 8 GB) and general Linux. **Actual
production-server deployment only after PO approval** — this guide covers
the PoC install/run procedure on a machine the operator controls.

## 1. Requirements

| Item | Requirement |
|---|---|
| OS | Linux (Debian/Ubuntu/Raspberry Pi OS, 64-bit) |
| Python | ≥ 3.12, < 3.13 |
| Node.js | ≥ 20 (frontend build only) |
| RAM | 4 GB minimum (PoC workload; see ARCHITECTURE.md §9 / Gate A §7) |
| Disk | 1 GB free (PoC mock data is < 50 MB for 30 days × 50 instruments) |
| Network | None required at run time (Mock provider). Outbound access only to install dependencies. |

No database server, broker, or GPU is required. No credentials are needed
for B0.1 (Mock provider only).

## 2. Install

```bash
# 1. Clone (once the repository exists — see README)
git clone https://github.com/HyangDan2/MSPilot0001.git
cd MSPilot0001
git checkout beta

# 2. Backend
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 3. Frontend
cd ../frontend
npm install
npm run build        # produces frontend/dist, served by the backend

# 4. Configuration
cp ../.env.example ../.env
# Edit .env: MSP_HOST, MSP_PORT, MSP_DATA_DIR (default ./data, outside the repo)
```

## 3. Run

```bash
# Development
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Production-style (single process)
MSP_DATA_DIR=/var/lib/mspilot .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` for the dashboard. Health:
`curl http://127.0.0.1:8000/api/v1/health`.

Seed demo data (Mock, 70 weekdays from 2026-09-01, both strategies,
backtests, dataset snapshot):

```bash
cd backend && MSP_DATA_DIR=../data .venv/bin/python scripts/seed_e2e.py
```

## 4. systemd service

`deploy/mspilot-backend.service` (copy to `/etc/systemd/system/`, edit
`User`, `WorkingDirectory`, `Environment=MSP_DATA_DIR=...`, then
`systemctl daemon-reload && systemctl enable --now mspilot-backend`):

```ini
[Unit]
Description=MSPilot0001 KRX Quant Server (PoC B0.1)
After=network.target

[Service]
Type=simple
User=mspilot
WorkingDirectory=/opt/MSPilot0001/backend
Environment=MSP_DATA_DIR=/var/lib/mspilot
ExecStart=/opt/MSPilot0001/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5
# Graceful shutdown: SIGTERM stops the scheduler and the worker cleanly.
KillSignal=SIGTERM
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

A second unit is not needed: the backend serves the frontend build
statically. To serve the frontend behind nginx instead, point nginx at
`frontend/dist` and proxy `/api` to `127.0.0.1:8000`.

## 5. Data directory

`MSP_DATA_DIR` holds everything (default `./data`, git-ignored):

```text
<MSP_DATA_DIR>/
├── duckdb/mspilot.duckdb   # analytical store (bars, features, signals, backtests)
├── meta.sqlite             # metadata store (WAL mode)
├── meta.sqlite-wal
└── datasets/<id>.parquet   # immutable snapshots, SHA-256 recorded in SQLite
```

Back up the whole directory to preserve state. To reset the PoC, stop the
service and delete the directory (all data is regenerable Mock data).

## 6. Health check & logs

- Liveness: `GET /api/v1/health` → `status: ok` when DuckDB + SQLite respond.
- Logs: structured stdout from uvicorn (`%(asctime)s %(levelname)s %(name)s %(message)s`).
  With systemd: `journalctl -u mspilot-backend -f`. Rotate via journald or
  logrotate; no log files are written by the app itself.
- Job states are visible in the dashboard (Data Manager) and via
  `GET /api/v1/jobs`. Jobs left `running` at a restart are marked
  `interrupted` on the next startup and can be re-submitted.

## 7. Graceful shutdown & restart

SIGTERM (systemd stop) shuts down the scheduler first, then the worker
(`cancel_futures=True`), then closes the stores. In-flight jobs become
`interrupted` and are recoverable. Restarting re-registers schedules from
the persisted schedule table, not from memory.

## 8. Security notes (PoC)

- Bind to `127.0.0.1` by default; do not expose the port publicly without
  adding authentication (none exists in B0.1).
- Never commit `.env` or the data directory. Provider credentials are
  supplied only via environment / secret store at run time.
- External realtime APIs are never called without credentials.
