// Paper / portfolio composition builders (virtual accounts only).
import { axisCommon, C, PALETTE, upDown, type Convention } from "../core/theme";
import { kstAxisLabel, kstDateTime, tsMs } from "../core/time";

const won = (v: number) => `${Math.round(v).toLocaleString("ko-KR")}`;

/** Cash vs invested (KRW), stacked area on a time axis. */
export function allocationOption(timestamps: string[], cash: (number | null)[], invested: (number | null)[]) {
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "axis", valueFormatter: (v: any) => (v === null || v === undefined ? "—" : `${won(v)} KRW`) },
    grid: { left: 78, right: 16, top: 26, bottom: 28 },
    xAxis: { type: "time", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: kstAxisLabel } },
    yAxis: { type: "value", name: "KRW", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: won }, nameTextStyle: { fontSize: 10, color: C.muted } },
    series: [
      { name: "Cash", type: "line", stack: "a", symbol: "none", areaStyle: { color: C.cash, opacity: 0.45 }, lineStyle: { width: 0 }, itemStyle: { color: C.cash }, data: timestamps.map((t, i) => [tsMs(t), cash[i]]) },
      { name: "Invested", type: "line", stack: "a", symbol: "none", areaStyle: { color: C.invested, opacity: 0.45 }, lineStyle: { width: 0 }, itemStyle: { color: C.invested }, data: timestamps.map((t, i) => [tsMs(t), invested[i]]) },
    ],
  };
}

/** Position treemap sized by market value (KRW), coloured by unrealized P/L sign. */
export function positionTreemapOption(positions: { instrument_id: string; name?: string; market_value: number | null; unrealized_pnl: number | null }[], convention?: Convention) {
  const { up, down } = upDown(convention);
  return {
    tooltip: { formatter: (p: any) => `${p.name}<br/>value ${won(p.value)}KRW<br/>unrealized ${p.data.pnl === null ? "—" : `${won(p.data.pnl)} KRW`}` },
    series: [
      {
        type: "treemap",
        roam: false,
        nodeClick: false,
        breadcrumb: { show: false },
        label: { fontSize: 11, formatter: (p: any) => `${p.name}\n${won(p.value)}` },
        data: positions
          .filter((p) => p.market_value !== null && (p.market_value as number) > 0)
          .map((p) => ({ name: p.name ?? p.instrument_id, value: p.market_value, pnl: p.unrealized_pnl, itemStyle: { color: p.unrealized_pnl === null ? C.neutral : p.unrealized_pnl >= 0 ? up : down } })),
      },
    ],
  };
}

/** Realized + unrealized P/L per instrument (KRW), stacked horizontal bars. */
export function pnlContributionOption(rows: { instrument_id: string; realized: number | null; unrealized: number | null }[]) {
  const names = rows.map((r) => r.instrument_id);
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: any) => (v === null || v === undefined ? "—" : `${won(v)} KRW`) },
    grid: { left: 64, right: 24, top: 26, bottom: 24 },
    yAxis: { type: "category", inverse: true, data: names, ...axisCommon() },
    xAxis: { type: "value", name: "KRW", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: won } },
    series: [
      { name: "Realized", type: "bar", stack: "p", data: rows.map((r) => r.realized), itemStyle: { color: PALETTE[0] } },
      { name: "Unrealized", type: "bar", stack: "p", data: rows.map((r) => r.unrealized), itemStyle: { color: PALETTE[1] } },
    ],
  };
}

/** Order / fill events on a time axis, one row per instrument. */
export function eventTimelineOption(events: { ts: string; type: string; side: string; status: string; instrument_id: string; quantity: number; price?: number }[], convention?: Convention) {
  const { up, down } = upDown(convention);
  const ids = [...new Set(events.map((e) => e.instrument_id))].sort();
  return {
    legend: { top: 0, textStyle: { fontSize: 10 }, data: ["order", "fill"] },
    tooltip: { formatter: (p: any) => `${p.data.e.type} ${p.data.e.side} ${p.data.e.instrument_id}<br/>${kstDateTime(p.data.e.ts)}<br/>qty ${p.data.e.quantity}${p.data.e.price ? ` @ ${won(p.data.e.price)}` : ""}<br/>${p.data.e.status}` },
    grid: { left: 64, right: 16, top: 26, bottom: 28 },
    xAxis: { type: "time", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: kstAxisLabel } },
    yAxis: { type: "category", data: ids, ...axisCommon() },
    series: ["order", "fill"].map((kind) => ({
      name: kind,
      type: "scatter",
      symbol: kind === "order" ? "emptyCircle" : "circle",
      symbolSize: kind === "order" ? 11 : 8,
      data: events
        .filter((e) => e.type === kind)
        .map((e) => ({ value: [tsMs(e.ts), ids.indexOf(e.instrument_id)], e, itemStyle: { color: String(e.side).toUpperCase() === "BUY" ? up : down } })),
    })),
  };
}
