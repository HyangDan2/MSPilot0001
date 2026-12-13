// Statistical chart builders. Inputs are API payloads (Statistical Engine
// output); this file only lays them out.
import { axisCommon, C, PALETTE, REGIME_COLORS, upDown, type Convention } from "../core/theme";
import { kstBarLabel, kstDate } from "../core/time";

const pct = (v: number | null | undefined, d = 2) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : `${(v * 100).toFixed(d)}%`);

/** Histogram from server-side bins (edges length = counts length + 1). */
export function histogramOption(h: { edges: number[]; counts: number[] }, opts: { unit: "fraction" | "raw"; name: string; markers?: { value: number; label: string }[]; convention?: Convention }) {
  const { up, down } = upDown(opts.convention);
  const fmt = (v: number) => (opts.unit === "fraction" ? `${(v * 100).toFixed(2)}%` : v.toFixed(2));
  const labels = h.counts.map((_, i) => `${fmt(h.edges[i])} ~ ${fmt(h.edges[i + 1])}`);
  return {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 44, right: 12, top: 16, bottom: 46 },
    xAxis: { type: "category", data: labels, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 9, rotate: 35, interval: Math.max(0, Math.floor(labels.length / 6) - 1), formatter: (v: string) => v.split(" ~ ")[0] } },
    yAxis: { type: "value", name: "count", minInterval: 1, ...axisCommon(), nameTextStyle: { fontSize: 10, color: C.muted } },
    series: [
      {
        name: opts.name,
        type: "bar",
        barCategoryGap: "4%",
        data: h.counts.map((c, i) => ({ value: c, itemStyle: { color: (h.edges[i] + h.edges[i + 1]) / 2 >= 0 ? up : down, opacity: 0.75 } })),
        markLine: opts.markers?.length
          ? {
              symbol: "none",
              label: { fontSize: 9, formatter: (p: any) => p.name },
              lineStyle: { color: C.text, type: "dashed" },
              data: opts.markers
                .map((m) => {
                  const idx = h.counts.findIndex((_, i) => m.value >= h.edges[i] && m.value <= h.edges[i + 1]);
                  return idx < 0 ? null : { name: m.label, xAxis: idx };
                })
                .filter(Boolean),
            }
          : undefined,
      },
    ],
  };
}

/** Box plot from engine quantiles: [min, q1, median, q3, max] per row. */
export function boxplotOption(rows: { name: string; min: number; q1: number; median: number; q3: number; max: number }[], unit: "fraction" | "raw") {
  const fmt = (v: number) => (unit === "fraction" ? pct(v) : v.toFixed(2));
  return {
    tooltip: {
      trigger: "item",
      formatter: (p: any) => {
        const [, mn, q1, md, q3, mx] = p.value;
        return `${p.name}<br/>max ${fmt(mx)}<br/>Q3 ${fmt(q3)}<br/>median ${fmt(md)}<br/>Q1 ${fmt(q1)}<br/>min ${fmt(mn)}`;
      },
    },
    grid: { left: 70, right: 16, top: 12, bottom: 28 },
    yAxis: { type: "category", data: rows.map((r) => r.name), ...axisCommon() },
    xAxis: { type: "value", scale: true, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => fmt(v) } },
    series: [{ type: "boxplot", data: rows.map((r) => [r.min, r.q1, r.median, r.q3, r.max]), itemStyle: { color: "#dbeafe", borderColor: PALETTE[0] } }],
  };
}

/** Correlation heatmap with the coefficient printed in each cell. */
export function correlationOption(ids: string[], names: string[], matrix: (number | null)[][]) {
  const data: any[] = [];
  matrix.forEach((row, i) => row.forEach((v, j) => data.push([j, i, v === null ? "-" : v])));
  return {
    tooltip: { formatter: (p: any) => `${names[p.value[1]]} × ${names[p.value[0]]}<br/>r = ${p.value[2] === "-" ? "—" : Number(p.value[2]).toFixed(3)}` },
    grid: { left: 90, right: 70, top: 10, bottom: 70 },
    xAxis: { type: "category", data: names, axisLabel: { rotate: 40, fontSize: 10 }, splitArea: { show: true } },
    yAxis: { type: "category", data: names, axisLabel: { fontSize: 10 }, splitArea: { show: true } },
    visualMap: { min: -1, max: 1, calculable: true, orient: "vertical", right: 4, top: "middle", itemHeight: 120, inRange: { color: ["#1e6fd9", "#f8fafc", "#c81e1e"] }, text: ["+1", "−1"], textStyle: { fontSize: 10 } },
    series: [{ type: "heatmap", data, label: { show: ids.length <= 12, fontSize: 9, formatter: (p: any) => (p.value[2] === "-" ? "" : Number(p.value[2]).toFixed(2)) }, emphasis: { itemStyle: { borderColor: "#111", borderWidth: 1 } } }],
  };
}

export interface ScatterPoint {
  id: string;
  name: string;
  x: number | null;
  y: number | null;
  group?: string;
  size?: number | null;
}

/** Generic scatter; points with a null coordinate are NOT plotted (and
 * are reported separately by the caller), never placed at 0. */
export function scatterOption(points: ScatterPoint[], o: { xName: string; yName: string; xFmt: (v: number) => string; yFmt: (v: number) => string; selected?: string; highlight?: Set<string>; fit?: { intercept: number; slope: number } | null; zeroLines?: boolean }) {
  const groups = [...new Set(points.map((p) => p.group ?? ""))];
  const valid = points.filter((p) => p.x !== null && p.y !== null);
  const series: any[] = groups.map((g, gi) => ({
    name: g || "instruments",
    type: "scatter",
    symbolSize: (v: any) => (v[3] === o.selected ? 16 : 9),
    data: valid
      .filter((p) => (p.group ?? "") === g)
      .map((p) => ({
        value: [p.x, p.y, p.name, p.id],
        itemStyle: {
          color: PALETTE[gi % PALETTE.length],
          opacity: o.highlight && o.highlight.size && !o.highlight.has(p.id) ? 0.18 : 0.9,
          borderColor: p.id === o.selected ? "#111" : undefined,
          borderWidth: p.id === o.selected ? 2 : 0,
        },
      })),
    label: { show: valid.length <= 30, formatter: (p: any) => p.value[2], position: "right", fontSize: 9, color: C.muted },
  }));
  if (o.fit && valid.length) {
    const xs = valid.map((p) => p.x as number);
    const lo = Math.min(...xs);
    const hi = Math.max(...xs);
    series.push({
      name: "OLS fit",
      type: "line",
      symbol: "none",
      lineStyle: { color: C.text, type: "dashed", width: 1.2 },
      data: [
        [lo, o.fit.intercept + o.fit.slope * lo],
        [hi, o.fit.intercept + o.fit.slope * hi],
      ],
    });
  }
  return {
    legend: groups.length > 1 || o.fit ? { top: 0, textStyle: { fontSize: 10 } } : undefined,
    tooltip: { trigger: "item", formatter: (p: any) => (p.seriesType === "line" ? "OLS fit" : `${p.value[2]} (${p.value[3]})<br/>${o.xName}: ${o.xFmt(p.value[0])}<br/>${o.yName}: ${o.yFmt(p.value[1])}`) },
    grid: { left: 60, right: 24, top: 28, bottom: 44 },
    xAxis: { type: "value", scale: true, name: o.xName, nameLocation: "middle", nameGap: 26, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: o.xFmt }, splitLine: { lineStyle: { color: C.grid } } },
    yAxis: { type: "value", scale: true, name: o.yName, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: o.yFmt }, nameTextStyle: { fontSize: 10, color: C.muted } },
    dataZoom: [{ type: "inside", xAxisIndex: 0 }, { type: "inside", yAxisIndex: 0 }],
    series,
  };
}

/** Regime per bar as a coloured strip + close line. */
export function regimeTimelineOption(r: { timestamps: string[]; regime: string[]; close: (number | null)[]; realized_vol: (number | null)[]; interval?: string }) {
  const x = r.timestamps.map((t) => (r.interval ? kstBarLabel(t, r.interval) : kstDate(t)));
  const kinds = Object.keys(REGIME_COLORS);
  return {
    legend: { top: 0, textStyle: { fontSize: 10 }, data: ["close", "realized_vol"] },
    tooltip: { trigger: "axis", formatter: (ps: any[]) => {
      const i = ps[0].dataIndex;
      return `${x[i]}<br/>regime: <b>${r.regime[i]}</b><br/>close ${r.close[i] ?? "—"}<br/>realized vol ${pct(r.realized_vol[i])}`;
    } },
    grid: [
      { left: 60, right: 56, top: 26, height: "52%" },
      { left: 60, right: 56, top: "72%", height: "10%" },
    ],
    xAxis: [
      { type: "category", data: x, gridIndex: 0, ...axisCommon(), axisLabel: { show: false } },
      { type: "category", data: x, gridIndex: 1, ...axisCommon() },
    ],
    yAxis: [
      { type: "value", scale: true, gridIndex: 0, name: "KRW", ...axisCommon(), nameTextStyle: { fontSize: 10, color: C.muted } },
      { type: "value", gridIndex: 0, name: "ann. vol", position: "right", ...axisCommon(), splitLine: { show: false }, axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => pct(v, 0) }, nameTextStyle: { fontSize: 10, color: C.muted } },
      { type: "value", gridIndex: 1, show: false, min: 0, max: 1 },
    ],
    visualMap: {
      type: "piecewise",
      seriesIndex: 2,
      dimension: 2,
      show: true,
      orient: "horizontal",
      bottom: 0,
      left: "center",
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 10 },
      pieces: kinds.map((k, i) => ({ value: i, label: k, color: REGIME_COLORS[k] })),
    },
    series: [
      { name: "close", type: "line", symbol: "none", xAxisIndex: 0, yAxisIndex: 0, data: r.close, lineStyle: { width: 1.3, color: C.text } },
      { name: "realized_vol", type: "line", symbol: "none", xAxisIndex: 0, yAxisIndex: 1, data: r.realized_vol, lineStyle: { width: 1, color: C.warn } },
      { name: "regime", type: "bar", xAxisIndex: 1, yAxisIndex: 2, barCategoryGap: 0, data: r.regime.map((g, i) => [i, 1, Math.max(0, kinds.indexOf(g))]) , encode: { x: 0, y: 1 } },
    ],
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1] }],
  };
}

/** Simple line over time (KST date labels). */
export function lineOption(timestamps: string[], lines: { name: string; data: (number | null)[]; color?: string; area?: boolean }[], o: { unit: string; fmt: (v: number) => string; interval?: string }) {
  const x = timestamps.map((t) => (o.interval ? kstBarLabel(t, o.interval) : kstDate(t)));
  return {
    legend: lines.length > 1 ? { top: 0, textStyle: { fontSize: 10 } } : undefined,
    tooltip: { trigger: "axis", valueFormatter: (v: any) => (v === null || v === undefined ? "—" : o.fmt(v)) },
    grid: { left: 60, right: 16, top: 24, bottom: 32 },
    xAxis: { type: "category", data: x, ...axisCommon() },
    yAxis: { type: "value", scale: true, name: o.unit, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: o.fmt }, nameTextStyle: { fontSize: 10, color: C.muted } },
    dataZoom: [{ type: "inside" }],
    series: lines.map((l, i) => ({ name: l.name, type: "line", symbol: "none", data: l.data, connectNulls: false, lineStyle: { width: 1.3, color: l.color ?? PALETTE[i] }, itemStyle: { color: l.color ?? PALETTE[i] }, areaStyle: l.area ? { opacity: 0.08 } : undefined })),
  };
}

/** Horizontal bar ranking (top/bottom), sign-coloured. */
export function barRankOption(items: { name: string; value: number | null; id?: string }[], o: { unit: string; fmt: (v: number) => string; signColors?: boolean; convention?: Convention; selected?: string }) {
  const { up, down } = upDown(o.convention);
  const rows = items.filter((i) => i.value !== null);
  return {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: any) => (v === null ? "—" : o.fmt(v)) },
    grid: { left: 96, right: 40, top: 8, bottom: 24 },
    yAxis: { type: "category", inverse: true, data: rows.map((r) => r.name), ...axisCommon(), axisLabel: { color: C.text, fontSize: 10 } },
    xAxis: { type: "value", name: o.unit, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: o.fmt }, nameTextStyle: { fontSize: 10, color: C.muted } },
    series: [
      {
        type: "bar",
        data: rows.map((r) => ({
          value: r.value,
          id: r.id,
          itemStyle: {
            color: o.signColors ? ((r.value as number) >= 0 ? up : down) : PALETTE[0],
            borderColor: r.id && r.id === o.selected ? "#111" : undefined,
            borderWidth: r.id && r.id === o.selected ? 2 : 0,
          },
        })),
        label: { show: rows.length <= 15, position: "right", fontSize: 9, formatter: (p: any) => o.fmt(p.value) },
      },
    ],
  };
}

/** Vertical categorical bars (counts / distributions). */
export function categoryBarOption(cats: string[], series: { name: string; data: (number | null)[]; color?: string; stack?: string }[], o: { unit: string; fmt?: (v: number) => string; rotate?: number }) {
  return {
    legend: series.length > 1 ? { top: 0, textStyle: { fontSize: 10 } } : undefined,
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 48, right: 12, top: series.length > 1 ? 26 : 12, bottom: o.rotate ? 56 : 28 },
    xAxis: { type: "category", data: cats, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, rotate: o.rotate ?? 0, interval: 0 } },
    yAxis: { type: "value", name: o.unit, minInterval: 1, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: o.fmt }, nameTextStyle: { fontSize: 10, color: C.muted } },
    series: series.map((s, i) => ({ name: s.name, type: "bar", stack: s.stack, data: s.data, itemStyle: { color: s.color ?? PALETTE[i % PALETTE.length] }, label: { show: cats.length <= 12 && !s.stack, position: "top", fontSize: 9 } })),
  };
}

/** Category x category heatmap with explicit value labels. */
export function gridHeatmapOption(xCats: string[], yCats: string[], cells: [number, number, number | null][], o: { min: number; max: number; colors: string[]; fmt: (v: number) => string; label?: boolean; visual?: boolean }) {
  return {
    tooltip: { formatter: (p: any) => `${yCats[p.value[1]]} · ${xCats[p.value[0]]}<br/>${p.value[2] === "-" ? "—" : o.fmt(p.value[2])}` },
    grid: { left: 70, right: o.visual === false ? 12 : 64, top: 8, bottom: 48 },
    xAxis: { type: "category", data: xCats, splitArea: { show: true }, axisLabel: { fontSize: 9, rotate: xCats.length > 12 ? 45 : 0 } },
    yAxis: { type: "category", data: yCats, splitArea: { show: true }, axisLabel: { fontSize: 10 } },
    visualMap: { show: o.visual !== false, min: o.min, max: o.max, calculable: true, orient: "vertical", right: 0, top: "middle", itemHeight: 100, inRange: { color: o.colors }, textStyle: { fontSize: 10 }, formatter: (v: number) => o.fmt(v) },
    series: [{ type: "heatmap", data: cells.map(([x, y, v]) => [x, y, v === null ? "-" : v]), label: { show: !!o.label, fontSize: 9, formatter: (p: any) => (p.value[2] === "-" ? "" : o.fmt(p.value[2])) } }],
  };
}

/** Reliability diagram from the engine's calibration_curve bins: mean
 * predicted probability vs observed frequency; empty bins are skipped. */
export function calibrationOption(curve: { bin_low: number; bin_high: number; count: number; mean_predicted: number | null; observed_frequency: number | null }[]) {
  const pts = curve.filter((b) => b.count > 0 && b.mean_predicted !== null && b.observed_frequency !== null);
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "item", formatter: (p: any) => (p.seriesName === "perfect calibration" ? "y = x" : `predicted ${pct(p.value[0], 1)}<br/>observed ${pct(p.value[1], 1)}<br/>n = ${p.value[2]}`) },
    grid: { left: 52, right: 16, top: 28, bottom: 40 },
    xAxis: { type: "value", min: 0, max: 1, name: "mean predicted", nameLocation: "middle", nameGap: 24, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => pct(v, 0) } },
    yAxis: { type: "value", min: 0, max: 1, name: "observed", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => pct(v, 0) }, nameTextStyle: { fontSize: 10, color: C.muted } },
    series: [
      { name: "perfect calibration", type: "line", symbol: "none", data: [[0, 0], [1, 1]], lineStyle: { type: "dashed", color: C.muted, width: 1 } },
      {
        name: "holdout bins",
        type: "line",
        data: pts.map((b) => [b.mean_predicted, b.observed_frequency, b.count]),
        symbolSize: (v: any) => Math.max(6, Math.min(22, 4 + Math.sqrt(v[2]) * 2)),
        lineStyle: { color: PALETTE[0] },
        itemStyle: { color: PALETTE[0] },
      },
    ],
  };
}
