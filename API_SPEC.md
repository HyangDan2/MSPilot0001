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
| `GET /api/v1/instruments/{id}/bars?interval=1m\|5m\|1d&limit=500` | Newest-first is reversed to chronological in the response; each bar carries `available_ts`, `provider`, `dataset_id`, `data_kind` |
| `GET /api/v1/coverage` | Per-instrument, per-interval bar counts + first/last bar |

## Jobs (async — long work runs on the single managed worker)

| Method & path | Body | Notes |
|---|---|---|
| `POST /api/v1/jobs/collection` | `{day?: "YYYY-MM-DD", provider?: "mock"}` | Default day = today (KST). Identity key `(collection, provider, day)` — a duplicate request returns the existing job with `duplicate: true`. |
| `POST /api/v1/jobs/backtest` | `{strategy_id, instrument_id, start, end, fee_rate=0.00015, slippage_bp=5, seed=42}` | Identity key `(backtest, strategy:instrument, start..end)`. |
| `POST /api/v1/jobs/evaluate` | `{strategy_id, instrument_id, interval="1d", decision_at?, dataset_id="adhoc"}` | `decision_at` defaults to the latest available bar. |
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
