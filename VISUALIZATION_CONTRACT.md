# Visualization contract (R1.0 RC.2)

Every chart in the Workbench, with the endpoint it reads, the fields it plots,
the unit shown on the frame, and every transform the UI applies. The UI never
generates returns, prices, probabilities or performance figures; it only
re-shapes server values (sorting, binning, unit scaling). Anything not listed
here is not plotted.

General rules (all charts)

- **Time axis:** server timestamps (UTC ISO or epoch) are rendered in KST
  (`Asia/Seoul`) by `visualization/core/format.ts`.
- **Up / down colours:** Korean convention by default (up red `#c81e1e`, down
  blue `#1e6fd9`); Settings → Display can switch to international. Applies to
  candles, volume, P/L bars, monthly returns, investor flow.
- **NULL:** a `null` from the server stays `null` (gap or "—"). It is never
  drawn as 0 and never shown as 0 %. Unit test: `chart-values.test.ts`.
- **Provenance:** every frame shows the provider and `data_kind`
  (`mock` / `live`) of the response; Mock data is labelled "MOCK".
- **Binning:** histograms use `binValues` (equal-width bins over the server
  values, count per bin); `n` is shown on the frame.
- **Identity:** each chart has `data-testid=<testId>`; E2E reads the drawn
  option from `window.__mspCharts[testId]` and compares it to the API.

## Overview (`#overview`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| ov-index | `/indices/0001/series`, `/indices/1001/series` | `timestamps`, `close` | index points, daily close, KST; no rebasing |
| ov-breadth | `/market/breadth` | `advance`, `decline`, `unchanged`, `no_change_data`, `universe_size` | instruments; stored sample, N shown |
| ov-sector | `/market/breadth` | `sectors[].mean_change_pct`, `with_change` | %p, equal-weighted mean over the stored sample (not market-wide), sorted |
| ov-alpha | `/alpha/ranking` | `net_expected_return`, `instrument_id` | fraction after cost; top N only |
| ov-runs | `/backtests` | `metrics.cumulative_return` (engine field) | cumulative return (fraction) per run, last 12 runs |
| (table) Top ranking | `/ranking` | `score` | score 0–100, a ranking signal, labelled "not a probability" |

## Market (`#market`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| market-candle | `/instruments/{id}/indicators/series` | `timestamps`, `open/high/low/close/volume`, indicator series (SMA, EMA, Bollinger, RSI, MACD) | KRW, shares, KST; OHLC → ECharts `[open, close, low, high]` (tested). Markers from `/disclosures` and `/corporate-actions` only where `available_at ≤ now` (no look-ahead) |
| market-flow | `/instruments/{id}/investor-flow` | net buy amount by investor type per day | 100M KRW (value ÷ 1e8) |

## Screener (`#screener`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| screener-scatter | `/research/risk-return` | annualised return, annualised volatility | annualised, 1d log returns, last ≤250 bars; points with `null` are counted as missing, not plotted |
| screener-rank | `/ranking?strategy_id=` | `score` | top / bottom N by score |
| screener-hist | `/ranking` | `score` | instruments per score bin |
| screener-sector | `/ranking` + `/instruments` | signal × sector | count of instruments matching filters |

## Strategy (`#strategy`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| strategy-support | `/strategies`, `/settings` | `required_capabilities` vs provider `capabilities` | 2 supported / 1 partial / 0 unsupported per provider |
| strategy-signals | `/ranking` | `signal` | instruments per signal (latest stored ranking) |
| strategy-compare | `/backtests` | `metrics` (return, MDD, Sharpe) | as reported by the engine |
| strategy-trades | `/backtests/{id}/prices` | `bars`, `entries`, `exits` | KRW, engine fill prices |

## Research (`#research`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| research-hist | `/research/returns` | `log_returns`, `stats.n` | log return per bar, count per bin |
| research-box | `/research/returns` | `stats` min/q1/median/q3/max | log return per bar |
| research-corr | `/research/correlation` | `matrix`, `observations` | raw Pearson coefficients (2-decimal label, 3-decimal tooltip) |
| research-rr | `/research/risk-return` | annualised return / volatility | as Screener |
| research-regime | `/market/regime/series` | `close`, `realized_vol`, `regime` | close KRW · annualised realised vol |
| research-vol | `/indicators/series` | rolling stdev | 20-bar stdev × √periods/year |
| research-reg | `/research/regression` | `alpha`, `beta`, `r2`, pairs | log return per bar on both axes; OLS line from server coefficients |

## Alpha (`#alpha`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| alpha-ev | `/alpha/ranking` | `net_expected_return` | fraction after costs |
| alpha-decisions | `/alpha/ranking` | `decision` | instruments per decision |
| alpha-prob | `/alpha/ranking` | `profit_probability` | calibrated probability per bin; **`null` probabilities are excluded and counted** ("n without probability"), never binned as 0 % |
| alpha-risk | `/alpha/ranking` | `net_expected_return`, `risk` | fraction |
| alpha-holdout | `/alpha/models/{id}` | holdout metrics per model vs null model | as reported |
| alpha-calibration | `/alpha/models/{id}` | calibration bins (predicted mean, observed freq) | holdout |
| alpha-features | `/alpha/models/{id}` | feature selection scores | ● selected / ○ dropped |

## Backtest (`#backtest`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| backtest-equity | `/backtests/{id}/analytics`, `/backtests/{id}/benchmark` | `equity.values`, `drawdown`, benchmark series | KRW; drawdown fraction below running peak (server); benchmark only if the server returns one (no fabricated benchmark) |
| backtest-trades | `/backtests/{id}/prices?instrument_id=` | bars, entries, exits | KRW, engine fill prices |
| backtest-monthly | analytics | `monthly_returns` | fraction, month-end equity vs previous |
| backtest-tradehist | analytics | `trade_return_histogram` / `trade_returns` | return per trade, trades per bin |
| backtest-pnl | analytics | `pnl_by_instrument` | KRW realised; click selects overlay instrument |
| backtest-holding | analytics | `holding_days`, trade returns | calendar days · fraction |
| backtest-exposure | analytics | `exposure` | invested / equity |
| backtest-costs | analytics | `costs.fees`, `costs.slippage`, `costs.tax`, `fill_stats.fill_rate` | KRW, sum over fills |
| backtest-exits | analytics | `exit_reasons` | trades |
| backtest-compare-equity / -bar | analytics of up to 4 runs | `equity`, `metrics` | warns when dataset / window / capital differ |

## Paper (`#paper`) — virtual accounts only

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| paper-equity | `/paper/accounts/{id}/analytics` | `equity`, `drawdown` | KRW · fraction below peak · KST |
| paper-alloc | analytics | `cash`, `positions_value` | KRW stacked |
| paper-exposure | analytics | `exposure` | positions value / equity |
| paper-positions | analytics | `pnl_by_instrument`, positions | area = market value KRW, colour = unrealised P/L sign |
| paper-pnl | analytics | `pnl_by_instrument[].realized/unrealized` | KRW |
| paper-events | analytics `events` | order created_at, fill ts | KST |

## Data Manager (`#data`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| data-providers | `/providers` | capabilities, health | 2 supported / 1 unsupported / 0 not reported |
| data-coverage | `/coverage` | stored bars per instrument and interval | stacked by interval |
| data-missing | `/data/daily-counts?interval=&days=&provider=` | bars per day (latest revision) | raw stored counts. **Completeness % is not computed** (no exchange calendar); "unsupported" interval shows empty with a note, absent cells are "no stored bar", not "missing day" |
| data-datasets | `/datasets` | `row_count` | rows per immutable snapshot |
| data-quality | `/quality-issues` | `check`, `severity` | count stacked by severity |
| data-throughput | `/jobs` (collection types) | `created_at`, `updated_at` | seconds submit → finish (includes queue wait); no rows/s because the job does not report it |

## Job Manager (`#jobs`)

| testId | Endpoint | Fields | Unit / transform |
|---|---|---|---|
| jobs-timeline | `/jobs` | `created_at`, `updated_at`, `status`, `type` | KST. Bars only for finished jobs (submit → finish). Queued / running jobs are point markers, because the server stores no start time; no virtual timeline is drawn |
| jobs-states | `/jobs` | `status` | count per state |
| jobs-durations | `/jobs` | finished jobs' `updated_at − created_at` | seconds by type |
| jobs-schedules | `/schedules` | `last_run`, `next_run` | as reported by the scheduler |

## Settings (`#settings`)

No charts by design. Capability matrix is a table (`/providers`), providers are
an accordion, credentials masked, no API key is requested by the UI.
