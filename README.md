# MSPilot0001 — KRX Quantitative Analysis Server · R1.0 RC.2

Server-based financial analysis platform for Korean stock market (KRX) time-series data:
collection, storage, analysis, strategy research, and backtesting.

**Goal of this PoC is platform architecture and end-to-end behavior verification —
NOT proving investment profitability.** No result in this repository is investment
advice, and no score produced here is a probability of profit.

- Project family: **MSPilot** (HD²LAB)
- Project identifier: **MSPilot0001** (first project of the MS family)
- Work orders: **WO-MSP-0001** (PoC B0.1, Gate B PARTIAL PASS 12/13, G11
  BLOCKED by VM environment) → **WO-MSP-0002** Master Work Order (autonomous
  development to R1.0; PO intervention only at Final API Configuration Gate + UAT).
- Status: **R1.0 Release Candidate** (WO-MSP-0002 Stage 07; R01–R14 — see RELEASE_MANIFEST.json / QA_REPORT.md §16) —
  11-screen workbench (Overview/Market/Screener/Strategy/Research/
  Alpha/Backtest/Paper Trading/Data Manager/Job Manager/Settings),
  Settings API-configuration UI with server-side Fernet-encrypted
  credential vault, admin auth gate, Mock/Live switch; on top of
  Stage 01–05: provider contract + KIS/Kiwoom/KRX/OpenDART adapters
  (official-spec implementations, Mock-Transport verified, **live
  UNVERIFIED** — no credentials until the Final API Configuration
  Gate, see API_CONFIGURATION_GUIDE.md), Mock scenarios,
  backfill/incremental/scheduled/event-driven collection with
  checkpoint/resume, revision management, snapshots, retention, quality
  management; 15 indicators, statistical + regime engines, 24-strategy
  library; alpha engine (feature selection, labels, calibrated
  probability, expected return/risk, ranking, abstention) with model
  registry; portfolio backtest (allocation/caps/barriers/corporate
  actions/comparison) + internal paper trading (virtual accounts,
  risk limits, emergency stop; **no real order API**).
  Predictive power/profitability **UNVERIFIED** (mock only).
  Browser E2E **BLOCKED** in the dev VM (G11; local closure package: docs/G11_LOCAL_CLOSURE.md).
  Stage 01 F01–F08 corrections included. See PROVIDER_CONTRACT.md,
  STRATEGY_CATALOG.md, VALIDATION_POLICY.md, QA_REPORT.md §10–§16,
  DEVELOPMENT_STATUS.json.
  Beta HEAD `d5ed258f`; stage commits are local until the beta push
  permission is resolved.
- Execution branch: `beta`

## Stack

| Layer | Technology |
|---|---|
| Frontend | React + TypeScript + Vite |
| Backend | Python + FastAPI |
| Scheduler | APScheduler |
| Worker | Single managed background worker |
| Analytical DB | DuckDB |
| Metadata DB | SQLite (WAL) |
| Dataset | Parquet |
| Data processing | NumPy / Pandas |
| Communication | REST API + SSE |
| Deployment | Linux / systemd (Raspberry Pi 5 and general Linux) |
| Testing | Pytest / Playwright |

No microservices, Kubernetes, Redis, or separate message broker in this phase.
Dependencies are added only when a real need is proven.

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — target architecture, components, runtime and storage design
- [DATA_CONTRACT.md](DATA_CONTRACT.md) — common market-data contract and storage schema
- [ROADMAP.md](ROADMAP.md) — TASK-01–07, Gate A / Gate B, B0.1 scope
- [QA_REPORT.md](QA_REPORT.md) — Gate B report (G01–G13) + Stage 01 correction record (§10)
- [DEVELOPMENT_STATUS.json](DEVELOPMENT_STATUS.json) — WO-MSP-0002 stage/defect status
- [API_SPEC.md](API_SPEC.md) — REST + SSE API specification
- [VISUALIZATION_ARCHITECTURE.md](VISUALIZATION_ARCHITECTURE.md) — RC.2 chart layer, shared selection, data fetching
- [VISUALIZATION_CONTRACT.md](VISUALIZATION_CONTRACT.md) — every chart's endpoint, fields and units
- [UI_REVISION_REPORT.md](UI_REVISION_REPORT.md) — WO-MSP-0003 UI01–UI09 resolution
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) — install, run, systemd, operations
- [docs/GATE_A_PACKAGE.md](docs/GATE_A_PACKAGE.md) — Gate A submission package
- [docs/REFERENCE_ANALYSIS.md](docs/REFERENCE_ANALYSIS.md) — analysis of the reference
  project `stockrec85/krx-alpha-engine` (ideas adopted, deliberate divergences;
  no source code copied — the reference states no license)

## Repository layout

```text
MSPilot0001/
├── README.md  ARCHITECTURE.md  DATA_CONTRACT.md  ROADMAP.md
├── QA_REPORT.md  API_SPEC.md  DEPLOYMENT_GUIDE.md
├── docs/                        # Gate A package, reference analysis
├── backend/                     # FastAPI service (TASK-02–05, 07)
│   ├── pyproject.toml
│   ├── app/                     # config, store, models, providers, engines, runtime, api
│   ├── tests/                   # 24 pytest tests
│   └── scripts/seed_e2e.py     # demo dataset seed (111 weekdays)
├── frontend/                    # React + Vite dashboard (TASK-06)
│   ├── src/                     # 7 pages, API client, styles
│   ├── tests/e2e.spec.ts        # Playwright e2e (G11; needs a non-sandboxed browser)
│   └── playwright.config.ts
├── deploy/                      # systemd units (TASK-07)
├── data/                        # EXTERNAL data directory (not in repo; see .env.example)
└── .env.example
```

Market source data, API keys, and account identifiers are **never** stored in this
repository. See `.env.example`.

## Development / run / test environments

Defined in [ARCHITECTURE.md §9](ARCHITECTURE.md#9-environments) and the
environment files (`backend/pyproject.toml`, `frontend/package.json`,
`.env.example`). Summary:

```bash
# Backend (Python >= 3.12)
cd backend && python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
MSP_DATA_DIR=../data .venv/bin/python scripts/seed_e2e.py   # demo dataset (111 weekdays)
MSP_DATA_DIR=../data .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000

# Frontend (Node >= 20)
cd frontend && npm install
npm run build
npm test                       # vitest unit tests (chart values, stale responses)
npm run test:e2e               # Playwright browser E2E against a running seeded server
                               # (runs in CI: .github/workflows/build-beta.yml, job "browser E2E")
```

## Out of scope (never in this repository)

Real automated stock trading; real-account orders; guaranteed investment
returns; large ML/DL model development; all 24 investment strategies;
LLM-based investment decisions; unauthorized production deployment;
unauthorized redistribution of real market data.

## License

To be decided by the PO before any public release. All code in this repository
is original work written for HD²LAB; the reference project was analyzed only
and none of its source code was copied.
