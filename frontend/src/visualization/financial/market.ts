// Market chart option builders (pure functions: API payload -> ECharts option).
// Every plotted number comes straight from the API payload; nothing is
// computed here except layout. Missing values stay null (gaps), never 0.
import type { IndicatorSeries } from "../../api";
import { axisCommon, C, PALETTE, upDown, type Convention } from "../core/theme";
import { kstBarLabel, kstDate } from "../core/time";

export type Overlay = "sma_5" | "sma_20" | "sma_60" | "ema_12" | "ema_26" | "bb";
export type Panel = "volume" | "rsi" | "macd" | "atr";

export interface MarketMarker {
  date: string; // YYYY-MM-DD (KST)
  label: string;
  kind: "disclosure" | "corporate_action";
}

export interface CandleInput {
  data: IndicatorSeries;
  overlays: Overlay[];
  panels: Panel[];
  markers?: MarketMarker[];
  convention?: Convention;
}

const OVERLAY_COLORS: Record<string, string> = {
  sma_5: "#ca8a04",
  sma_20: "#ea580c",
  sma_60: "#7c3aed",
  ema_12: "#0d9488",
  ema_26: "#2563eb",
};

export function candleOption({ data, overlays, panels, markers = [], convention }: CandleInput) {
  const { up, down } = upDown(convention);
  const x = data.timestamps.map((t) => kstBarLabel(t, data.interval));
  const o = data.ohlcv;
  // ECharts candlestick order: [open, close, low, high]
  const candles = x.map((_, i) =>
    [o.open[i], o.close[i], o.low[i], o.high[i]].some((v) => v === null)
      ? "-"
      : [o.open[i], o.close[i], o.low[i], o.high[i]],
  );
  const series: any[] = [
    {
      name: "OHLC",
      type: "candlestick",
      data: candles,
      itemStyle: { color: up, color0: down, borderColor: up, borderColor0: down },
      xAxisIndex: 0,
      yAxisIndex: 0,
      markPoint: markers.length
        ? {
            symbol: "pin",
            symbolSize: 26,
            label: { formatter: (p: any) => (p.data.kind === "disclosure" ? "D" : "C"), fontSize: 9, color: "#fff" },
            data: markers
              .map((m) => {
                const idx = x.findIndex((d) => d.slice(0, 10) === m.date);
                if (idx < 0 || o.high[idx] === null) return null;
                return {
                  name: m.label,
                  coord: [idx, o.high[idx]],
                  kind: m.kind,
                  itemStyle: { color: m.kind === "disclosure" ? C.warn : C.accent },
                };
              })
              .filter(Boolean),
          }
        : undefined,
    },
  ];
  for (const ov of overlays) {
    if (ov === "bb") {
      for (const [k, dash] of [["bb_upper", "dashed"], ["bb_mid", "solid"], ["bb_lower", "dashed"]] as const) {
        series.push({
          name: k,
          type: "line",
          data: data.series[k] ?? [],
          symbol: "none",
          connectNulls: false,
          lineStyle: { width: 1, type: dash, color: "#64748b" },
          xAxisIndex: 0,
          yAxisIndex: 0,
        });
      }
    } else {
      series.push({
        name: ov,
        type: "line",
        data: data.series[ov] ?? [],
        symbol: "none",
        connectNulls: false,
        lineStyle: { width: 1.2, color: OVERLAY_COLORS[ov] },
        itemStyle: { color: OVERLAY_COLORS[ov] },
        xAxisIndex: 0,
        yAxisIndex: 0,
      });
    }
  }

  // Layout: main panel + N lower panels, each with its own grid.
  const n = panels.length;
  const mainH = n === 0 ? 78 : n === 1 ? 58 : n === 2 ? 48 : n === 3 ? 40 : 34;
  const lowerH = n ? Math.floor((80 - mainH - 3 * n) / n) : 0;
  const grids: any[] = [{ left: 58, right: 16, top: "7%", height: `${mainH}%` }];
  const xAxes: any[] = [
    { type: "category", data: x, gridIndex: 0, boundaryGap: true, ...axisCommon(), axisLabel: { show: n === 0, color: C.muted, fontSize: 10 }, splitLine: { show: false } },
  ];
  const yAxes: any[] = [{ scale: true, gridIndex: 0, ...axisCommon(), name: "KRW", nameTextStyle: { color: C.muted, fontSize: 10 } }];
  panels.forEach((p, i) => {
    const gi = i + 1;
    const top = 7 + mainH + 3 + i * (lowerH + 3);
    grids.push({ left: 58, right: 16, top: `${top}%`, height: `${lowerH}%` });
    xAxes.push({
      type: "category",
      data: x,
      gridIndex: gi,
      boundaryGap: true,
      ...axisCommon(),
      axisLabel: { show: i === n - 1, color: C.muted, fontSize: 10 },
      splitLine: { show: false },
    });
    const name = p === "volume" ? "shares" : p === "rsi" ? "RSI" : p === "macd" ? "MACD" : "ATR (KRW)";
    yAxes.push({
      gridIndex: gi,
      scale: p !== "volume",
      splitNumber: 2,
      ...axisCommon(),
      name,
      nameTextStyle: { color: C.muted, fontSize: 10 },
      ...(p === "rsi" ? { min: 0, max: 100 } : {}),
    });
    if (p === "volume") {
      series.push({
        name: "volume",
        type: "bar",
        xAxisIndex: gi,
        yAxisIndex: gi,
        data: o.volume.map((v, k) => ({
          value: v,
          itemStyle: { color: (o.close[k] ?? 0) >= (o.open[k] ?? 0) ? up : down, opacity: 0.6 },
        })),
      });
    } else if (p === "rsi") {
      series.push({
        name: "rsi_14",
        type: "line",
        symbol: "none",
        xAxisIndex: gi,
        yAxisIndex: gi,
        data: data.series.rsi_14 ?? [],
        lineStyle: { width: 1.2, color: PALETTE[3] },
        markLine: { silent: true, symbol: "none", lineStyle: { type: "dashed", color: C.axis }, data: [{ yAxis: 30 }, { yAxis: 70 }] },
      });
    } else if (p === "macd") {
      series.push(
        { name: "macd", type: "line", symbol: "none", xAxisIndex: gi, yAxisIndex: gi, data: data.series.macd ?? [], lineStyle: { width: 1.2, color: PALETTE[0] } },
        { name: "macd_signal", type: "line", symbol: "none", xAxisIndex: gi, yAxisIndex: gi, data: data.series.macd_signal ?? [], lineStyle: { width: 1.2, color: PALETTE[1] } },
        {
          name: "macd_hist",
          type: "bar",
          xAxisIndex: gi,
          yAxisIndex: gi,
          data: (data.series.macd_hist ?? []).map((v) => (v === null ? null : { value: v, itemStyle: { color: v >= 0 ? up : down } })),
        },
      );
    } else if (p === "atr") {
      series.push({ name: "atr_14", type: "line", symbol: "none", xAxisIndex: gi, yAxisIndex: gi, data: data.series.atr_14 ?? [], lineStyle: { width: 1.2, color: PALETTE[2] } });
    }
  });
  const all = xAxes.map((_, i) => i);
  const startPct = x.length > 120 ? Math.round((1 - 120 / x.length) * 100) : 0;
  return {
    legend: { top: 0, left: 58, itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 10 }, data: series.filter((s) => s.type === "line").map((s) => s.name) },
    tooltip: { trigger: "axis", axisPointer: { type: "cross", link: [{ xAxisIndex: "all" }] }, confine: true },
    axisPointer: { link: [{ xAxisIndex: "all" }], label: { backgroundColor: "#475569" } },
    grid: grids,
    xAxis: xAxes,
    yAxis: yAxes,
    dataZoom: [
      { type: "inside", xAxisIndex: all, start: startPct, end: 100, zoomOnMouseWheel: true, moveOnMouseMove: true, preventDefaultMouseMove: false },
      { type: "slider", xAxisIndex: all, start: startPct, end: 100, height: 14, bottom: 4 },
    ],
    series,
  };
}

/** Investor net buying (KRW) per class over time, stacked bars. */
export function investorFlowOption(rows: any[], convention?: Convention) {
  const { up, down } = upDown(convention);
  const days = [...new Set(rows.map((r) => r.day))].sort();
  const classes = [...new Set(rows.map((r) => r.investor_class))].sort();
  const series = classes.map((cls, i) => ({
    name: cls,
    type: "bar",
    stack: "flow",
    data: days.map((d) => {
      const r = rows.find((x) => x.day === d && x.investor_class === cls);
      return r && r.net_buy_amount !== null ? r.net_buy_amount : null;
    }),
    itemStyle: { color: PALETTE[i % PALETTE.length] },
  }));
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "axis", valueFormatter: (v: any) => (v === null || v === undefined ? "—" : `${(v / 1e8).toLocaleString("ko-KR", { maximumFractionDigits: 1 })} × 100M KRW`) },
    grid: { left: 64, right: 12, top: 28, bottom: 40 },
    xAxis: { type: "category", data: days, ...axisCommon() },
    yAxis: { type: "value", name: "100M KRW", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => Math.round(v / 1e8).toLocaleString("ko-KR") } },
    dataZoom: [{ type: "inside" }, { type: "slider", height: 12, bottom: 4 }],
    series,
    color: [up, down],
  };
}

/** Index close line (KOSPI / KOSDAQ). */
export function indexLineOption(series: { name: string; timestamps: string[]; close: (number | null)[] }[]) {
  const x = [...new Set(series.flatMap((s) => s.timestamps))].sort();
  const labels = x.map(kstDate);
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "axis" },
    grid: series.map((_, i) => ({ left: 56, right: 12, top: `${8 + i * 46}%`, height: "36%" })),
    xAxis: series.map((_, i) => ({ type: "category", data: labels, gridIndex: i, ...axisCommon(), axisLabel: { show: i === series.length - 1, color: C.muted, fontSize: 10 } })),
    yAxis: series.map((s, i) => ({ type: "value", scale: true, gridIndex: i, name: `${s.name} pt`, splitNumber: 2, ...axisCommon(), nameTextStyle: { fontSize: 10, color: C.muted } })),
    series: series.map((s, i) => {
      const m = new Map(s.timestamps.map((t, k) => [t, s.close[k]]));
      return { name: s.name, type: "line", symbol: "none", xAxisIndex: i, yAxisIndex: i, data: x.map((t) => m.get(t) ?? null), lineStyle: { width: 1.4, color: PALETTE[i] }, areaStyle: { opacity: 0.06, color: PALETTE[i] } };
    }),
    dataZoom: [{ type: "inside", xAxisIndex: series.map((_, i) => i) }],
  };
}

export interface RunPrices {
  instrument_id: string;
  interval: string;
  timestamps: string[];
  open: (number | null)[];
  high: (number | null)[];
  low: (number | null)[];
  close: (number | null)[];
  trades: { entry_ts: string; entry_price: number | null; exit_ts: string; exit_price: number | null; return_pct: number | null; pnl: number | null }[];
}

/** Candles from the run's own dataset with the engine's entry / exit fills
 * pinned at their fill price (from /backtests/{id}/prices). */
export function tradeOverlayOption(p: RunPrices, convention?: Convention) {
  const { up, down } = upDown(convention);
  const x = p.timestamps.map((t) => kstBarLabel(t, p.interval));
  const idxOf = (ts: string) => {
    const label = kstBarLabel(ts, p.interval);
    return x.indexOf(label);
  };
  const candles = x.map((_, i) =>
    [p.open[i], p.close[i], p.low[i], p.high[i]].some((v) => v === null) ? "-" : [p.open[i], p.close[i], p.low[i], p.high[i]],
  );
  const pins: any[] = [];
  for (const t of p.trades) {
    const ei = idxOf(t.entry_ts);
    if (ei >= 0 && t.entry_price !== null) pins.push({ name: "Entry", coord: [ei, t.entry_price], value: "B", symbol: "triangle", symbolSize: 12, itemStyle: { color: up }, label: { show: false }, trade: t });
    const xi = idxOf(t.exit_ts);
    if (xi >= 0 && t.exit_price !== null) pins.push({ name: "Exit", coord: [xi, t.exit_price], value: "S", symbol: "triangle", symbolRotate: 180, symbolSize: 12, itemStyle: { color: down }, label: { show: false }, trade: t });
  }
  return {
    tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
    grid: { left: 64, right: 16, top: 16, bottom: 52 },
    xAxis: { type: "category", data: x, boundaryGap: true, ...axisCommon() },
    yAxis: { type: "value", scale: true, name: "KRW", ...axisCommon(), nameTextStyle: { fontSize: 10, color: C.muted } },
    dataZoom: [{ type: "inside" }, { type: "slider", height: 14, bottom: 6 }],
    series: [
      {
        name: p.instrument_id,
        type: "candlestick",
        data: candles,
        itemStyle: { color: up, color0: down, borderColor: up, borderColor0: down },
        markPoint: {
          data: pins,
          tooltip: {
            formatter: (m: any) => {
              const t = m.data.trade;
              const r = t.return_pct === null ? "—" : `${(t.return_pct * 100).toFixed(2)}%`;
              return `${m.name} ${m.name === "Entry" ? kstDate(t.entry_ts) : kstDate(t.exit_ts)}<br/>price ${(m.name === "Entry" ? t.entry_price : t.exit_price)?.toLocaleString("ko-KR")}<br/>trade return ${r}`;
            },
          },
        },
      },
    ],
  };
}
