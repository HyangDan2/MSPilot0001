# MSPilot0001 — KRX Quantitative Analysis Server · PoC B0.1

Server-based financial analysis platform for Korean stock market (KRX) time-series data:
collection, storage, analysis, strategy research, and backtesting.

**Goal of this PoC is platform architecture and end-to-end behavior verification —
NOT proving investment profitability.** No result in this repository is investment
advice, and no score produced here is a probability of profit.

- Project family: **MSPilot** (HD²LAB)
- Project identifier: **MSPilot0001** (first project of the MS family)
- Work order: **WO-MSP-0001** (HD²LAB PO)
- Status: **PoC B0.1 — Gate A approved 2026-12-11 12:44 KST; TASK-02–07 complete.**
  Gate B verification: PARTIAL PASS (12/13 gates PASS; G11 desktop/mobile browser
  verification BLOCKED by the VM environment — see QA_REPORT.md).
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
- [QA_REPORT.md](QA_REPORT.md) — Gate B verification report (per-gate G01–G13 results)
- [API_SPEC.md](API_SPEC.md) — REST + SSE API specification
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
npm run test                   # Playwright e2e (G11; needs a non-sandboxed browser)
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
