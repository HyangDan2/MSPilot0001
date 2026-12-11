# ARCHITECTURE.md — MSPilot0001 KRX Quantitative Analysis Server

- Version: B0.1 (Gate A approved 2026-12-11; Gate B implementation complete, see QA_REPORT.md)
- Date: 2026-12-11
- Status: **Implemented — Gate A approved, TASK-02–07 complete.** Backend (`backend/app/`), frontend (`frontend/src/`), and the full Mock end-to-end flow are implemented and verified per QA_REPORT.md (G11 desktop/mobile browser verification BLOCKED — environment limitation, see QA report).

## 1. Principles

1. **Server-side processing** — all collection, storage, and computation run on the server; the browser is a dashboard only.
2. **Modular monolith** — one backend service, internally split into engines and provider adapters with strict module boundaries. No microservices in B0.1.
3. **Event-driven processing** — a lightweight in-process dispatcher; no separate message broker.
4. **Scheduled execution** — APScheduler drives collection and periodic analysis.
5. **Provider-independent architecture** — every data provider implements one common interface; the engines never call a provider directly.
6. **Point-in-time data management** — every observation carries event / received / available timestamps; features and backtests may only use data that was actually available at the decision time.
7. **Reproducible backtesting** — fixed dataset + fixed code version + fixed config + fixed seed ⇒ identical result.
8. **Fail-closed validation** — on missing data, ambiguous timestamps, or failed validation, the system withholds the result and records the reason instead of guessing.
9. **Single Source of Truth** — one canonical market-data store; derived data is always traceable to its source dataset and code version.

## 2. Target architecture

```text
MSPilot Quant Server
│
├── Frontend (React + TS + Vite)
│   ├── Overview      — server status, collection status, active strategies,
│   │                   running jobs, recent results
│   ├── Market        — instrument search, candlestick chart, volume, indicators
│   ├── Screener      — multi-instrument filter, signal/score sort, per-strategy search
│   ├── Strategy      — enable/disable, parameters, run analysis
│   ├── Backtest      — period/instruments, strategy, costs, graphs + trade list
│   ├── Data Manager  — provider status, collection range, datasets,
│   │                   missing/quality checks, collection progress
│   └── Settings      — providers, schedules, retention, display
│
└── Backend (Python + FastAPI, single service)
    ├── API Router        — REST + SSE endpoints
    ├── Event Dispatcher  — in-process, durable event log in SQLite
    ├── Scheduler         — APScheduler (collection, periodic analysis)
    ├── Job Manager       — job lifecycle: queued/running/progress/done/failed/cancelled
    │
    ├── Engines
    │   ├── Data Engine      — ingestion, validation, dedup, storage
    │   ├── Feature Engine   — point-in-time features from closed bars
    │   ├── Intraday Engine  — 1·5-min bar analysis (Strategy A/B on intraday)
    │   ├── Swing Engine     — session-close analysis (Strategy A/B on daily)
    │   ├── Backtest Engine  — simulation on fixed datasets
    │   └── Ranking Engine   — score/signal ranking per strategy version
    │
    ├── Provider Adapters (common interface; B0.1 implements Mock only)
    │   ├── Mock Provider    — deterministic synthetic KRX-like data (B0.1, real)
    │   ├── KIS Adapter      — interface + connection config only (B0.1)
    │   ├── Kiwoom Adapter   — interface + connection config only (B0.1)
    │   ├── KRX Adapter      — interface + connection config only (B0.1)
    │   └── DART Adapter     — interface + connection config only (B0.1)
    │
    └── Storage
        ├── DuckDB   — analytical store (bars, features, backtest outputs)
        ├── SQLite   — metadata store, WAL mode (jobs, datasets, quality issues, events)
        └── Parquet  — dataset snapshots (immutable, SHA-256 verified)
```

The backend runs as **one service**; long computations run in the single managed
background worker, never on the API request path. Unimplemented providers and
engines are never shown as complete.

## 3. Runtime design — events

Dispatcher events (all recorded in the SQLite event log):

```text
market.data.received   market.bar.closed      market.session.closed
feature.updated        strategy.evaluated     ranking.updated
job.started            job.progress           job.completed        job.failed
```

Execution policy:

| Work | Trigger |
|---|---|
| Quote collection | Schedule / Manual |
| Feature generation | Bar Closed |
| Intraday analysis | 1·5-min bar close |
| Swing analysis | Session close |
| Instrument ranking | Strategy evaluation complete |
| Backtest | Manual job |
| Dashboard update | SSE |

Failure handling (TASK-03, implemented):

- **Duplicate runs** — job identity key `(job_type, target, window)`; a second
  request for an already-running identical job returns the existing job instead
  of starting a duplicate.
- **Server restart** — jobs in `running` at shutdown are marked `interrupted`
  on restart and can be resumed or re-run from their last checkpoint; the
  scheduler re-registers from persisted schedules, not from memory.
- **Job failure** — failure reason + partial outputs are recorded; failed jobs
  never silently produce partial results as final.
- **Cancellation** — cancel is cooperative: the worker checks the cancel flag
  between units of work and stops cleanly, recording `cancelled`.

## 4. Storage design

| Store | Role | Rules |
|---|---|---|
| **DuckDB** | Analytical store: bars, features, signals, backtest outputs | All writes go through **one managed write path** in the Data Engine. No direct writes from engines, adapters, or the API layer. |
| **SQLite (WAL)** | Metadata: instruments, jobs, datasets, quality issues, event log, schedules | Single-writer discipline via the Job Manager / Data Engine; WAL mode for concurrent readers. |
| **Parquet** | Immutable dataset snapshots | Written once per dataset version; SHA-256 recorded in SQLite; never modified in place — a correction creates a new revision. |

Point-in-time rules (adopted from the reference project's verification
discipline; see `docs/REFERENCE_ANALYSIS.md`):

- Every observation stores `event_ts` (when it happened), `received_ts`
  (when the server received it), and `available_ts` (when it became usable
  for decisions). `available_ts` is NULL until actually confirmed.
- Features and signals may only use observations with
  `available_ts <= decision_time`. A bar's close value may never be used to
  execute on the same bar.
- 5-minute bars are aggregated only from **completed** 1-minute bars inside
  KRX session boundaries; incomplete and missing intervals are distinguished.
- Source quotes and derived data are stored separately; derived rows always
  reference their input `dataset_id` and code version.
- Dedup: `(instrument_id, interval, bar_start, provider, revision)` plus
  content hash — re-ingesting identical content inserts nothing; changed
  content creates a new revision, never an overwrite.
- Timestamps stored in UTC; trading day and display in Asia/Seoul.
- Prices/amounts are exact decimals with explicit units; volumes are
  integers; codes are strings preserving leading zeros.

## 5. Data flow (Gate B target)

```text
Mock Market Data
  → Data Ingestion (provider interface → validation → dedup)
  → Storage (DuckDB + SQLite + Parquet snapshot)
  → Feature Generation (on bar.closed, point-in-time only)
  → Strategy Evaluation (Momentum / Mean Reversion, versioned)
  → Ranking / Backtest (fixed dataset, reproducible)
  → Web Dashboard (REST + SSE)
```

## 6. API surface (implemented; specified in API_SPEC.md)

- `GET /api/v1/health` — liveness + dependency status.
- `GET /api/v1/instruments`, `GET /api/v1/instruments/{id}/bars` — instruments and bars.
- `POST /api/v1/jobs/collection`, `POST /api/v1/jobs/backtest` — job submission.
- `GET /api/v1/jobs/{id}` — job status and progress.
- `GET /api/v1/strategies`, `POST /api/v1/strategies/{id}/evaluate` — strategies.
- `GET /api/v1/datasets`, `GET /api/v1/datasets/{id}` — dataset snapshots.
- `GET /api/v1/stream` — SSE: job progress, collection status, new results.
- All responses carry `dataset_id` / `data_as_of` so the UI can always show
  Mock vs Live and the data vintage. No endpoint returns a score as a profit
  probability.

## 7. Frontend (planned; TASK-06)

High-density desktop-first layout following the HD²LAB design system:
single-row toolbar first, icon-centric controls, no excessive hero area,
minimal vertical whitespace, mobile responsive, realtime job status via SSE,
and an always-visible **Mock / Live** data badge. Pages: Overview, Market,
Screener, Strategy, Backtest, Data Manager, Settings. Wireframes are in
`docs/GATE_A_PACKAGE.md §6`.

## 8. Deployment (planned; TASK-07)

- Linux / systemd service units for backend (and a static serve for the
  frontend build); environment-variable configuration; external data
  directory (`MSP_DATA_DIR`); health-check API; structured logs with
  rotation; graceful shutdown and restart.
- Must run on Raspberry Pi 5 and general Linux. Actual production-server
  deployment only after PO approval.

## 9. Environments

| Environment | Backend | Frontend | Data |
|---|---|---|---|
| **Dev** (local) | Python ≥ 3.12 venv, `uvicorn --reload` | Vite dev server, HMR | Mock provider; local `./data` (git-ignored) |
| **Test** | `pytest` (unit + API), seeded Mock provider | Playwright (desktop + mobile viewports) | Ephemeral temp dirs; fixed seed ⇒ reproducible |
| **Run / PoC** (RPi 5 or Linux) | systemd service, Python ≥ 3.12 | Static build served by the backend or nginx | External `MSP_DATA_DIR`; SQLite WAL + DuckDB + Parquet |

Environment files: `backend/pyproject.toml`, `frontend/package.json`,
`.env.example`. No credentials are ever committed; provider credentials are
supplied only via environment / secret store at run time, and external
realtime APIs are never called without credentials.

## 10. Decisions (ADR summary)

| # | Decision | Rationale | Revisit if |
|---|---|---|---|
| D1 | Modular monolith, not microservices | B0.1 scale, single operator, simpler failure modes | Multi-operator or independent scaling needs appear |
| D2 | DuckDB (analytical) + SQLite WAL (metadata) + Parquet (snapshots) | In-process, no extra servers; matches RPi 5 footprint | Dataset exceeds single-node analytical capacity |
| D3 | In-process dispatcher, no broker | Event volume is low; broker is operational overhead | Event throughput or multi-node workers required |
| D4 | Mock provider is the only real provider in B0.1 | Verifies the full pipeline without credentials, cost, or ToS risk | Gate B passes and a provider is approved |
| D5 | Point-in-time `available_ts` discipline from day one | Lookahead leakage is the most common backtest failure; retrofitting it later is unreliable | — |
| D6 | Scores are never profit probabilities | A score is a ranking signal; presenting it as a probability is a false claim | A calibrated probability model is independently validated (out of B0.1 scope) |
