# Gate A — Architecture Review Submission Package

- Project: **MSPilot0001 — KRX Quantitative Analysis Server · PoC B0.1**
- Work order: WO-MSP-0001 (HD²LAB PO)
- Date: 2026-12-11
- Status: **Submitted for PO review.** No large-scale implementation has started;
  TASK-02–07 begin only after Gate A approval.

## 1. Project identifier

**Proposed: `MSPilot0001` — repository `HyangDan2/MSPilot0001`.**

Reasoning (verified against the live repository list, 2026-12-11):

- HD²LAB naming rule, confirmed from 84 repositories: `<2-letter family
  code>Pilot<4-digit sequential number per family>`. Examples: `VSPilot0001–0028`,
  `CDXPilot0001–0006`, `PKPilot0002–0023`, `AGPilot0001/0004/0005/0006/0007`,
  `MCPilot0001`, `LMPilot0003/0004`, `QDPilot0001`, `WTPilot0001`.
  Numbers restart per family — they are not global.
- **No `MSPilot` repository exists yet** (`MSPilot user:HyangDan2` search:
  0 results). `MSPilot0001` is therefore the first allocation of a new family
  and collides with nothing.
- Family name `MSPilot` follows the WO ("Project Family: MSPilot") and the
  product name "MSPilot Quant Server".
- Alternatives considered and rejected: `MSPilot0002+` (no basis — the family
  is empty); reusing an existing family prefix such as `PKPilot0024` (wrong
  family; PK is a different product line); a descriptive name such as
  `krx-quant-server` (breaks the family numbering rule and collides with the
  reference project's naming space).

## 2. Repository configuration

| Item | Value |
|---|---|
| Repository | `HyangDan2/MSPilot0001` |
| Visibility | **Private** (same as `MCPilot0001`; market-data work may touch credentials-adjacent config) |
| Execution branch | `beta` (WO-specified; same convention as `MCPilot0001`, whose default branch is `beta`) |
| Default branch | `beta` |
| Initial commit | TASK-01 docs + environment definitions only (no application code) |
| Files at bootstrap | `README.md`, `ARCHITECTURE.md`, `DATA_CONTRACT.md`, `ROADMAP.md`, `docs/GATE_A_PACKAGE.md`, `docs/REFERENCE_ANALYSIS.md`, `.gitignore`, `backend/pyproject.toml`, `frontend/package.json`, `.env.example` |
| Conflicts | None. No existing HD²LAB project or operating service is modified. |

## 3. Architecture diagram

See [ARCHITECTURE.md §2](../ARCHITECTURE.md#2-target-architecture) for the
full diagram. In brief: React + Vite dashboard → FastAPI single service →
API Router / Event Dispatcher / Scheduler / Job Manager → Data, Feature,
Intraday, Swing, Backtest, Ranking engines → provider adapters (Mock real in
B0.1; KIS / Kiwoom / KRX / DART interface + config only) → DuckDB (analytical)
+ SQLite WAL (metadata) + Parquet (immutable snapshots). One managed
background worker; no microservices, no Kubernetes, no Redis, no broker.

## 4. Data contract

See [DATA_CONTRACT.md](../DATA_CONTRACT.md). One common quote record for all
providers: instrument / ISIN / ticker, exchange / market, OHLCV, interval,
`event_ts` / `received_ts` / `available_ts`, provider, revision, dataset id.
Point-in-time discipline (`available_ts <= decision_time`, same-bar execution
forbidden, 5-min bars only from completed 1-min bars), dedup by natural key +
content hash, SHA-256 snapshots, Mock/Live always distinguished.

## 5. Runtime + storage design

- **Runtime:** in-process event dispatcher (10 events, see ARCHITECTURE.md
  §3), APScheduler, Job Manager with duplicate/restart/failure/cancel
  handling. Long work runs in the single background worker, never on the API
  request path. Dashboard updates via SSE.
- **Storage:** DuckDB for bars/features/signals/backtest outputs (single
  managed write path); SQLite WAL for jobs, datasets, quality issues, event
  log; Parquet for immutable dataset snapshots with SHA-256.
- **Validation:** fail-closed — missing data, ambiguous timestamps, or failed
  validation withhold the result and record the reason.

## 6. UI wireframe (high-density, desktop-first)

Global chrome (all pages): single-row toolbar —
`[logo MSPilot] Overview Market Screener Strategy Backtest Data Manager Settings
…… [Mock●/Live○ badge] [job status] [server ●]`. No hero area.

```text
OVERVIEW
┌────────────────────────────────────────────────────────────────┐
│ Server ● OK  uptime 3d 04:12 │ Collection ● mock 09:00 KST     │
│ Active strategies: Momentum v1, MeanReversion v1 │ Jobs: 1 run │
├──────────────┬───────────────────────┬─────────────────────────┤
│ Recent       │ Collection status     │ Latest ranking (Top 5)  │
│ results      │ 1m bars  98.2% ✓      │ 005930  +2.31  Momentum  │
│ (5 rows)     │ 1d bars 100.0% ✓      │ 000660  +1.87  Momentum  │
│              │ quality issues: 2     │ ...                     │
└──────────────┴───────────────────────┴─────────────────────────┘

MARKET — [search 005930 🔍] [1m|5m|1d] [indicators ▾]
┌────────────────────────────────────────────────────────────────┐
│ Candlestick chart (OHLCV + MA20/60 + volume)                  │
│ 005930 삼성전자 · KOSPI · 78,400 ▲ +1.2% · data: Mock · as of…  │
└────────────────────────────────────────────────────────────────┘

SCREENER — [strategy ▾ Momentum v1] [signal ▾] [min score ___] [Run]
│ code │ name │ close │ chg% │ signal │ score │ rationale        │

STRATEGY — [Momentum v1 ●on] [MeanReversion v1 ●on] [parameters ▾] [Run]
BACKTEST — [strategy ▾] [period ___→___] [universe ___] [fee ___%]
           [slippage ___bp] [Run] → equity curve + trade list + metrics
DATA MANAGER — provider table (Mock ● / KIS ○ / Kiwoom ○ / KRX ○ / DART ○),
  dataset list (id, rows, coverage, SHA-256, kind), quality issues, progress bars
```

Mobile: same pages, toolbar collapses to icons + a menu; tables scroll
horizontally; charts keep a minimum readable width. Verified with Playwright
at desktop (1440×900) and mobile (390×844) viewports in TASK-06.

## 7. Expected resource usage (PoC B0.1, Mock data)

Estimates for the PoC workload — a limited mock universe (tens of instruments,
not the full ~2,700 KOSPI+KOSDAQ list) — measured targets for Gate B (G13):

| Resource | Dev machine | Raspberry Pi 5 (4 GB) | Raspberry Pi 5 (8 GB) |
|---|---|---|---|
| Backend RSS (idle) | ~150–250 MB | ~200–300 MB | ~200–300 MB |
| Backend RSS (backtest running) | ~400–700 MB | ~500–900 MB | ~500–900 MB |
| Frontend build | static, ~2–5 MB | served statically | served statically |
| Storage (mock, 30 days, 50 instruments, 1m+1d) | < 50 MB | < 50 MB | < 50 MB |
| Storage (full daily universe, 1 yr) | ~50–150 MB Parquet | ~50–150 MB | ~50–150 MB |
| CPU | 1 core typical; backtest single-threaded in B0.1 | 1–2 cores under load | 1–2 cores under load |

Notes:

- Full 1-minute history for the whole market is **not** a B0.1 target:
  ~2,700 instruments × ~240 bars/day × 250 days ≈ 160M rows/year. A retention
  policy (universe limit + window limit) is a TASK-02 design decision, and
  real 1-minute history requires a provider whose retention and cost are
  confirmed first.
- DuckDB and SQLite are in-process; no extra database server memory.
- No GPU, no ML inference, no external service calls in B0.1.

## 8. Risks and open questions for the PO

1. **Repository visibility** — proposed Private (as above). Confirm, or direct
   Public.
2. **Default branch** — proposed `beta` as both execution and default branch
   (MCPilot0001 precedent). Confirm.
3. **Real provider priority for B0.2** — KIS vs Kiwoom vs KRX direct. No work
   starts until terms, rate limits, and cost are confirmed.
4. **Data retention policy** — universe and window limits for 1-minute bars
   (see §7). PO guidance wanted at TASK-02.
5. **License** — proposed: decide before any public release; code is original
   HD²LAB work. Confirm.

## 9. What Gate A approval unlocks

TASK-02–07 (Data Engine → Deployment Preparation), then Gate B end-to-end
verification on the Mock provider. No real trading, no real-account orders,
no production deployment — those need separate PO decisions.
