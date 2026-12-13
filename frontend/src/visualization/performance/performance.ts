// Backtest / paper performance builders. Equity, drawdown, monthly returns
// and trade statistics come from /backtests/{id}/analytics or
// /paper/accounts/{id}/analytics; benchmark only from real stored data.
import { axisCommon, C, PALETTE, upDown, type Convention } from "../core/theme";
import { kstAxisLabel, kstDate, tsMs } from "../core/time";

const won = (v: number) => `${Math.round(v).toLocaleString("ko-KR")}`;
const pct = (v: number, d = 1) => `${(v * 100).toFixed(d)}%`;

export interface EquitySeries {
  name: string;
  timestamps: string[];
  values: (number | null)[];
  color?: string;
  dashed?: boolean;
}

/** Equity (KRW) on a time axis + drawdown panel (fraction, below 0). */
export function equityDrawdownOption(curves: EquitySeries[], drawdown: { name: string; timestamps: string[]; values: (number | null)[] }[], o: { markers?: { ts: string; value: number; side: "entry" | "exit"; label: string }[]; convention?: Convention } = {}) {
  const { up, down } = upDown(o.convention);
  const series: any[] = curves.map((c, i) => ({
    name: c.name,
    type: "line",
    symbol: "none",
    xAxisIndex: 0,
    yAxisIndex: 0,
    data: c.timestamps.map((t, k) => [tsMs(t), c.values[k]]),
    lineStyle: { width: 1.5, color: c.color ?? PALETTE[i], type: c.dashed ? "dashed" : "solid" },
    itemStyle: { color: c.color ?? PALETTE[i] },
  }));
  if (o.markers?.length) {
    series.push({
      name: "trades",
      type: "scatter",
      xAxisIndex: 0,
      yAxisIndex: 0,
      symbol: "triangle",
      symbolSize: 9,
      data: o.markers.map((m) => ({
        value: [tsMs(m.ts), m.value],
        name: m.label,
        symbolRotate: m.side === "exit" ? 180 : 0,
        itemStyle: { color: m.side === "entry" ? up : down },
      })),
      tooltip: { formatter: (p: any) => p.name },
    });
  }
  drawdown.forEach((d, i) => {
    series.push({
      name: d.name,
      type: "line",
      symbol: "none",
      xAxisIndex: 1,
      yAxisIndex: 1,
      data: d.timestamps.map((t, k) => [tsMs(t), d.values[k] === null ? null : -(d.values[k] as number)]),
      lineStyle: { width: 1, color: i === 0 ? C.drawdown : PALETTE[(i + 1) % PALETTE.length] },
      areaStyle: i === 0 ? { color: C.drawdown, opacity: 0.18 } : undefined,
    });
  });
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "axis", axisPointer: { type: "cross", link: [{ xAxisIndex: "all" }] }, confine: true },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [
      { left: 78, right: 16, top: 28, height: "56%" },
      { left: 78, right: 16, top: "74%", height: "16%" },
    ],
    xAxis: [
      { type: "time", gridIndex: 0, ...axisCommon(), axisLabel: { show: false } },
      { type: "time", gridIndex: 1, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: kstAxisLabel } },
    ],
    yAxis: [
      { type: "value", scale: true, gridIndex: 0, name: "KRW", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: won }, nameTextStyle: { fontSize: 10, color: C.muted } },
      { type: "value", gridIndex: 1, name: "drawdown", max: 0, splitNumber: 2, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => pct(v, 1) }, nameTextStyle: { fontSize: 10, color: C.muted } },
    ],
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1] }, { type: "slider", xAxisIndex: [0, 1], height: 12, bottom: 2 }],
    series,
  };
}

/** Year x month heatmap of monthly returns (fraction). Absent months stay blank. */
export function monthlyHeatmapOption(months: { month: string; return: number | null }[], convention?: Convention) {
  const { up, down } = upDown(convention);
  const years = [...new Set(months.map((m) => m.month.slice(0, 4)))].sort();
  const mm = ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12"];
  const data = months.map((m) => [mm.indexOf(m.month.slice(5, 7)), years.indexOf(m.month.slice(0, 4)), m.return === null ? "-" : m.return]);
  const vals = months.map((m) => Math.abs(m.return ?? 0));
  const lim = Math.max(0.005, ...vals);
  return {
    tooltip: { formatter: (p: any) => `${years[p.value[1]]}-${mm[p.value[0]]}: ${p.value[2] === "-" ? "—" : pct(p.value[2], 2)}` },
    grid: { left: 48, right: 64, top: 8, bottom: 24 },
    xAxis: { type: "category", data: mm.map((m) => `${Number(m)}`), splitArea: { show: true }, axisLabel: { fontSize: 10 } },
    yAxis: { type: "category", data: years, splitArea: { show: true }, axisLabel: { fontSize: 10 } },
    visualMap: { min: -lim, max: lim, calculable: true, orient: "vertical", right: 0, top: "middle", itemHeight: 80, inRange: { color: [down, "#f8fafc", up] }, formatter: (v: number) => pct(v, 1), textStyle: { fontSize: 10 } },
    series: [{ type: "heatmap", data, label: { show: true, fontSize: 9, formatter: (p: any) => (p.value[2] === "-" ? "" : pct(p.value[2], 1)) } }],
  };
}

/** Exposure (fraction of equity) over time. */
export function exposureOption(timestamps: string[], exposure: (number | null)[]) {
  return {
    tooltip: { trigger: "axis", valueFormatter: (v: any) => (v === null || v === undefined ? "—" : pct(v, 1)) },
    grid: { left: 52, right: 16, top: 12, bottom: 28 },
    xAxis: { type: "time", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: kstAxisLabel } },
    yAxis: { type: "value", min: 0, name: "exposure", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => pct(v, 0) }, nameTextStyle: { fontSize: 10, color: C.muted } },
    series: [{ name: "exposure", type: "line", step: "end", symbol: "none", areaStyle: { opacity: 0.15, color: C.invested }, lineStyle: { color: C.invested, width: 1.2 }, data: timestamps.map((t, i) => [tsMs(t), exposure[i]]) }],
  };
}

/** Holding period (days) vs trade return (fraction), one dot per trade. */
export function holdingScatterOption(trades: { entry_ts: string; exit_ts: string; return_pct: number | null; instrument_id: string }[], holding: (number | null)[], convention?: Convention) {
  const { up, down } = upDown(convention);
  return {
    tooltip: { formatter: (p: any) => `${p.value[2]}<br/>held ${p.value[0].toFixed(1)} d<br/>return ${pct(p.value[1], 2)}<br/>${p.value[3]}` },
    grid: { left: 52, right: 16, top: 12, bottom: 36 },
    xAxis: { type: "value", name: "holding days (calendar)", nameLocation: "middle", nameGap: 22, ...axisCommon() },
    yAxis: { type: "value", name: "trade return", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => pct(v, 1) }, nameTextStyle: { fontSize: 10, color: C.muted } },
    series: [
      {
        type: "scatter",
        symbolSize: 9,
        data: trades
          .map((t, i) => (holding[i] === null || t.return_pct === null ? null : { value: [holding[i], t.return_pct, t.instrument_id, `${kstDate(t.entry_ts)} → ${kstDate(t.exit_ts)}`], itemStyle: { color: (t.return_pct as number) >= 0 ? up : down } }))
          .filter(Boolean),
        markLine: { silent: true, symbol: "none", lineStyle: { color: C.axis }, data: [{ yAxis: 0 }] },
      },
    ],
  };
}

/** Strategy / run comparison: grouped bars per metric (each metric its own unit). */
export function runComparisonOption(runs: { label: string; metrics: Record<string, number | null> }[], metric: string, unit: "fraction" | "count" | "ratio" | "won", convention?: Convention) {
  const { up, down } = upDown(convention);
  const fmt = unit === "fraction" ? (v: number) => pct(v, 2) : unit === "won" ? won : (v: number) => v.toFixed(unit === "count" ? 0 : 2);
  return {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: any) => (v === null || v === undefined ? "—" : fmt(v)) },
    grid: { left: 60, right: 12, top: 14, bottom: 56 },
    xAxis: { type: "category", data: runs.map((r) => r.label), ...axisCommon(), axisLabel: { color: C.muted, fontSize: 9, rotate: 25, interval: 0 } },
    yAxis: { type: "value", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: fmt } },
    series: [
      {
        name: metric,
        type: "bar",
        data: runs.map((r) => {
          const v = r.metrics[metric];
          return v === null || v === undefined ? null : { value: v, itemStyle: { color: unit === "fraction" && metric !== "max_drawdown" && metric !== "win_rate" ? (v >= 0 ? up : down) : PALETTE[0] } };
        }),
        label: { show: true, position: "top", fontSize: 9, formatter: (p: any) => fmt(p.value) },
      },
    ],
  };
}
