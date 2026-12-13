# UI revision report — WO-MSP-0003 (R1.0 RC.1 → RC.2)

Baseline: `beta` @ `2e97bd82a38a866ae39f8704ec345a53a45fef99` (R1.0 RC.1).
Scope: visualization, UX and frontend integration only. Core engines, numeric
definitions, trading costs, strategy evaluation and backtest contracts are
unchanged; the backend gained only read-only endpoints (`/indices/*/series`,
`/market/breadth`, `/market/regime/series`, `/research/returns`,
`/research/risk-return`, `/backtests/{id}/analytics|benchmark|prices`,
`/paper/accounts/{id}/analytics`, `/data/daily-counts`) and a version bump.

## Baseline findings and resolution

| ID | Baseline finding | RC.2 resolution | Evidence |
|---|---|---|---|
| UI01 | Overview had no market time series | KOSPI/KOSDAQ close lines, breadth, sector change, alpha candidates, recent run returns | E2E F01 (plotted close == API) |
| UI02 | Alpha showed raw JSON | EV ranking, decisions, P(profit) histogram with NULLs excluded and counted, EV vs risk, holdout, calibration, features | E2E F07, unit test NULL≠0 |
| UI03 | Backtest was table-centric | Equity+drawdown (+server benchmark only), trade overlay, monthly, trade histogram, P/L, holding, exposure, costs, exits, run comparison | E2E F08, unit tests |
| UI04 | Paper had no valuation chart | Equity/drawdown, cash vs invested, exposure, positions treemap, P/L contribution, orders/fills timeline | E2E F09 |
| UI05 | Research lacked statistical charts | Return histogram, quartiles, correlation heatmap, risk/return, regime, rolling vol, regression | E2E F05, unit tests |
| UI06 | Selection state was per page | Shared workspace (instrument, market, interval, window, strategy, dataset) in URL hash + localStorage | E2E F02 (screener→market→research, reload) |
| UI07 | `useLoad` race: late responses overwrote newer ones | `useQuery`: latest-request-wins, AbortController, scoped cache identity, dedupe, SSE invalidation | E2E F04, unit `query-stale.test.tsx` |
| UI08 | E2E checked element presence only | E2E compares drawn chart values to the API response | `frontend/tests/workbench.spec.ts` |
| UI09 | Too much text | Chart-first grids, compact KPI rows, raw JSON moved to collapsed Diagnostics, forms moved to drawers | Screenshots |

## Page summary

| Page | Charts | Tables | Notes |
|---|---|---|---|
| Overview | 5 | 2 | sample-universe warnings on breadth/sector |
| Market | 2 (candles+indicators+volume, investor flow) | 2 | markers only where `available_at ≤ now` |
| Screener | 4 | 1 | score labelled "not a probability" |
| Strategy | 4 | 2 | support scope from capabilities |
| Research | 7 | 1 | |
| Alpha | 7 | 2 | NULL probability shown as "—" |
| Backtest | 10 (+2 compare) | 1 | no fabricated benchmark |
| Paper | 6 | 2 | virtual accounts only, badge on page |
| Data Manager | 6 | 1 | completeness % not computed (no exchange calendar) |
| Job Manager | 4 | 2 | no virtual start time; running jobs are markers |
| Settings | 0 (by design) | 1 | accordion, capability matrix, display convention, gate kept |

## Global UX

- Single-row workspace toolbar per page; navigation collapses to a hamburger
  drawer at ≤ 900 px; no hero blocks.
- Pages are lazy-loaded; ECharts is one shared chunk (see
  VISUALIZATION_ARCHITECTURE.md for bundle sizes).
- Provider switch changes the query scope, so results of the previous provider
  are never shown.

## Not done in RC.2

- Dark theme (light HD²LAB theme only).
- Parameter-sensitivity chart (needs ≥ 2 runs over a parameter grid; the engine
  has no grid job).
- UI timings at 100 / 500 / 2,500 instruments (Mock universe has 10).
