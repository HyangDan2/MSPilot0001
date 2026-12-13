# API_SPEC.md — MSPilot0001 REST + SSE (PoC B0.1)

- Base URL: `http://<host>:<port>` (default `http://127.0.0.1:8000`)
- Version: `0.1.0` · API version: `/api/v1`
- Auth: none in B0.1 (localhost PoC). Add auth before any network exposure.
- All responses carry `data_kind` (`mock` | `live`) and, where applicable,
  `dataset_id`, so the UI always shows Mock vs Live and the data vintage.
- No endpoint returns a score as a profit probability.

## Health & version

| Method & path | Response |
|---|---|
| `GET /api/v1/health` | `{status, version, started_at, dependencies: {duckdb, sqlite}, providers: [{provider, version, configured}]}` |
| `GET /api/v1/version` | `{app, version, data_kind}` |

## Instruments & bars

| Method & path | Notes |
|---|---|
| `GET /api/v1/instruments` | 10 mock instruments (KRX codes, ISIN, market, sector) |
| `GET /api/v1/instruments/{id}/bars?interval=1m\|5m\|1d&limit=500&provider=&dataset_id=` | Chronological; latest revision per bar; provider/dataset isolation filters; each bar carries `available_ts`, `provider`, `revision`, `dataset_id`, `data_kind` |
| `GET /api/v1/coverage` | Per-instrument, per-interval bar counts + first/last bar |

## Jobs (async — long work runs on the single managed worker)

| Method & path | Body | Notes |
|---|---|---|
| `POST /api/v1/jobs/collection` | `{day?: "YYYY-MM-DD", provider?: "mock"}` | Default day = today (KST). Identity key `(collection, provider, day)` — a duplicate request returns the existing job with `duplicate: true`. |
| `POST /api/v1/jobs/backtest` | `{strategy_id, instrument_id, start, end, fee_rate=0.00015, slippage_bp=5, seed=42, dataset_id?, initial_capital=10000000, params?, policy=swing\|intraday}` | Reads **only** the specified fixed dataset (snapshot or exact `dataset_id` rows); unknown dataset fails the job. Identity includes dataset/policy/capital/costs/params. |
| `POST /api/v1/jobs/evaluate` | `{strategy_id, instrument_id, interval="1d", decision_at?, dataset_id="adhoc", provider?, policy?}` | Provider-scoped PIT bars; policy defaults by interval (1d→swing, else intraday). |
| `GET /api/v1/jobs/{id}` | — | `{job_id, job_type, target, window, state, progress, result, error, cancel_requested, duplicate}` |
| `GET /api/v1/jobs?limit=50` | — | Newest first. |
| `POST /api/v1/jobs/{id}/cancel` | — | Cooperative cancel; the worker stops between units of work. |

Job states: `queued → running → done | failed | cancelled | interrupted`
(`interrupted` = left running at server restart; recoverable by re-submit).

## Strategies & ranking

| Method & path | Notes |
|---|---|
| `GET /api/v1/strategies` | `[{strategy_id, version, name, params}]` — `momentum` v1.0.0, `mean_reversion` v1.0.0 |
| `GET /api/v1/ranking?strategy_id=momentum` | Latest evaluation ranked by score desc; `WITHHELD` results excluded |

## Datasets, quality, events

| Method & path | Notes |
|---|---|
| `GET /api/v1/datasets` | Snapshot records: `dataset_id, kind, file_path, sha256, row_count, code_version, seed, created_at` |
| `GET /api/v1/datasets/{id}` | Single dataset record |
| `GET /api/v1/quality-issues?limit=50` | Validation / quality findings with handling records |
| `GET /api/v1/events?limit=50` | Dispatcher event log (newest first) |

## SSE stream

`GET /api/v1/stream` — `text/event-stream`. Frames:

```text
event: market.data.received
data: {"provider": "mock", "instrument_id": "005930", "interval": "1m", "day": "2026-09-01", "rows_inserted": 390}

event: job.started | job.progress | job.completed | job.failed
data: {"job_id": "...", "state": "done", ...}

: heartbeat        (every 15 s)
```

Event types: `market.data.received`, `market.bar.closed`,
`market.session.closed`, `feature.updated`, `strategy.evaluated`,
`ranking.updated`, `job.started`, `job.progress`, `job.completed`,
`job.failed`.

## Errors

- `400` — bad input (unknown strategy, bad interval, bad date format).
- `404` — unknown job / dataset / no bars ingested yet for an evaluation.
- `422` — Pydantic validation of the request body.
- `500` — unexpected server error; the message is returned in `detail`.

## Examples

```bash
curl localhost:8000/api/v1/health
curl -X POST localhost:8000/api/v1/jobs/collection -H 'Content-Type: application/json' -d '{"day":"2026-09-01"}'
curl localhost:8000/api/v1/instruments/005930/bars?interval=1d
curl -X POST localhost:8000/api/v1/jobs/backtest -H 'Content-Type: application/json' \
  -d '{"strategy_id":"momentum","instrument_id":"005930","start":"2026-09-01","end":"2026-12-04"}'
curl -N localhost:8000/api/v1/stream
```

## Stage 02 data platform endpoints (B0.2)

| Endpoint | Description |
|---|---|
| `GET /providers` | Capability matrix, rate-limit policy, health per provider |
| `POST /jobs/backfill` | Historical backfill `{provider, start, end, dataset_id?, intervals, instrument_ids?}` — checkpoint/resume |
| `POST /jobs/incremental` | Incremental collection from latest stored bar |
| `POST /jobs/collect-master` | Instrument master + listing/delisting/transfer history diff |
| `POST /jobs/collect-aux` | Index bars, investor flow, financials, disclosures, corporate actions (supported capabilities only) |
| `POST /jobs/retention` | Retention policy apply (`dry_run` default true) |
| `POST /jobs/snapshot` | Immutable Parquet dataset snapshot + SHA-256 |
| `GET /datasets/{id}/verify` | Snapshot SHA-256 verification |
| `GET /collection-runs` | Backfill/incremental run records |
| `GET /quality-report` | Quality issues by code + ingest totals by provider |
| `GET /instruments/{id}/history` | Listing/delisting/transfer events |
| `GET /indices/{code}/bars` | Index bars (`0001` KOSPI, `1001` KOSDAQ) |
| `GET /instruments/{id}/investor-flow` | Investor-class net buying |
| `GET /instruments/{id}/financials` | Financial statements (PIT `available_ts`) |
| `GET /disclosures` | Disclosure list (`instrument_id` filter) |
| `GET /corporate-actions` | Corporate actions (`instrument_id` filter) |

All Stage 02 responses carry `provider`, `data_kind` (`mock`|`live`),
`dataset_id`, and `revision` where applicable. Live providers without
credentials report `configured: false`, health `not_configured`, and
`live_verified: false` — live behaviour is UNVERIFIED until the Live
Integration Gate.

## Stage 03 quantitative research (B0.3)

| Endpoint | Description |
|---|---|
| `GET /strategies` | 26 strategies: 2 legacy baselines + 24 library modules with full spec (required features/capabilities, params, entry/exit/risk/withheld, profitability UNVERIFIED) |
| `GET /instruments/{id}/indicators?interval&provider&limit` | Latest Feature Engine indicator values (29 keys; `null` = warm-up unavailable) + definitions/warm-up |
| `GET /market/regime?instrument_id&interval&provider` | Market regime (bull/bear/sideways/high_volatility/low_volatility/unknown) with measured inputs + rationale |

Library strategies run on the Stage 01 event path
(`bar.closed → feature → strategy → ranking`) under their declared
intraday/swing policy. Every signal carries `dataset_id`, `provider`,
`data_kind`, `revision`, `experiment_id`, `strategy_version`, and
`policy`. Capability-gated strategies (sector bars, order book, and
auxiliary-data strategies without data) persist WITHHELD with a named
reason. Scores are ranking signals, never profit probabilities.

## Stage 04 alpha engine (B0.4)

| Endpoint | Description |
|---|---|
| `POST /jobs/alpha-train` | Train + validate alpha baselines (empirical frequency, logistic, decision tree, gradient boosting) on stored bars; registers one model version per algorithm. Body: `provider`, `interval`, `horizon`, `target_pct`, `stop_pct`, `strategy_id` (optional signal-score feature), `dataset_id` |
| `GET /alpha/models` | Registered model versions: identity (dataset/provider/data_kind/revision/experiment), label spec, selected features, holdout metrics (AUC/Brier/log-loss/ECE/coverage), predictive power UNVERIFIED |
| `GET /alpha/models/{model_id}` | Full metrics incl. calibration curve, split/purge counts, feature-selection record, walk-forward (recommended model), training provenance (survivorship, first-print revision policy) |
| `GET /alpha/ranking?model_id&provider&interval&strategy_id` | Alpha candidates over latest strategy signals. Separate fields: `score`, `profit_probability`, `target_hit_probability`, `expected_avg_profit`, `expected_avg_loss`, `trading_cost`, `net_expected_return`, `risk_std`, `risk_downside_q10`, `bin_support`, `probability_ci95`, `abstain` + `abstain_reason`, `rank` (null when abstained) |

Probabilities exist only from calibration on a held-out split;
without calibration they are `null` and every candidate abstains.
On `market.session.closed`, after `ranking.updated`, a recommended
model for the provider/interval alpha-ranks the latest signals,
persists `alpha_predictions` with full identity, and emits
`alpha.updated`. Mock-trained models only predict on mock scope.

## Stage 05 portfolio backtest & paper trading (B0.5)

| Endpoint | Description |
|---|---|
| `POST /jobs/portfolio-backtest` | Multi-instrument portfolio backtest on a fixed dataset. Body: `strategy_id` (legacy or library), `instrument_ids`, `start`, `end`, `dataset_id`, `policy` (intraday/swing), `initial_capital`, `allocation` (equal/score_weighted), `max_positions`, `max_exposure_pct`, `max_position_pct`, `target_pct`, `stop_pct`, `order_ttl_bars`, `seed`, `params`, `cost` {`commission_rate`, `sell_tax_rate`, `slippage_bp`, `participation_rate`, `latency_bars`} |
| `POST /jobs/backtest-compare` | Same fixed dataset + config, one run per `strategy_ids[]`; returns comparison table (final equity + metrics per strategy) |
| `GET /backtests?limit` | Persisted runs (single + portfolio) with dataset/provider/data_kind/revision/experiment/policy/kind identity + headline metrics |
| `GET /backtests/{run_id}` | Run detail: result (metrics, sensitivity, config), trades, equity curve |
| `POST /paper/accounts` | Create virtual paper account {`name`, `provider`, `initial_cash`, `max_position_pct`, `max_exposure_pct`, `cost`} |
| `GET /paper/accounts` / `GET /paper/accounts/{id}` | Accounts / account state (cash, positions marked to latest stored bar, equity, status, auto-trade) |
| `DELETE /paper/accounts/{id}` | Delete account and its orders/fills/valuations |
| `POST /paper/accounts/{id}/orders` | Place paper order {`instrument_id`, `side`, `quantity`}; risk-checked (cash incl. fees, position/exposure caps, no short selling, emergency stop) |
| `GET /paper/accounts/{id}/orders` / `.../fills` / `.../valuations` | Order history / fills (price, commission, tax, slippage, realized PnL) / valuation snapshots |
| `POST /paper/accounts/{id}/orders/{order_id}/cancel` | Cancel pending/partial order |
| `POST /paper/accounts/{id}/process?interval` | Fill pending orders against latest stored bars (provider-scoped) + record valuation |
| `POST /paper/accounts/{id}/emergency-stop` / `.../resume` | Block new orders + cancel pending / re-activate |
| `POST /paper/accounts/{id}/auto-trade` {`enabled`} | Explicit opt-in for alpha-candidate paper orders (abstention always respected) |

Execution model (shared by portfolio backtest and paper trading):
decision on bar `t` close executes at bar `t+1+latency` open;
slippage adverse and capped inside the execution bar; commission per
side; transaction tax on sells only; participation-rate partial
fills; zero-volume (halt) bars never fill; gaps are borne at the next
open. Target/stop barriers check intrabar after entry; same-bar
target+stop defaults to conservative stop-first with an optimistic
rerun reported as `sensitivity`. Undefined metrics are `null`.
**No real order API exists** — paper orders write only to local
`paper_*` tables; provider adapters are market-data only. On
`market.session.closed`, pending paper orders fill on latest bars
(`paper.filled`) and auto-trade accounts may create orders from the
alpha ranking (`paper.orders_created`). Mock results are labelled
`data_kind: mock`, profitability UNVERIFIED.

## Stage 06 workbench, settings & auth (B0.9)

| Endpoint | Description |
|---|---|
| `GET /settings` | Active provider + `data_kind`, auth state, per-provider view (enabled, configured, credential source vault/env/none, masked credential fields, paper mode, rate-limit override/default, capability matrix, configuration-state health, `live_verified: false`), mock scenario/seed, server bind. **Masked hints only — secrets are never returned. No network call.** |
| `PUT /settings/providers/{name}` | {`enabled`, `paper_mode` (kis/kiwoom), `rate_limit_rps`, `clear_rate_limit`}. Disabled providers cannot collect (job submission 400). |
| `PUT /settings/providers/{name}/credentials` | {`fields`: {field: value}} — stored Fernet-encrypted server-side; empty string deletes a field; response carries masked fields only. Fields: kis `app_key`/`app_secret`/`account`, kiwoom `app_key`/`app_secret`, krx/dart `api_key`. |
| `DELETE /settings/providers/{name}/credentials` | Delete all vault credentials for the provider (env fallback may still apply). |
| `POST /settings/providers/{name}/test` | Explicit connection test — the **only** external-auth path. Unconfigured/disabled returns `not_configured`/`disabled` with no network call. Result: {`ok`, `state`, `message`, `checked_at`, `live_verified: false`}. |
| `PUT /settings/active-provider` | Mock/Live switch {`provider`}. Refused (400) when disabled or live-unconfigured. |
| `PUT /settings/mock` | {`scenario`, `seed`} — deterministic mock scenario selection. |
| `PUT /settings/admin-password` | {`current_password`, `new_password`} (≥8 chars, PBKDF2-hashed). First password: localhost only (or `MSP_ADMIN_PASSWORD`). |
| `POST /auth/login` / `POST /auth/logout` / `GET /auth/status` | Session cookie (HttpOnly, SameSite=Lax, 12 h) or Bearer token. When an admin password is configured, all `/api/v1` routes except `/health`, `/version`, `/auth/*` require auth (401 otherwise). |
| `GET /overview` | Workbench aggregate: providers, coverage, datasets, quality issues, jobs, regime, top ranking, alpha, paper equity, strategy count. |
| `GET /market/summary?interval` | Latest close/change/volume per instrument for the active provider. |
| `POST /research/correlation` | {`instrument_ids` (2–20), `interval`, `limit`} → log-return Pearson matrix + observations (Statistical Engine). |
| `GET /research/descriptive?instrument_id&interval` | Log-return descriptive + distribution statistics (Statistical Engine). |
| `GET /schedules` / `PUT /schedules/{id}` | Persisted schedules; update {`enabled`, `cron_expr`, `target`} applies live to the running scheduler and persists across restarts. |

Credential security: server-side Fernet encryption (AES-128-CBC +
HMAC-SHA256) under `MSP_VAULT_KEY` or a generated
`<data_dir>/.vault_key` (mode 0600). Protects against database-only
disclosure, not host compromise. Secrets never appear in API
responses, logs, reports, fixtures, or browser storage. Health/status
endpoints are configuration-state only and never issue tokens.
Default bind `127.0.0.1`; non-loopback bind without an admin password
is refused at startup. See API_CONFIGURATION_GUIDE.md for the Final
API Configuration Gate procedure. Live behaviour remains
**UNVERIFIED** until that gate.
