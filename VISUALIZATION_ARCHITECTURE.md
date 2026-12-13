# Visualization Architecture — R1.0 RC.2

Work order WO-MSP-0003. Scope: frontend visualization, UX and integration.
Backend core engines, numeric definitions, trading costs, strategy
evaluation and backtest contracts are unchanged; the backend gained only
read-only view endpoints (`backend/app/api/viz.py`).

## 1. Layers

```
frontend/src/
  state/
    workspace.tsx     shared selection (instrument, market, interval, from/to,
                      strategy, dataset) in URL hash + localStorage
    query.ts          request layer: latest-request-wins, AbortController,
                      provider/dataset cache scope, in-flight dedupe,
                      SSE invalidation, no stale display
  visualization/
    core/             echarts.ts (tree-shaken ECharts 5.6 registration, local
                      bundle, no CDN), EChart.tsx (wrapper), ChartFrame.tsx
                      (title, unit, Mock/Live badge, source, loading/empty/
                      error, notes), theme.ts (HD²LAB palette, up/down
                      convention), time.ts (KST axis/labels)
    financial/        market.ts: candles + overlays + indicator panels,
                      disclosure/corporate-action markers, investor flow,
                      index lines, backtest entry/exit overlay
    statistical/      stats.ts: histogram, box plot, correlation heatmap,
                      scatter (+API OLS fit), regime timeline, rank bars,
                      category bars, grid heatmap, calibration curve;
                      bins.ts: equal-width counting of API values only
    performance/      performance.ts: equity + benchmark + drawdown, monthly
                      heatmap, exposure, holding period, run comparison
    portfolio/        portfolio.ts: cash vs invested, position treemap,
                      P/L contribution, order/fill timeline
    ops/              jobs.ts: job timeline (recorded times only), state
                      distribution, durations, schedules
  components/viz.tsx  Kpi, Seg, WorkspaceBar, DetailDrawer, Diagnostics,
                      useConvention, useInstruments
  pages/*.tsx         11 screens, lazy-loaded
```

Chart builders are pure functions `(API payload) → ECharts option`. They
never fetch, never generate numbers and never rescale values except for
documented display transforms (drawdown sign flip, fraction → % label).
Unit tests (`src/__tests__/chart-values.test.ts`) feed captured Mock API
payloads and assert the plotted data equals the payload.

## 2. Chart engine

Apache ECharts 5.6.0, canvas renderer, imported through `echarts/core` with
only the charts/components used. Bundled locally into one chunk
(`assets/echarts-*.js`) shared by all screens; no CDN. It replaced the
hand-written SVG `CandleChart` and the SVG equity polyline.

`EChart.tsx` provides: ResizeObserver resize, dispose on unmount,
viewport (dataZoom) preserved when the same data identity updates,
`notMerge` replacement when identity changes, ARIA label + description,
optional `group` for crosshair/zoom linking, and a test hook
`window.__mspCharts[testId]` so browser E2E reads the rendered option.

Common chart features: title and unit (ChartFrame), axis names, legend,
axis/item tooltips, crosshair (`axisPointer: cross` on time charts),
inside + slider dataZoom (zoom/pan/range selection), responsive height,
loading / empty / error states (an empty state is a sentence, never a zero
chart), Mock/Live badge and source line, KST time axes.

## 3. Shared selection

`WorkspaceProvider` keeps one `Selection`. Changing it updates
`location.hash` (`#market?i=000660&iv=5m`) and localStorage, so a reload,
a shared link or a server restart restores the same view. Screener row
click → Market / Research / Backtest form use the same instrument;
strategy and dataset selections are shared the same way.

## 4. Data fetching (`state/query.ts`)

- Every query key is prefixed with the provider/dataset scope
  (`setQueryScope` on active-provider change clears the cache and aborts
  in-flight requests), so a provider switch never shows old results.
- A sequence counter accepts only the latest request for a hook; the
  superseded request is aborted through its AbortController.
- Data of a previous key is never returned for a new key (`dataKey`
  must equal the current key).
- Identical in-flight keys share one request.
- `refreshOn` SSE event types re-fetch in place (viewport kept).
- `useQuery(null)` = disabled; no "no data" is shown as success.

## 5. Page layout

Single-row desktop toolbar; on ≤ 900 px a hamburger opens a navigation
drawer. No hero sections. Each screen: workspace bar → compact KPI row →
charts (grid c2/c3, stacking to one column on narrow widths) → tables →
collapsible Diagnostics (raw JSON, full tables) → DetailDrawer for forms
and details. Settings has no charts.

## 6. Colours

Up/down follow the user's convention (Settings → Display): Korean default
up = red `#c81e1e`, down = blue `#1e6fd9`; international up = green,
down = red. Stored in localStorage `msp.colorConvention`, applied live via
the `msp:convention` event. Categorical palette in `theme.ts`.

## 7. Bundle

| Build | Entry JS | Chart engine | Page chunks | CSS |
|---|---|---|---|---|
| Baseline 2e97bd8 (SVG charts) | 247.08 kB (gzip 73.40) | — | — | 6.67 kB |
| RC.2 | 166.20 kB (gzip 53.91) | 740.20 kB (gzip 246.94), loaded with the first chart screen and cached | 8.6–18.0 kB each | 9.86 kB |

Measured with `vite build` (see QA_REPORT §17). Total JS grew because a
full chart engine replaced two hand-written SVG charts.

## 8. Not in scope / not done

- Dark theme: not implemented (HD²LAB light only).
- Parameter-sensitivity charts: shown only when ≥ 2 persisted runs of one
  strategy with different parameters exist; the Strategy drawer says so.
