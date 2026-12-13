# DATA_CONTRACT.md — MSPilot0001 Common Market-Data Contract

- Version: B0.1 (Gate A approved 2026-12-11; Gate B implementation complete, see QA_REPORT.md)
- Date: 2026-12-11
- Status: **Implemented — Gate A approved, TASK-02–07 complete.**

This contract is the single interface between providers, engines, storage,
and backtests. Every provider implements it; no engine reads provider-native
formats. Source quotes and derived data are stored separately.

## 1. Common quote record

| Field | Type | Meaning |
|---|---|---|
| `instrument_id` | string | KRX stock code, e.g. `005930` (leading zeros preserved) |
| `isin` | string, nullable | ISIN when known |
| `ticker` | string | Display ticker / short code |
| `exchange` | enum | `KRX` |
| `market` | enum | `KOSPI` / `KOSDAQ` / `KONEX` |
| `open` / `high` / `low` / `close` | decimal (explicit unit: KRW) | OHLC of the bar |
| `volume` | integer | Traded shares |
| `amount` | decimal, nullable | Traded value in KRW |
| `interval` | enum | `1m` / `5m` / `1d` / `1w` / `1M` |
| `bar_start` | timestamp (UTC) | Bar start; `bar_end` is derivable from `interval` |
| `event_ts` | timestamp (UTC) | When the market event happened |
| `received_ts` | timestamp (UTC) | When this server received the observation |
| `available_ts` | timestamp (UTC), nullable | When the observation became usable for decisions; NULL until confirmed |
| `provider` | string | `mock` / `kis` / `kiwoom` / `krx` / `dart` / `pykrx` |
| `revision` | integer | 1 on first ingest; +1 on each content change |
| `dataset_id` | string | Snapshot the observation belongs to |
| `price_basis` | enum | `raw` (unadjusted) / `adjusted` — never mixed in one series |
| `quality_flags` | string[] | e.g. `missing`, `halt`, `limit_up`, `corporate_action` |

Rules:

- Timestamps stored in **UTC**; trading day and display in **Asia/Seoul**.
- `available_ts` must be set from evidence (provider publication time,
  receipt + verification), never estimated. Rows with `available_ts IS NULL`
  are excluded from point-in-time features and backtests.
- A bar's close may never be used to trade on the same bar.
- 5-minute bars aggregate only completed 1-minute bars inside KRX session
  boundaries; incomplete and missing intervals are distinguishable.
- Bars from different exchanges, sessions, or price bases are never mixed
  in one series.

## 2. Storage schema

### DuckDB — analytical tables

| Table | Key | Notes |
|---|---|---|
| `instruments` | `instrument_id` | ISIN, ticker, market, sector, listing/delisting history |
| `instrument_history` | `(instrument_id, valid_from, provider, revision)` | Validity interval `[valid_from, valid_to)` |
| `trading_sessions` | `(venue, session_date, segment)` | Open/close, holiday, shortened session, auction segments |
| `price_bars` | `(instrument_id, venue, interval, bar_start, price_basis, provider, revision)` | OHLCV, amount, currency, quality flags; parent data version for derived bars |
| `features` | `(dataset_id, engine, instrument_id, decision_at, spec_version)` | Feature values + input `available_ts` |
| `signals` | `(dataset_id, engine, strategy_id, strategy_version, instrument_id, decision_at)` | Signal, score, rationale, input dataset |
| `backtest_trades` | `(run_id, trade_id)` | Entry/exit, prices, quantity, fees, slippage, fill state |
| `backtest_equity` | `(run_id, ts)` | Equity curve (costed) |

### SQLite (WAL) — metadata tables

| Table | Key | Notes |
|---|---|---|
| `providers` | `provider` | Adapter version, config hash, rate-limit policy, status |
| `ingest_batches` | `batch_id` | Provider, TR/version, requested range, rows, hash, source location, retries, exclusions |
| `datasets` | `dataset_id` | Snapshot file + SHA-256, row count, coverage, code + strategy versions, split/cost policy, seed |
| `jobs` | `job_id` | Type, target, window, state, progress, result, error, cancel flag |
| `quality_issues` | `issue_id` | Batch, target, time range, check code, severity, handling record |
| `events` | `event_id` | Dispatcher event log (see ARCHITECTURE.md §3) |
| `experiment_runs` | `run_id` | Strategy version, config, dataset, seed, result summary |

### Parquet — dataset snapshots

One immutable file per `dataset_id` (e.g. `datasets/<dataset_id>.parquet`),
SHA-256 recorded in SQLite. Never modified in place; corrections create a
new `dataset_id` / revision.

## 3. Integrity and quality

- **Dedup:** `(instrument_id, interval, bar_start, provider, revision)` +
  content hash. Re-ingesting identical content inserts nothing; changed
  content creates a new revision.
- **Integrity:** every Parquet snapshot and every ingest batch carries a
  SHA-256; verification is part of the Data Engine's load path.
- **Quality checks (recorded in `quality_issues`):** missing bars, duplicates,
  out-of-order timestamps, halts, delisted instruments, corporate actions,
  unit mismatches, negative volumes.
- **Missing data:** a missing interval is recorded as missing — never silently
  interpolated into a feature or a backtest.
- **Mock vs Live:** every dataset, job, and UI view carries
  `data_kind = mock | live`; mock results are never presented as real
  investment performance.

## 4. Strategy result contract

Every evaluation result contains: instrument, strategy id + version,
evaluation time, input `dataset_id`, signal, score, and rationale.
**A score is a ranking signal, never a profit probability.**
Recommendation hold policy: when observations are insufficient, data is
delayed, or costs cannot be reflected, the engine withholds the
recommendation and records the reason.

## 5. Backtest contract (summary; full rules in TASK-05)

Fixed dataset + fixed code version + fixed config + fixed seed ⇒ identical
result. Pre-registration of market, session, decision times, entry/exit
opportunities, label window, benchmark, hypothesis, cost assumptions, sample
criteria, and acceptance conditions before evaluation. No lookahead:
features require source observation end + `available_ts <= decision_time`.
Execution reflects tick size, latency, order type, spread/slippage,
participation, partial fills, halts, price limits, and auction rules.
Metrics: cumulative return, expected return per trade, win rate, profit
factor, maximum drawdown, trade count, trading costs, equity curve.

## 6. Stage 02 data platform (B0.2)

- **Coverage:** instrument master (+ ISIN, listing/delisting/market-transfer
  history via master diff), daily/1m/5m/weekly bars, volume/turnover,
  market/sector indices, investor flow (where supported), financials +
  disclosures (OpenDART, point-in-time by filing receipt date), corporate
  actions. Unsupported provider capabilities are explicit — see
  PROVIDER_CONTRACT.md capability matrix.
- **Tables (DuckDB):** `instrument_history`, `index_bars`, `investor_flows`,
  `financial_statements`, `disclosures`, `corporate_actions` join
  `instruments` (now with listed/delisted dates, par value, listed shares,
  provider, data_kind) and `price_bars`. SQLite adds `collection_runs`,
  `collection_checkpoints`; `datasets` records provider/data_kind.
- **Collection:** historical backfill (checkpoint per
  provider/instrument/interval/day, resume skips completed units),
  incremental update from latest stored bar, scheduled daily collection
  (persisted schedules), event-driven collection (`collection.trigger`).
  Cancellation is cooperative; interrupted runs resume from checkpoints.
- **Dedup/revision:** identical content is a no-op; a republication with
  changed content becomes the next revision — history is never overwritten,
  and point-in-time queries select the highest revision available by the
  decision time.
- **Quality:** validation is fail-closed (whole batch withheld);
  missing/duplicate bars and >30% price jumps are recorded as quality
  issues, never silently interpolated or dropped.
- **Snapshots:** immutable Parquet + SHA-256, verified on load; provenance
  (provider, data_kind) recorded per dataset.
- **Retention:** intraday bars kept `MSP_RETENTION_INTRADAY_DAYS`
  (default 400), daily/weekly kept forever unless
  `MSP_RETENTION_DAILY_DAYS` is set. Snapshots are never retention-deleted.
- **Point-in-time:** KRX daily bars become available next day 08:00 KST;
  financials become available on filing receipt date. Decision-time
  queries must respect `available_ts`.
