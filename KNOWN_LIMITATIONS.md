# KNOWN_LIMITATIONS.md — MSPilot0001

## Live providers (Stage 02)

- **Live behaviour UNVERIFIED for KIS / Kiwoom / KRX / OpenDART.** Adapters
  are implemented against official API specifications and verified with
  Mock Transport + spec-shaped fixtures only. No credentials exist; live
  authentication, pagination quirks, and rate limits are verified at the
  Live Integration Gate after the Final API Configuration Gate.
- Rate-limit policies (KIS 20/s real, 5/s paper; Kiwoom 5/s; KRX 5/s +
  10,000/day; DART 5/s + 20,000/day) are documented/conservative defaults,
  not measured live limits.
- KRX Open API requires per-service approval in addition to the AUTH_KEY;
  a 401 may mean the specific service is not yet approved.
- Kiwoom investor-flow (ka10059) field details and weekly/monthly list-key
  naming are spec-derived and marked UNVERIFIED in code.
- OpenDART corporate actions are disclosure-derived (keyword-mapped);
  action terms (ratio, cash amount) are not parsed from filing bodies.
- Market-session calendars: KIS holiday API implemented; other providers
  use a weekday-rule approximation (Korean public holidays not modelled),
  labelled as such in responses.
- KIS/Kiwoom 5-minute bars: KIS aggregates 1-minute bars client-side;
  Kiwoom serves native 5-minute bars. Adjusted-price series are not
  collected yet (raw only); corporate-action adjustment is Stage 03+ work.

## Platform

- Beta push is BLOCKED (GitHub write permission/approval); development
  proceeds as local commits. See DEVELOPMENT_STATUS.json.
- G11 browser E2E remains BLOCKED in the VM sandbox (Stage 07 scope).
- Scale numbers are VM measurements, never Raspberry Pi measurements.
- Mock data is synthetic and labelled `data_kind=mock` everywhere; mock
  results are never real market performance. Profitability UNVERIFIED.
- Single managed worker: collection of the full universe is sequential
  per unit; batch ingestion is vectorized (see QA_REPORT scale section).

## Quantitative research (Stage 03)

- **Profitability UNVERIFIED for all 24 library strategies.** Mock-data
  tests verify deterministic rule function only. No strategy may be
  presented as profitable before real-data walk-forward/holdout
  validation (Stage 04/05 + Live Integration).
- Sector strategies (`intraday_sector_leadership`,
  `swing_sector_rotation`) and order-flow imbalance are implemented
  but capability-gated: no provider declares `sector_bars` or
  `order_book`, so they WITHHOLD in production wiring until such data
  is collected. Disclosure momentum uses filings only (no news/
  sentiment; filing content unparsed). Investor flow is daily
  granularity, so flow-confirmed intraday breakout confirmation lags
  the intraday signal by construction.
- Quantified wave pattern implements deterministic fractal-pivot
  HH/HL vs LH/LL structure only; subjective Elliott-wave
  interpretation is explicitly not implemented.
- Regime thresholds are documented engineering defaults, not fitted
  or validated on real market history.
- Indicator computation is pandas-based (~45 ms per instrument-event
  on VM at ≤100 bars); Stage 07 benchmarks will decide whether
  vectorization is required. VM numbers are not Pi measurements.

## Alpha Engine (Stage 04)

- **Predictive power UNVERIFIED.** All alpha training/validation so
  far is on Mock data or synthetic series; Brier/AUC/calibration
  numbers verify algorithm function only. No alpha output may be
  presented as expected real-market performance before Live
  Integration with sufficient real data.
- Cost policy defaults (commission 1.5bp/side, sell tax 18bp,
  slippage 5bp/side) are engineering placeholders; Stage 05 owns the
  authoritative cost model. Net expected return always shows its
  cost component.
- Training uses first-print bar revisions only (PIT); revised bars
  are excluded from features/labels by design, so training data can
  differ from latest-revision reads elsewhere.
- Gradient boosting fits on a seeded ≤8,000-row subsample when the
  panel is larger (compute bound for Pi-class hardware);
  calibration/holdout remain full-size.
- Model selection uses holdout Brier (reported as such) with
  walk-forward evidence; with small calibration splits probabilities
  may be unavailable and all candidates abstain — by design, not a
  defect.
- Alpha ranking candidates are the latest strategy-signal
  instruments; position sizing/portfolio construction is Stage 05.

## Backtest & Paper Trading (Stage 05)

- **Profitability UNVERIFIED.** Portfolio backtest and paper results
  so far are on Mock/synthetic data; they verify engine mechanics
  (costs, fills, caps, barriers, accounting identities), not strategy
  edge. No result may be presented as real performance.
- Exposure/position caps bind at decision and fill time; marked
  exposure can drift above the cap afterwards as positions appreciate
  (no forced trimming/rebalancing policy yet).
- Portfolio backtest evaluates the strategy per instrument per bar
  (PIT window); large universes × long intraday windows are
  compute-bound on VM-class hardware. Stage 07 benchmarks will
  quantify; VM numbers are not Pi measurements.
- Corporate actions apply splits (quantity) and cash dividends only;
  rights issues/mergers/spin-offs are recorded as unapplied events.
  Adjusted-price series are still not collected (raw only), so
  long-horizon backtests across splits rely on the action feed.
- Paper fills use stored bars (session-closed processing or explicit
  process call), not a live tick feed; intrabar order-book dynamics,
  queue position, and auction fills are not modelled. Limit/stop
  order types are not implemented (market orders only).
- Same-bar target+stop uses conservative stop-first by default; the
  optimistic sensitivity rerun bounds the ambiguity but neither is
  ground truth without tick data.

## Workbench & Settings (Stage 06)

- **Browser E2E NOT RUN / BLOCKED in this VM** (sandboxed browser
  cannot reach the local server; G11). The workbench is verified by
  API tests + TypeScript/Vite build only; desktop/mobile visual
  verification uses the local closure package
  (docs/G11_LOCAL_CLOSURE.md) in an approved environment.
- Credential vault protects against database-only disclosure, not
  host compromise: anyone able to read both `<data_dir>/.vault_key`
  (or `MSP_VAULT_KEY`) and `meta.sqlite` can decrypt. Keep the data
  directory private; prefer `MSP_VAULT_KEY` from a secret store for
  network-exposed deployments.
- Admin auth is a single shared password + HMAC session cookie; no
  per-user accounts, roles, or audit log. TLS is not terminated by
  the app — use a reverse proxy for any network exposure.
- Connection test performs the provider auth probe only (token issue
  / minimal read); it does not verify data coverage or correctness.
  `live_verified` stays `false` until the Live Integration Gate.
- Settings changes apply to new provider constructions (jobs,
  status); already-running jobs keep their starting configuration.
- Schedule edits apply live when the scheduler is running; the
  persisted table remains the source of truth across restarts.

## R1.0 RC (Stage 07)

- **G11 browser E2E BLOCKED in the dev VM** (sandboxed browser cannot
  reach loopback; Chromium download policy-blocked). Closure package:
  docs/G11_LOCAL_CLOSURE.md. API/unit/build evidence is not a
  substitute for browser PASS.
- **Live providers UNVERIFIED** until the Final API Configuration +
  Live Integration Gates (R15/R16). Adapters are official-spec
  implementations verified via Mock Transport fixtures only.
- **Profitability / predictive power UNVERIFIED** (Mock/synthetic
  only). No result in this system is investment advice.
- Benchmarks in QA_REPORT.md §16 are VM measurements, never
  Raspberry Pi 5 measurements; Pi performance is UNVERIFIED until
  measured on device.
- Beta push of Stages 01–07 is BLOCKED on approval expiry (remote
  beta remains the B0.1 baseline until a push is approved); local
  commit SHAs in RELEASE_MANIFEST.json are the traceable record.

## R1.0 RC.2 Workbench visualization (WO-MSP-0003)

- **Dark theme not implemented**; the HD²LAB light theme is the only theme.
- **Data completeness % is not computed**: there is no exchange trading
  calendar in the system, so Data Manager shows raw stored-bar counts per
  day and labels absent cells as "no stored bar", not "missing day".
- **Job start time is not recorded** (jobs store `created_at` and
  `updated_at` only). Job timeline bars are submit → finish and include
  queue wait; running jobs are drawn as point markers.
- **Collection throughput (rows/s) is not shown**: collection jobs do not
  report row counts per second.
- **Parameter-sensitivity chart not built**: the engine has no parameter-grid
  job, and a sensitivity view from fewer than two runs would be invented.
- **No historical strategy evaluation job**: Strategy shows the latest stored
  ranking and backtest entries/exits; past signals are not replayed, and the
  latest signal is never copied back in time.
- **UI timings at 100 / 500 / 2,500 instruments NOT RUN**: the Mock universe
  has 10 instruments. Only the 10-instrument timings measured by the CI
  browser run are reported.
- **Browser E2E runs on the GitHub Actions runner** (Chromium installed by
  Playwright there). The dev VM still has no browser; screenshots come from
  the CI artifact `e2e-evidence`.
- **ECharts chunk is ~740 kB raw / ~247 kB gzip**; it is loaded once and
  shared by all chart pages (Vite reports a >500 kB chunk warning for it).
- Breadth and sector charts use the **stored sample universe**, not the whole
  market; the frames say so.
- gh-pages (if published) is a static preview without a server; the real UI
  is the one served by the FastAPI backend from `frontend/dist`.
