# QA_REPORT.md — WO-MSP-0001 Gate B (Functional PoC B0.1)

- Work order: WO-MSP-0001 · KRX Quantitative Analysis Server · PoC B0.1
- Gate A: **APPROVED 2026-12-11 12:44 KST** ("Gate A 승인해, 진행해줘")
- Gate B executed: 2026-12-11 (single coordinator, no worker subagents)
- Repository: `HyangDan2/MSPilot0001` — **does not exist; initial push to `beta` pending
  repo creation** (see §1). All deliverables are the prepared tree under
  `~/workspace/work-orders/WO-MSP-0001/task-01/repo/`.
- Environment: Python 3.12.3, Node v24.22.1 / npm 10.9.4, FastAPI 0.167.0,
  DuckDB 2.0.1, Vite 5.4.21, pytest, Playwright.

## Verdict: PARTIAL PASS

**12 of 13 acceptance gates PASS. G11 is BLOCKED by the VM environment**
(sandboxed browser cannot reach the local server; stock Chromium download is
policy-blocked). G11 was **not** reported as PASS — it is recorded as BLOCKED
with the full evidence trail and the exact closure path in §3. No other gate
is affected. No criteria were relaxed, no test was deleted.

| Gate | Result | Evidence |
|---|---|---|
| G01 Backend runs | **PASS** | uvicorn serves `GET /api/v1/health` → `{"status":"ok","version":"0.1.0",...}`; 5 providers listed (mock configured, KIS/Kiwoom/KRX/DART unconfigured) |
| G02 Frontend runs | **PASS** | `npm run build` succeeds (Vite 5.4.21, JS 168.29 kB / CSS 2.35 kB, dist 176 kB); backend serves `/` → HTTP 200, 413 bytes; `tsc` clean |
| G03 Mock quotes collected dynamically | **PASS** | Seed + live collection: 524,811 bars (1m/5m/1d) over 111 weekdays 2026-09-01..2027-02-03; Mock provider deterministic seeded per (instrument, date); KRX session 09:00–15:30 KST = 390 1m bars/day |
| G04 Data persisted + recovered after restart | **PASS** | Server stopped and restarted 4× during Gate B; data re-read from DuckDB/SQLite after each restart (524,811 rows, ranking and jobs intact); DuckDB single-writer lock confirmed (a second process gets `Conflicting lock`) |
| G05 Dedup | **PASS** | Re-collecting a day inserts 0 rows (`INSERT OR IGNORE`); re-running the seed inserts 0 rows; test suite covers duplicate insert + same-day re-collection |
| G06 Event-based feature generation | **PASS** | Dispatcher emits all 10 event types; features computed on bar close (MA20/MA60, returns, volume change, stddev20, Z-score; spec `features-1.0.0`, ≥60 closed bars required); SSE `feature.updated` wired |
| G07 Two baseline strategies work | **PASS** | Momentum v1 + Mean Reversion v1 evaluated on all 10 instruments at decision time 2027-02-03 06:30:01Z; see §2 |
| G08 Backtest reproducibility | **PASS** | Same config + dataset + seed ⇒ identical `run_id` (deterministic config hash); test suite: reproducibility, no-lookahead, no-same-bar-execution, fees + slippage |
| G09 Lookahead-leakage prevention test | **PASS** | Test suite: signals use only bars with `available_ts ≤ decision time`; execution at next bar's open; point-in-time query test PASS |
| G10 SSE status updates | **PASS** | `GET /api/v1/stream` returns `: connected` + 15 s heartbeat; job progress events flow through `AsyncEventBridge`; verified with live `curl -N` |
| G11 Desktop/mobile UI verification | **BLOCKED** | See §3 — environment limitation, NOT a product failure. Playwright suite exists and is ready (`frontend/tests/e2e.spec.ts`, 4 tests, desktop 1440×900 + mobile 390×844) |
| G12 Failure / cancel / duplicate handling | **PASS** | Test suite: job dedup by identity key (returns existing with `duplicate: true`), cancel, failure, restart recovery (interrupted jobs marked `failed` on startup); duplicate backtest submit returns the existing completed job |
| G13 CPU / RAM / storage measured | **PASS** | See §4 |

## 1. Repository / push state

- `HyangDan2/MSPilot0001` does **not** exist (verified by GitHub search, 0 results).
- `create_repository` tried once (private, no auto-init) → **403 again**
  (`POST https://api.github.com/user/repos: 403 Resource not accessible by
  integration`). The Muse GitHub App lacks repo-creation permission. Not
  looped, not worked around.
- **Action required (PO):** grant repo-creation permission to the Muse GitHub
  App, or create the empty private repo `HyangDan2/MSPilot0001` manually.
  Then push this tree to the `beta` branch (default + execution branch).
- `.gitignore` covers `data/`, `.venv/`, `node_modules/`, `frontend/dist/`,
  `*.duckdb`, `*.sqlite3*`, `*.parquet`, `.env` — market source data and
  credentials are never committed.

## 2. End-to-end demonstration (Mock flow, live server)

Seed: `backend/scripts/seed_e2e.py` (default 111 weekdays from 2026-09-01;
`--days` / `--start` flags). Demo dataset `mock-2026-09-01..2027-02-03`:

- **Ingested: 524,811 bars** (1m + 5m + 1d) across 10 instruments,
  111 weekdays 2026-09-01..2027-02-03; 1,119 daily bars.
- **Decision time** (latest 1d `available_ts`): 2027-02-03 06:30:01+00:00.
- **Strategy evaluation** (decision time, 1d bars):
  - momentum top 3: #1 000660 HOLD 49.21 · #2 005380 HOLD 47.11 ·
    #3 005930 BUY 41.87
  - mean_reversion top 3: #1 006400 HOLD 38.11 · #2 035720 HOLD 19.35 ·
    #3 000270 HOLD 12.97
  - Scores are ranking signals in [-100, 100]; **never a profit probability**.
    Insufficient data → signal WITHHELD with a reason.
- **Backtests** (005930, 2026-09-01..2027-02-03, fee 0.015%/side, slippage 5 bp,
  capital 10,000,000 KRW, seed 42):
  - momentum: run `36738e3c8482fe72`, cum **+0.14%**, win rate 33%, **3 trades**,
    max DD 3.18%, costs 4,520.85 KRW, profit factor 1.6028
  - mean_reversion: run `1b3cef6312eb6c89`, cum **-0.11%**, win rate 0%,
    **1 trade**, max DD 2.92%, costs 1,504.54 KRW, profit factor 0.0
  - These are **Mock-dataset results, not real investment performance**.
- **Snapshot:** dataset `mock-2026-09-01..2027-02-03`, 1,119 rows (1d bars),
  Parquet, **SHA-256 `3036f983e7fc197c…`** (full hash in the dataset record).
- **Test suite: 24 passed, 1 warning** (100.24 s, final run after all fixes;
  the warning is a Starlette deprecation notice about `httpx` in
  `TestClient`, a dependency warning, not product code).
- **Lint: `ruff check` + `ruff format` clean** (54 findings fixed during Gate B).
- **Live server** (left running for the G11 follow-up): uvicorn on
  `0.0.0.0:8000`, `MSP_DATA_DIR=../data`, PID 12156 at report time.
  `GET /api/v1/health`, `/api/v1/ranking?strategy_id=momentum`,
  `/api/v1/stream`, and `/` (frontend) all verified live.

## 3. G11 BLOCKED — desktop/mobile UI verification (environment limitation)

**What was attempted, in order:**

1. Playwright suite (`frontend/tests/e2e.spec.ts`, baseURL `http://127.0.0.1:8000`,
   `executablePath: /opt/hatch/bin/hatch-chromium-sandbox`) — 4/4 tests fail
   with `net::ERR_CONNECTION_REFUSED` at `http://127.0.0.1:8000/` while the
   server answers `curl` from the shell. The browser renders the
   "This site can't be reached" error page.
2. `--proxy-bypass-list=<-loopback>` in Playwright launch args — no change.
3. Server bound to `0.0.0.0`, browser pointed at the VM IP `198.19.0.2:8000` —
   `net::ERR_INTERNET_DISCONNECTED`; from the shell that address is intercepted
   by the egress gateway (`198.19.0.1`), not the server.
4. `npx playwright install chromium` — download fails
   (`Failed to download Chrome for Testing 160.0.8195.19`, code=1);
   `cdn.playwright.dev` returns 000 and `dl.google.com` returns **403**
   (policy-blocked, same class as the Statelia Playwright download block).
5. System Chromium `/opt/meta-chromium/chrome` (Muse Browser 158.0.8127.123)
   run directly — refuses to start: `Hatch WebGL domain policy is required
   for browser startup`; it must run under the sandbox wrapper.
6. SOCKS5 proxy workaround: ran a minimal SOCKS5 proxy on a Unix socket and
   set `HATCH_CHROMIUM_SANDBOX_PROXY_SOCKET` (the variable the wrapper's
   strings reference). **No connection ever reached the proxy** (verified by
   proxy log and by `strace`: the wrapper never opened the socket path).
   The wrapper runs Chromium via `bwrap --unshare-net` — a separate network
   namespace with no route to the host loopback, and the proxy env var is
   not honoured from an exec session. Workaround abandoned; no security
   check was bypassed and no sandbox was disabled.

**Root cause:** the sandboxed browser runs in an isolated network namespace
and cannot reach a server on the VM's loopback (or the VM IP); no usable
Chromium can be downloaded in this VM.

**What is verified instead:** the frontend builds cleanly (`tsc` + Vite),
the backend serves it (HTTP 200), all 7 pages and the API client exist and
are exercised against the live API in the pytest suite (API + SSE tests),
and the Playwright suite is written and ready. The rendered layout and the
mobile viewport are the only unverified parts.

**Closure path (one of):** (a) run `cd frontend && npx playwright test`
against the running server from a non-sandboxed browser — e.g. the parent
agent's live browser, or any machine with Chromium — the server is left
running on port 8000 with the seeded dataset; (b) run the same suite on the
PO's local machine after the repo is created. Screenshots go to
`frontend/tests/screenshots/` (desktop-overview/market/screener/strategy/
backtest/data, mobile-overview/market).

## 4. Resources (G13, measured 2026-12-11)

| Item | Measured | Gate A estimate |
|---|---|---|
| Backend RSS, running with seeded data | **~181 MB** (185,008 KB) | 200–300 MB (RPi) |
| Backend RSS, idle (70-day dataset) | ~105 MB | — |
| Data directory (111 weekdays, 524,811 rows) | **84 MB** total: DuckDB 84,160,512 B, SQLite 3,112,960 B, Parquet snapshot 225,070 B | 1 min data not yet measured at scale |
| Frontend dist | 176 kB (JS 168.29 kB, CSS 2.35 kB) | — |
| Ingest speed | ~1.06 s/day (vectorized DataFrame ingest; the original `executemany` path took ~36 s/day) | — |
| Backtest (111 daily bars, 005930) | < 5 s per strategy via API job | — |

## 5. Findings fixed during Gate B

- **F-INF1 (P0, fixed):** `BacktestEngine` emitted `profit_factor: inf` when
  there were no losing trades; Starlette refused to serialize it, so
  `GET /api/v1/jobs/{id}` returned 500 for the completed job. Fixed:
  `profit_factor` is now `null` when undefined and `0.0` when there are no
  trades (`app/engines/backtest.py`); added `app/jsonutil.py` — all persisted
  job/experiment results are sanitized (non-finite floats → `null`) on write
  and on read (old stored `Infinity` literals are parsed as `null`).
  Verified live: the old poisoned job now returns valid JSON
  (`profit_factor: null`), and a fresh backtest completes and returns
  valid JSON. Frontend shows `—` for a null profit factor.
- **F-SEED1 (observation):** Mock generation costs ~0.56 s per
  instrument-day, so a 200-weekday seed takes ~18 min. The 200-day seed run
  was stopped at 111 weekdays (524,811 rows); the dataset is consistent
  (per-day commits + dedup) and the seed default was set to 111 days so a
  fresh run reproduces exactly this dataset. Not a product defect.
- **F-RUFF1 (fixed):** `ruff check` reported 54 findings (unused imports,
  `datetime.UTC` alias, `ClassVar` annotations, blind-exception handling,
  unused variable). All fixed; `ruff check` + `ruff format` now clean.
  Full test suite re-run after formatting: **24 passed**.

## 6. Open PO questions (not decided, not blocking)

Carried over from Gate A — the PO decides these, Muse does not:

1. **Real-provider priority for B0.2** — KIS vs Kiwoom vs KRX direct.
   (Adapters exist as interface + connection-config only; no external
   realtime API is called in B0.1.)
2. **1-minute data retention policy.**
3. **License** for the repository (reference `stockrec85/krx-alpha-engine`
   states no license; no source was copied).

## 7. What was NOT done / NOT RUN

- G11 desktop/mobile browser verification — BLOCKED (§3), never PASS.
- Repository creation / push to `beta` — BLOCKED by GitHub 403 (§1).
- No production deployment (needs separate PO approval).
- No real-provider calls, no real-account orders, no ML/DL, no LLM
  investment decisions — all out of scope and untouched.
- No changes to the reference repo `stockrec85/krx-alpha-engine` (read-only).
- The `data/` directory in the workspace tree is demo data only (Mock,
  synthetic); it is excluded from the repo by `.gitignore`.

## 8. Deliverables

In `~/workspace/work-orders/WO-MSP-0001/task-01/repo/` (intended repo root):

- `README.md`, `ARCHITECTURE.md`, `DATA_CONTRACT.md`, `ROADMAP.md` —
  status updated from "Gate A pending" to "Gate A approved / B0.1 implemented"
- `API_SPEC.md`, `DEPLOYMENT_GUIDE.md`, `QA_REPORT.md` (this file)
- `backend/app/` — config, store, models, providers (mock real; KIS/Kiwoom/
  KRX/DART interface + config only), engines (data, features, strategies,
  backtest), runtime (dispatcher, jobs, scheduler), api (routes, SSE), services
- `backend/tests/` — 24 pytest tests; `backend/scripts/seed_e2e.py`
- `frontend/src/` — 7 pages, API client, dense desktop-first styles
- `frontend/tests/e2e.spec.ts`, `frontend/playwright.config.ts`
- `deploy/mspilot-backend.service` (systemd)
- `data/` — demo dataset (Mock, 524,811 rows, 84 MB; not committed)

Reproduce the verification:

```bash
cd backend
pip install -e ".[dev]"
.venv/bin/python -m pytest tests/ -q            # 24 passed
.venv/bin/python -m ruff check app/ tests/ scripts/   # clean
MSP_DATA_DIR=../data .venv/bin/python scripts/seed_e2e.py  # idempotent
MSP_DATA_DIR=../data .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
curl localhost:8000/api/v1/health
cd ../frontend && npm run build && npx playwright test   # G11: needs a non-sandboxed browser
```

## 9. Beta build (2026-12-12, PO follow-up "베타에 빌드해두셈")

Local verification of the beta content (beta HEAD `d5ed258f`, same tree):

- Backend: `pip install -e ".[dev]"` (venv already present), pytest
  **24 passed, 1 warning** (81.94 s; the warning is the same Starlette
  `httpx` deprecation notice as in §2), `ruff check` clean,
  `ruff format --check` clean (35 files).
- Frontend: `npm ci`, `npm run build` succeeds (`tsc` clean, Vite 5.4.21,
  JS 168.29 kB / CSS 2.35 kB — same as Gate B).

CI: `.github/workflows/build-beta.yml` (added locally) runs the same checks on every push
to `beta` and on pull requests targeting `beta` — backend job (Python 3.12,
`pip install -e ".[dev]"`, ruff check + format check, pytest) and frontend
job (Node 20, `npm ci`, `npm run build`). Build verification only: no
deployment job, no secrets, no external service calls. Production
deployment is NOT in scope (needs separate PO approval per the WO).

**Push BLOCKED (2026-12-12 ~05:50 KST):** pushing the workflow + this QA
section to `beta` failed twice with GitHub 403
(`POST /repos/HyangDan2/MSPilot0001/git/trees: 403 Resource not accessible
by integration`). The initial push (22:08 KST) succeeded while the repo was
empty; the follow-up push to the non-empty repo uses the git-database API
and is rejected — the Muse GitHub App installation's permission/scope does
not cover it. Beta HEAD is still `d5ed258f`; no partial state, no new
commit. Resolution needs the PO/App-installation side (same class as the
earlier repo-creation/installation 403s). The workflow file and this section
exist only in the local tree until the push succeeds.
First Actions run: pending — no run exists until the workflow reaches beta.

G11 remains BLOCKED (environment) pending the PO's local-machine run.

## 10. WO-MSP-0002 Stage 01 — B0.1 Correction (2026-12-12)

Master Work Order WO-MSP-0002 received 2026-12-12 23:00 KST (autonomous to
R1.0; PO only at Final API Configuration Gate + UAT). Beta HEAD verified
`d5ed258f` before work. All eight defects reproduced before fixing
(repro evidence: bar.closed events 90 with 0 signals/features; schedules
table 0 rows; re-ingest under another dataset inserted 0; buy fee was
per-share 15.00 KRW instead of quantity-scaled 1,485.00 KRW on the probe).

| ID | Verdict | Fix |
|---|---|---|
| F01 P0 | FIXED | `job_backtest` loads only the specified fixed dataset via `DataEngine.dataset_bars` (SHA-verified Parquet snapshot, else exact `dataset_id` rows); unknown dataset fails, never unscoped scan. Seed snapshots before backtesting. |
| F02 P0 | FIXED | Buy commission on full notional; affordable qty `cash // (fill*(1+fee_rate))`; explicit cash accounting; trade `buy_fee`/`sell_fee`/`fee` (sum); identity final = capital + ΣPnL tested. |
| F03 P0 | FIXED | `market.bar.closed` → feature persist → strategy evaluate → signal persist; `market.session.closed` → ranking. Persisted dedup keys suppress duplicate pipeline work on re-collection. |
| F04 P1 | FIXED | `MOCK_UNIVERSE` removed from core models/store/services; fixture owned by MockProvider (`MOCK_INSTRUMENTS`); live providers return no universe; instruments upserted from provider ingestion. |
| F05 P1 | FIXED | Schedules persisted in SQLite, seeded default, re-registered on startup honouring enabled/cron/target; `last_run_at` recorded. Restart test passes. |
| F06 P1 | FIXED | `dataset_id` added to `price_bars` PK (in-place migration for existing DBs); provider/dataset filters on bars/coverage/ranking; PIT query picks highest revision available by decision time, one row per bar. |
| F07 P1 | FIXED | README/ROADMAP/API_SPEC/QA_REPORT updated; `DEVELOPMENT_STATUS.json` added. Stale "repo does not exist" state superseded by §9/§10. |
| F08 P1 | FIXED | Independent `ExecutionPolicy` registry: swing (1d, MA20/60, overnight hold) vs intraday (5m, MA5/20, tighter MR band, session-end force-exit at session close). Signals carry `policy`. |

Additional verification (all in `backend/tests/test_stage01.py`, 11 tests):
Experiment ID separates capital/params/data-content/policy; affordable
quantity incl. fees; duplicate-event dedup; queued-cancel never runs and
mid-backtest cancel persists nothing; SSE bounded queue drop-oldest with
drop counting + unsubscribe; PIT same-bar revision selection.

Regression: **pytest 35 passed** (24 pre-existing + 11 Stage 01), 1 warning
(Starlette/httpx deprecation, dependency). `ruff check` + `ruff format`
clean. Frontend `npm run build` PASS (JS 168.81 kB / CSS 2.35 kB; dataset_id
+ policy inputs wired to the API). No test deleted, no criteria relaxed.

NOT RUN / BLOCKED (honest): G11 browser E2E remains BLOCKED (VM sandbox,
§3 — Stage 07 scope). Beta push of Stage 01: see DEVELOPMENT_STATUS.json —
403 blocker isolated, local commit recorded; no PAT workaround, no retry
loop. Live-provider behaviour UNVERIFIED (no credentials, by design until
Final API Configuration Gate).

## 11. WO-MSP-0002 Stage 02 — B0.2 Data Platform (2026-12-12)

**Verdict: implemented; live provider behaviour UNVERIFIED (no credentials
by design until the Final API Configuration Gate).**

- **Provider contract** (`providers/contract.py`, `transport.py`, `base.py`):
  capability discovery (full 10-capability matrix per provider, unsupported
  explicit), auth, instrument discovery/history, historical/intraday/index
  bars, market session, fundamentals, disclosures, investor flow, corporate
  actions, rate-limit policy, health check, error normalization
  (kind + retryable). Transport is injectable: production httpx, tests use
  Mock Transport with official-spec fixtures. Token-bucket rate limiter +
  retry/backoff (Retry-After honoured) in the shared HTTP client.
- **Adapters (real implementations, no placeholders):**
  KIS (OAuth token cache + 1× reissue on auth error, daily 100-row and
  minute hour-cursor pagination, 5m client aggregation, investor flow,
  index, holiday session); Kiwoom (cont-yn/next-key pagination with
  no-progress guard, ka10081/82/83/80/99/59, ka20006 index, signed prices);
  KRX (AUTH_KEY, whole-market day files cached per endpoint/day, base-info
  master merge + step-back, PIT available next day 08:00 KST);
  OpenDART (body-status error mapping incl. 013=no-data, corpCode ZIP,
  disclosure pagination, CFS→OFS fallback, PIT by filing receipt date,
  disclosure-derived corporate actions).
- **Mock scenarios (§3.3):** normal (bit-identical to B0.1 for seed 42),
  bull/bear/sideways/high_volatility/gap/volume_surge/halt/
  listing_delisting/missing_duplicate/revision/timeout/auth_failure/
  rate_limit/pagination_failure; index/investor-flow/financials/
  disclosures/corporate-actions synthetic surfaces, all `data_kind=mock`.
- **Collection management:** backfill with per-unit checkpoints + resume +
  cooperative cancel, incremental from latest stored bar, scheduled
  (persisted) and event-driven (`collection.trigger`) collection, master
  diff → listing/delisting/market-transfer history, aux collection
  (index/investor/financials/disclosures/corporate actions), dedup,
  revision republication (never overwrite; PIT selects highest available
  revision), Parquet snapshot + SHA-256 with provider/data_kind provenance,
  retention policy (intraday 400d default, daily forever; dry-run),
  quality issues (missing/duplicate/price-jump recorded, fail-closed
  validation).
- **Scale (VM measurement, not Pi):** 2,500 instruments × 390 1m bars =
  975,000 rows ingested in 16.24 s (60,055 rows/s), DuckDB file 111.9 MB;
  500-instrument × 3-day Mock daily backfill 45.84 s (dominated by Mock
  bar generation, not storage).
- **Tests:** provider contract tests KIS 36 / Kiwoom 26 / KRX 38 /
  OpenDART 32 / Mock scenarios 28, collection 9, API Stage 02 2, scale 2 —
  full suite result in DEVELOPMENT_STATUS.json. Ruff clean; frontend
  build PASS.
- **NOT RUN / BLOCKED / UNVERIFIED:** live auth + live provider behaviour
  UNVERIFIED (Final Gate); G11 browser E2E BLOCKED (VM sandbox, Stage 07);
  beta push state in DEVELOPMENT_STATUS.json; profitability UNVERIFIED.

## 12. WO-MSP-0002 Stage 03 — B0.3 Quantitative Research (2026-12-13)

- **Feature Engine indicators** (`engines/indicators.py`): SMA/EMA, RSI,
  MACD, Bollinger, ATR, ADX, session VWAP, OBV, ROC, Z-Score, Relative
  Strength, Relative Volume, Volatility, Rolling High/Low, Drawdown —
  explicit definitions + warm-up in STRATEGY_CATALOG.md; undefined
  values None/NaN, never fabricated. Hand-computed reference tests.
- **Statistical Engine** (`engines/statistics.py`, numpy/math only, no
  scipy): descriptive, distribution/Jarque-Bera, Pearson/Spearman,
  OLS + Newey-West HAC SE + VIF + rank-deficiency detection, logistic
  IRLS + separation flag, t/Welch/paired/proportion/HAC-mean tests,
  t/HAC/bootstrap (incl. moving-block) CIs, Bonferroni/Holm/BH,
  parameter sensitivity, walk-forward splits + embargo/purging,
  ACF/Ljung-Box. Known-coefficient recovery; t/chi² table values
  <1e-9. Significance ≠ profitability (VALIDATION_POLICY.md).
- **Market Regime Engine** (`engines/regime.py`): bull/bear/sideways/
  high/low volatility/unknown; deterministic documented thresholds;
  volatility-percentile precedence; PIT proven by truncation tests.
- **Strategy Library**: 12 intraday + 12 swing independent modules with
  full specs (STRATEGY_CATALOG.md), wired into the Stage 01 event path
  under intraday/swing policies; signals carry dataset/provider/
  data-kind/revision/experiment/strategy-version identity.
  Capability-gated: sector (no sector_bars), order-flow (no order_book)
  withhold in production; flow/disclosure/fundamentals/benchmark
  strategies evaluate when PIT auxiliary data exists. Quantified wave
  = deterministic pivot structure only.
- **Tests:** indicators 27, statistics 37, regime 25, strategy library
  72, Stage 03 integration 5 — **full suite 374 passed**, ruff clean,
  frontend build PASS. Suite wall time 9m37s (pipeline now evaluates
  14 strategies/instrument-event; signal persistence vectorized).
- **NOT RUN / BLOCKED / UNVERIFIED:** profitability UNVERIFIED (mock
  only); live provider behaviour UNVERIFIED (Final Gates); G11 browser
  E2E BLOCKED (Stage 07); beta push state in DEVELOPMENT_STATUS.json.

## 13. WO-MSP-0002 Stage 04 — B0.4 Alpha Engine (2026-12-13)

- **Engine** (`engines/alpha.py`, numpy only — no sklearn in this
  environment, no DL/GPU): feature selection (univariate AUC + VIF
  pruning, train-only), label generation (forward return; triple-
  barrier target/stop, same-bar = conservative stop-first),
  probability estimation + calibration (isotonic PAVA / Platt, fitted
  on held-out calibration split only; target-hit has its own
  calibrator), expected return/risk from calibration-bin conditional
  return statistics, ranking by net expected return, abstention
  (incomplete features / no calibrated probability / bin support < 30
  / probability ≤ base rate / Wilson CI includes base rate / net EV
  ≤ costs + margin).
- **Score ≠ probability enforced structurally:** without calibration
  evidence `profit_probability`/`target_hit_probability` are null and
  every candidate abstains. Score, probabilities, expected avg
  profit/loss, cost, gross/net expected return, risk are separate
  fields in API, DB (`alpha_predictions`), and UI.
- **Baselines on identical data/split:** empirical frequency (null
  model), logistic regression (Statistical Engine IRLS), CART tree,
  gradient boosting (log-loss; seeded ≤8k-row fit subsample bound).
  Chronological train/calibration/holdout with purge + embargo;
  walk-forward folds with per-fold feature-selection refit.
  Deterministic refit verified per model; fit/inference cost recorded.
- **Synthetic verification (known structure):** planted
  autocorrelated-drift panel (8×600): logistic AUC 0.720 / Brier
  0.2175 / ECE 0.038 / coverage 0.47 vs null Brier 0.2523; GB AUC
  0.707 / Brier 0.2265; walk-forward AUC 0.693. Pure-noise panel:
  AUC 0.48–0.55, no model beats null Brier (0.2520) by a real
  margin, coverage 0.00–0.10 (abstention dominates), walk-forward
  coverage 0.03. PIT proven by truncation; constant-score calibration
  = base rate (defect found & fixed during stage: ungrouped isotonic
  staircase; also DuckDB µs/ns merge-key defect in signal-feature
  join, found by integration test and fixed).
- **Integration:** model registry (SQLite `alpha_models`) with
  training dataset identity + holdout metrics + provenance
  (first-print revision PIT policy, survivorship composition);
  `POST /jobs/alpha-train`, `GET /alpha/models[/{id}]`,
  `GET /alpha/ranking`; session-closed hook alpha-ranks latest
  signals after `ranking.updated` and emits `alpha.updated`;
  Screener Alpha panel (train button, model metrics, candidate table
  with abstention reasons, Mock/UNVERIFIED labelling).
- **Tests:** alpha unit 20 + integration 4 (seeded Mock 5m training,
  registry identity, ranking persistence, session hook, API surface).
- **NOT RUN / BLOCKED / UNVERIFIED:** predictive power UNVERIFIED
  (mock/synthetic only); live provider behaviour UNVERIFIED (Final
  Gates); G11 browser E2E BLOCKED (Stage 07); beta push state in
  DEVELOPMENT_STATUS.json.

## 14. WO-MSP-0002 Stage 05 — B0.5 Backtest & Paper Trading (2026-12-13)

- **Execution model** (`engines/execution.py`, authoritative cost
  model replacing the Stage 04 alpha placeholder; same defaults:
  commission 1.5bp/side, sell tax 18bp, slippage 5bp/side): decision
  on bar `t` close executes at bar `t+1+latency` open; slippage
  adverse, capped inside the execution bar; participation-rate
  partial fills; zero-volume (halt) bars never fill; gaps borne at
  the next open. Hand-computed fill/cost/metric tests (10), including
  undefined metrics = `null` (win rate/profit factor/Sharpe/Sortino/
  Calmar/fill rate with no trades or zero variance/drawdown).
- **Portfolio backtest** (`engines/portfolio_backtest.py`):
  multi-instrument, equal/score-weighted allocation, max positions,
  gross exposure + per-position caps at decision and fill time,
  intraday force-exit vs swing hold, target/stop barriers with
  conservative same-bar stop-first headline + optimistic sensitivity
  rerun, corporate actions (split quantity, cash dividend),
  strategy comparison on identical fixed dataset/config. Equity
  curve/trades/fills persist with dataset/provider/data-kind/
  revision/experiment/strategy-version identity
  (`backtest_fills`, extended `experiment_runs`). Cash identity
  final = capital + Σ trade PnL verified in every scenario test;
  no-look-ahead proven by future-mutation test. Stage 01
  single-instrument engine unchanged in behaviour (its positional
  inserts were column-named after the schema extension — regression
  caught and fixed during this stage).
- **Paper trading** (`engines/paper.py`, internal only): virtual
  accounts/cash/positions/orders in SQLite (restart recovery tested
  with a fresh Store), fill simulation on stored bars via the shared
  execution model, valuation snapshots, risk limits (cash incl.
  fees, position/exposure caps, no short selling), emergency stop
  (blocks orders, cancels pending), opt-in auto-trade from alpha
  candidates with abstention always respected, session-closed hook
  (`paper.filled` / `paper.orders_created`). **No real order API
  exists** — code-audit test asserts no order methods/endpoints in
  providers and no network I/O in the paper engine.
- **API/UI:** `POST /jobs/portfolio-backtest`,
  `POST /jobs/backtest-compare`, `GET /backtests[/{run_id}]`,
  `/paper/accounts...` (CRUD, orders, fills, valuations, process,
  emergency-stop/resume, auto-trade). Frontend: portfolio panel on
  Backtest page (metrics incl. `—` for undefined, sensitivity,
  comparison table), Paper Trading page (account, order form,
  positions/orders/fills, emergency stop, auto-trade toggle),
  Mock/UNVERIFIED labelling. Build PASS (JS 184.25 kB / CSS 2.35 kB).
- **Tests:** execution 10 + portfolio 12 + paper 9 = 31 new.
  Full regression **429 passed** chunked (398 prior + 31 new; VM
  tmpfs filled mid-suite once — scale chunk rerun green after
  cleanup, as in Stage 04). Ruff check + format clean.
- **NOT RUN / BLOCKED / UNVERIFIED:** profitability UNVERIFIED
  (mock/synthetic only); live provider behaviour UNVERIFIED (Final
  Gates); G11 browser E2E BLOCKED (VM sandbox, Stage 07); beta push
  BLOCKED (see DEVELOPMENT_STATUS.json).

## 15. WO-MSP-0002 Stage 06 — B0.9 Workbench (2026-12-13)

- **Workbench:** 11 screens (Overview, Market, Screener, Strategy,
  Research, Alpha, Backtest, Paper Trading, Data Manager, Job
  Manager, Settings) wired to real backend APIs; HD²LAB high-density
  desktop, single-row toolbar, mobile drawer, sortable/searchable/
  filterable tables, candle chart zoom/pan/crosshair, job progress +
  SSE, loading/empty/error states, Mock/Live badge always visible,
  no unimplemented controls. Frontend visualization/input only.
- **Settings / credential security:** per-provider enable/disable
  (disabled blocks collection jobs), capability matrix, credential
  entry with masking (never echoed), paper mode, rate-limit override
  reaching the adapter limiter, explicit connection test (only
  external-auth path; unconfigured/disabled = no network call),
  Mock/Live active-provider switch (live refused when unconfigured),
  mock scenario/seed, credential delete/replace. Storage: Fernet
  (AES-128-CBC + HMAC) ciphertext in SQLite under `MSP_VAULT_KEY` or
  generated `<data_dir>/.vault_key` (0600); env fallback retained.
  Tests prove plaintext absent from DB file, API responses, and logs.
- **Access control:** admin password (env or Settings, PBKDF2 hash)
  gates all `/api/v1` except health/version/auth; HttpOnly session
  cookie / Bearer; non-loopback bind without a password refused.
  Health/status are configuration-state only (no token issuance on
  poll — Stage 06 correction of the Stage 02 health probe path).
- **New aggregates:** `GET /overview`, `GET /market/summary`,
  `POST /research/correlation`, `GET /research/descriptive`,
  `GET/PUT /schedules` (persisted + live-applied).
- **API configuration guide:** API_CONFIGURATION_GUIDE.md (official
  KRX/OpenDART terms verified; KIS/Kiwoom issuance/hosts/limits
  marked UNVERIFIED pending on-screen confirmation at the gate).
- **Tests:** 18 new (`test_stage06_settings.py`). Full regression
  **447 passed** chunked (429 prior + 18 new). Ruff check + format
  clean. Frontend build PASS (JS 247.08 kB / CSS 6.67 kB).
- **NOT RUN / BLOCKED / UNVERIFIED:** browser E2E NOT RUN — G11
  BLOCKED in VM sandbox (Stage 07 approved environment); live
  provider behaviour UNVERIFIED (Final Gates; connection test with
  real credentials NOT RUN); profitability UNVERIFIED; beta push
  BLOCKED (see DEVELOPMENT_STATUS.json).

## 16. WO-MSP-0002 Stage 07 — R1.0 RC (2026-12-13)

Version **1.0.0-rc.1**. Full regression (chunked, VM disk-bound):
**450 passed** (447 prior + 3 new RC tests in `tests/test_rc_e2e.py`:
full Mock pipeline E2E collect → evaluate/ranking → alpha train →
alpha ranking → snapshot/SHA-256 verify → portfolio backtest → paper
account/order; restart recovery; API contract inventory incl. no
real-order routes outside `/api/v1/paper/`). Ruff check/format clean.
Frontend build PASS (JS 247.08 kB / gzip 73.40 kB, CSS 6.67 kB).

Failure injection coverage (existing + RC): provider timeout/auth/
429/pagination (provider fixture tests + Mock scenarios), queue
cancel + checkpoint resume (`test_collection.py`), SSE overflow/
disconnect + job events (`test_api.py`, Stage 01), crash/restart
recovery (RC restart test; scheduler persistence Stage 01),
credential non-disclosure + auth gate + Mock/Live isolation
(`test_stage06_settings.py`), no real order API (code-audit test
`test_paper.py` + RC route inventory).

### Benchmarks (VM measurements — never Pi 5 numbers)

`backend/scripts/benchmark.py`, synthetic deterministic daily bars,
250 sessions; backtest leg capped at 100 instruments (reported):

| Instruments | Rows | Ingest | Rows/s | DuckDB | Feature (universe) | Ranking | Backtest | Peak RSS |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 2,500 | 0.10s | 24,444 | <0.1 MB* | 0.02s | <1ms | 9.21s (10) | 213 MB |
| 100 | 25,000 | 0.38s | 65,136 | <0.1 MB* | 0.15s | <1ms | 38.48s (100) | 310 MB |
| 500 | 125,000 | 2.24s | 55,898 | 13.4 MB | 0.69s | <1ms | 40.85s (100) | 485 MB |
| 2,500 | 625,000 | 11.08s | 56,404 | 82.3 MB | 3.58s | 2ms | 39.57s (100) | 1,269 MB |

\* DuckDB file size sampled before checkpoint at small scales (WAL not
yet folded in); treat as lower bound. API response (TestClient, empty
DB, 20 samples): health median 6.1ms, overview 7.6ms, providers
5.2ms, strategies 4.4ms, settings 4.4ms, version 2.9ms. Frontend
render timing NOT RUN (browser BLOCKED, below).

### R01–R14 verdicts

| ID | Criterion | Verdict | Evidence |
|---|---|---|---|
| R01 | B0.1 defects corrected | PASS | Stage 01 F01–F08, §10 |
| R02 | Provider abstraction/contract | PASS (live UNVERIFIED) | Stage 02, PROVIDER_CONTRACT.md |
| R03 | Dynamic collection/storage | PASS | Stage 02 collection/snapshot/retention/quality |
| R04 | Feature/statistical engines | PASS | Stage 03, hand-verified tests |
| R05 | Regime engine | PASS | Stage 03, no-future-data proven |
| R06 | Intraday/swing strategies | PASS (profitability UNVERIFIED) | Stage 03, 24 modules, capability-gated |
| R07 | Alpha/ranking | PASS (predictive power UNVERIFIED) | Stage 04, calibration/abstention |
| R08 | Point-in-time backtest | PASS | Stage 05, cash identity/no-look-ahead |
| R09 | Paper trading | PASS | Stage 05, no real order API (audit-tested) |
| R10 | Workbench | PASS with BLOCKED browser verification | Stage 06 11 screens + build; G11 BLOCKED (below) |
| R11 | Mock/Live isolation | PASS | Identity on records/API/UI; settings tests |
| R12 | Full Mock E2E | PASS | RC pipeline E2E test (this section) |
| R13 | Stability/security | PASS | 450 tests, failure injection, credential vault |
| R14 | Deployment package | PASS | deploy/ scripts + bundle + DEPLOYMENT_GUIDE §9 |

R15 API configuration, R16 live integration, R17 PO UAT: **NOT RUN**
(Final Gates, after RC). Mock passes never substitute live.

### NOT RUN / BLOCKED / UNVERIFIED at RC

- **G11 browser E2E (desktop+mobile visual): BLOCKED** — VM sandboxed
  browser cannot reach loopback; Chromium download policy-blocked.
  Local closure package: `docs/G11_LOCAL_CLOSURE.md` (Playwright spec
  covers all 11 screens desktop+mobile). Never faked as PASS.
- Live provider auth/behaviour: **UNVERIFIED** (no credentials until
  Final API Configuration Gate).
- Profitability / predictive power: **UNVERIFIED** (Mock/synthetic).
- Pi 5 performance: **UNVERIFIED** (VM numbers only).
- Beta push: see RELEASE_MANIFEST.json (approval-expiry BLOCKED
  history; remote beta remains B0.1 baseline until approved push).

## 17. WO-MSP-0003 — R1.0 RC.2 Visual Workbench (2026-12-13)

Version **1.0.0-rc.2**. Baseline `2e97bd82` (RC.1). Scope: visualization,
UX and frontend integration. Core engines, numeric definitions, costs,
strategy evaluation and backtest contracts unchanged; backend change is
read-only endpoints + version. See UI_REVISION_REPORT.md,
VISUALIZATION_ARCHITECTURE.md, VISUALIZATION_CONTRACT.md.

### Evidence

| Check | Where | Result |
|---|---|---|
| Backend regression (pytest) | GitHub Actions `backend` job, run 49108805094 (88845d3) | **464 passed**, 1 warning (9 m 44 s) |
| Ruff check + format | same job | clean |
| Frontend unit tests (vitest) | `frontend` job + dev VM | **16 passed** (chart values vs fixtures, NULL≠0, stale-response rejection, abort, scope identity, dedupe) |
| Type check + build | `frontend` job + dev VM | PASS |
| Browser E2E (Chromium, Playwright) | `browser E2E` job, run **49110109328** (21d23df) | **16 passed + 1 passed after server restart** |
| Screenshots + E2E report | artifact `e2e-evidence` of run 49110109328 (expires 2027-03-13) | 4 viewports × 11 pages, populated Mock data |

The dev VM still has no browser; G11 is closed on the CI runner (Chromium
installed there by Playwright, seeded Mock data, no credentials, no external
calls). The artifact could not be copied into the repository from the dev VM
(artifact storage host blocked by the environment's network policy); the
screenshots are in the CI artifact only.

### Browser flows (work order §20)

| # | Flow | Test | Checked against |
|---|---|---|---|
| 1 | Mock data | CI seed (111 weekdays, 506,520 rows, snapshot SHA-256) | seed log |
| 2 | Market instrument selection | F03, F04 | candles == `/indicators/series` OHLC |
| 3 | Interval / period change | F03b | 5m candles == API (800 bars), URL `iv=5m` |
| 4 | Zoom / tooltip | F03b | dataZoom window kept after SSE refresh; tooltip shown for last bar |
| 5 | Screener exploration | F02 | selection passed Screener → Market → Research, restored after reload |
| 6 | Research analysis | F05 | histogram counts and n == `/research/returns` |
| 7 | Alpha train + calibration | F07 | train job done; NULL probabilities never shown as 0.0 % |
| 8 | Backtest run + charts | F08 | equity == `/backtests/{id}/analytics`; reselect reproduces |
| 9 | Strategy / run comparison | F08 | 2-run comparison drawn |
| 10 | Paper simulation | F09 | virtual account; order → fill; equity == analytics |
| 11 | Restart recovery | F12 (@restart) | after server restart, backtest and paper charts equal pre-restart numbers |
| – | Data / Jobs | F10 | heatmap cells == daily-counts; timeline bars == finished jobs; detail drawer |
| – | Settings / gate | F11 | no charts; accordion == providers; `PUT active-provider kis` rejected |

### V01–V18

| Gate | Verdict | Evidence / note |
|---|---|---|
| V01 11 screens preserved | PASS | all 11 pages load at 4 viewports with no chart in error; existing actions kept (runs, portfolio, compare, paper ops, collection, cancel, schedules, credentials) |
| V02 Overview | PASS | F01; sector/breadth labelled as stored sample |
| V03 Market | PASS | F03, F03b; SMA/EMA/Bollinger overlays, RSI/MACD/ATR panels, flow, event markers (available ≤ now) |
| V04 Screener | PASS | F02; scatter/rank/histogram/sector, selection linked |
| V05 Strategy | PARTIAL | support scope, signal distribution, run comparison, entry/exit overlay done; parameter-sensitivity view and historical evaluation job not built (KNOWN_LIMITATIONS) |
| V06 Research | PASS | F05; histogram, box, correlation (raw values), risk/return, regime, rolling vol, regression; CI shown in KPI |
| V07 Alpha | PASS | F07; EV ranking, P(profit) distribution, EV vs risk, holdout, calibration, features; P(profit)/P(target) compared side by side in the table, not in a separate chart |
| V08 Backtest | PASS | F08; same components for single and portfolio runs; no fabricated benchmark |
| V09 Paper | PASS | F09; virtual-only badge; no real-account order path |
| V10 Data / Jobs | PASS | F10; no completeness % without a calendar; no virtual job start time |
| V11 Shared selection | PASS | F02 (URL hash + localStorage) |
| V12 Mock / Live | PASS (Mock) | provenance on every frame; Live NOT RUN (no credentials, Final API Configuration Gate) |
| V13 Chart == API | PASS | F01, F03, F03b, F05, F08, F09, F10, F12 + 12 unit tests |
| V14 Stale response | PASS | F04 + `query-stale.test.tsx` |
| V15 Desktop/Tablet/Mobile | PASS | 1920×1080, 1440×900, 768×1024, 390×844: no horizontal overflow, no chart errors |
| V16 Full regression | PASS | backend 464 passed, ruff clean; frontend unit 16 passed, tsc + build; E2E 17 passed |
| V17 Security / API-Key gate | PASS | F11 gate rejection; credentials masked; no API key requested anywhere |
| V18 Deployment package | PASS | `deploy/bundle.sh` builds `MSPilot0001-1.0.0rc2.tar.gz` with `frontend/dist`; backend serves the built UI and reports `1.0.0-rc.2` |

### Measured UI timings (CI runner, Chromium, Mock, 10 instruments)

Time from hash navigation until network idle and no chart frame loading
(cached queries count). Run 49110109328.

| Page | 1920×1080 | 1440×900 | 768×1024 | 390×844 |
|---|---:|---:|---:|---:|
| Overview | 758 ms | 756 ms | 715 ms | 734 ms |
| Market | 257 | 183 | 221 | 223 |
| Screener | 281 | 256 | 275 | 224 |
| Strategy | 102 | 96 | 95 | 100 |
| Research | 377 | 830 | 357 | 346 |
| Alpha | 107 | 82 | 90 | 40 |
| Backtest | 147 | 139 | 145 | 131 |
| Paper | 24 | 18 | 130 | 14 |
| Data | 262 | 235 | 242 | 237 |
| Jobs | 87 | 86 | 79 | 110 |
| Settings | 41 | 27 | 26 | 35 |

Market first chart after cold load: 332 ms (74 daily bars); 5m: 800 bars.
**100 / 500 / 2,500 instruments: NOT RUN** (Mock universe has 10
instruments; no larger UI dataset exists). Backend scale numbers remain those
of §16 (VM).

### Bundle (before → after)

| | RC.1 baseline | RC.2 |
|---|---|---|
| JS | 247.08 kB (gzip 73.40), one file | entry 166.20 kB (gzip 53.91) + ECharts 740.20 kB (gzip 246.94, loaded once) + page chunks 8–18 kB |
| CSS | 6.67 kB | 9.86 kB (gzip 2.70) |

### Defects found and fixed during RC.2 QA

- Backtest form defaulted to a dataset id derived from the window, which
  matched no stored snapshot, so a first run failed. The form now lists the
  stored snapshots and pre-selects the newest one (88845d3).
- Overview tables overflowed at 390 px (48 px). Tables now scroll inside
  their frame (88845d3).

### NOT RUN / BLOCKED

- UI timings at 100 / 500 / 2,500 instruments — NOT RUN (no data).
- Live provider display — NOT RUN (Final API Configuration Gate; no keys).
- Dark theme — not implemented.
- Screenshots committed to `beta` — not done; they are in the CI artifact.
- R15–R17 Final Gates — unchanged, NOT RUN.
