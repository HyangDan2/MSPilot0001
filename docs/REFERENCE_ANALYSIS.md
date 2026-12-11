# Reference Analysis — stockrec85/krx-alpha-engine

- Reference: https://github.com/stockrec85/krx-alpha-engine
  (HEAD `5864b18`, 17 commits, created 2026-12-02, public, 0 stars)
- Docs site: https://stockrec85.github.io/krx-alpha-engine/
- Analyzed: 2026-12-11, read-only. **No source code was copied.**
  The reference repository states **no license** (no LICENSE file in the
  repository root) — its code is therefore treated as unlicensed and is not
  reproduced. Nothing was modified or pushed to the reference repository.

## 1. What it is

A Korean-stock recommendation-algorithm research project (KOSPI/KOSDAQ) that
studies post-cost profit probability and net expected return, validating
intraday (day-trade) and swing strategies independently. Current state:
Phase 0 (requirements, data sources, schema, verification criteria, roadmap)
complete; Phase 1 (data-acquisition verification) in progress. It ships a
static GitHub Pages dashboard, design docs, and Phase 1 sample-verification
tools. Real quotes, recommendations, and independent performance are explicitly
later items — the dashboard currently produces no real returns or
recommendations.

Stack: Python ≥ 3.12, package `krx-alpha` 0.2.0; dependencies `pykrx==1.2.10`,
`python-dotenv`, `PyYAML`, `requests`, `tzdata`; test extras `pytest`,
`playwright`; pilot extra `duckdb`. Layout: `src/krx_alpha/` (ingestion,
storage, features, engines/intraday + swing, backtest, reporting, execution),
`docs/`, `config/`, `scripts/`, `tests/`, `data/*.json` (public status).

## 2. Requirements and development direction (adopted ideas)

- **Intraday and swing validated independently**, sharing only the data
  contract and evaluation tooling; features, labels, learning, validation,
  ranking, and recommendation-hold policies are managed separately.
- **Common output contract:** instrument id, engine/strategy version,
  decision time, data reference time, validity period, profit probability and
  net expected return **only when verified**, recommendation yes/no + reason.
  Targets/stop-losses only when the experiment spec defines them. When
  observations are insufficient, data is delayed, or costs cannot be
  reflected, the recommendation is **withheld with a reason**.
- **Phased roadmap (Phase 0–15):** requirements → provider verification →
  integrated DB + loading → data quality → features → labels → pattern
  statistics → regime classification → intraday/swing candidate research →
  independent backtest → recommendation engine → ML comparison → reporting →
  paper trading → live-trading connection. A phase counts as complete only
  with evidence recorded in `data/project_status.json`; `planned` /
  `in_progress` / `blocked` do not count.
- **Evidence discipline:** actual API measurement, document confirmation, and
  mock tests are distinguished in the records — never conflated.

## 3. Data structures (adopted ideas)

- Candidate layers: private source responses → normalized Parquet → DuckDB
  for queries. API keys, account identifiers, and market source data are kept
  **outside** the repository; only code, schema/progress docs, and verifiable
  non-identifying summaries are public.
- Tables: `sources`, `ingest_batches`, `instruments` + `instrument_history`
  (`[valid_from, valid_to)`), `trading_sessions`, `price_bars` (natural key
  incl. revision and price basis), `instrument_events`, `corporate_actions`,
  `investor_flows`, `filings`, `financial_facts`, `market_ticks`,
  `quality_issues`, `datasets`, `experiment_runs`, `features`, `labels`,
  `recommendations`, `simulated_orders` / `simulated_fills`.
- **Point-in-time fields on every observation:** `source_id`, `batch_id`,
  `available_at`, `ingested_at`, `revision`. Unknown `available_at` stays
  NULL and the row is excluded from point-in-time features. UTC storage,
  Asia/Seoul display. Dedup by (source, natural key, content hash); changed
  content creates a new version.
- 5-minute bars aggregate completed 1-minute bars inside KRX session
  boundaries; missing and zero-trade intervals are distinguished.

## 4. Verification ideas (adopted)

- **Backtest pre-registration:** market, session, decision times, entry/exit
  opportunities, label window, benchmark, hypothesis, cost assumptions,
  sample criteria, and acceptance conditions are fixed before evaluation;
  code commit, data snapshot + hash, config, and all explored candidates
  are recorded.
- **No lookahead:** feature source observations must end and be
  `available_at` ≤ decision time; a closing price cannot execute on its own
  bar; date-only filings are excluded intraday; corporate actions are
  versioned point-in-time; the as-of universe is used (no survivorship bias).
- **Time splits by date** with same-day instruments in the same split;
  walk-forward with buffers; no tuning on the final holdout (tuning on it
  requires a new unused period).
- **Execution realism:** tick size, latency, order type, spread/slippage,
  participation, partial fills, halts, price limits, auction rules; if target
  and stop are both hit in one bar, use shorter observations or report the
  pre-registered conservative result and a sensitivity range.
- **Metrics:** net PnL, per-trade net return, profit probability (share of
  trades with net PnL > 0), profit factor (net profit sum / |net loss sum|),
  MDD on the costed equity curve, turnover, market exposure, fill rate;
  recommendation evaluation vs baseline ranking/market with Top-K coverage.
  Draft thresholds in the reference (PF 1.3, avg win/loss 1.5, MDD 15%,
  200 trades, 60 paper-trading days) are explicitly **review targets, not
  acceptance criteria** — MSPilot adopts the same stance.

## 5. Provider landscape (from the reference's DATA_SOURCES.md, 2026-12-02)

| Provider | What the reference confirmed | MSPilot implication |
|---|---|---|
| PyKRX | Daily OHLCV etc.; **no 1/5-min bars** in the public interface; library license ≠ source-data rights | Daily fallback candidate only; redistribution rights unconfirmed |
| KIS Open API | Past 1-min bars (max 1-year retention, 120 rows/call); intraday bars 30 rows/call; daily 100 rows/call; per-second limits per account | Leading real-provider candidate for B0.2; limits/cost to confirm |
| Kiwoom REST (`ka11080`) | 1/5-min bars, 5 req/sec (mock 1/sec per TR); `ka10064` intraday flows | Alternative real-provider candidate |
| Kiwoom Open API+ (OCX) | Windows-only; 5/sec, 100/min, 1,000/hr | Not usable from a Linux server |
| OpenDART | Filings/financials, date-only, free, ~20k-call limit | Filings adapter candidate; date-only ⇒ no intraday use |

## 6. Deliberate divergences (where MSPilot differs on purpose)

| Area | Reference | MSPilot0001 (WO-MSP-0001) |
|---|---|---|
| Goal | Research profit probability / net expected return of 12+12 strategies | **Architecture + end-to-end verification**; 2 baseline strategies only; scores are never profit probabilities |
| Runtime | Static dashboard + scripts; Codex Cloud execution | Full server: FastAPI + React, APScheduler, event dispatcher, SSE |
| Storage | Parquet + DuckDB pilot, SQLite checkpoints | DuckDB (analytical) + SQLite WAL (metadata) + Parquet (snapshots) as the designed system |
| Providers | Read-only collectors per provider in Phase 1 | Mock provider is the only real one in B0.1; others are interface + config only |
| Execution | Paper/live trading as Phase 14–15 | Live trading is out of scope entirely |

## 7. What was NOT taken from the reference

No source code, no file, and no text was copied. The reference's strategy
candidates, parameter values, and thresholds were not adopted. MSPilot's
schema, API, and UI are original designs written for WO-MSP-0001, informed
only by the reference's published requirements, data-structure, and
verification ideas listed above.
