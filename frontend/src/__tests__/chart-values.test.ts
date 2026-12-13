// V13: plotted values == API values. Each builder is fed a payload captured
// from the Mock server and the series data is compared element by element.
import { describe, expect, it } from "vitest";
import analytics from "../__fixtures__/bt_analytics_portfolio.json";
import bench from "../__fixtures__/bt_benchmark_portfolio.json";
import returns from "../__fixtures__/research_returns_005930.json";
import ind from "../__fixtures__/indicators_005930.json";
import corr from "../__fixtures__/correlation.json";
import ranking from "../__fixtures__/alpha_ranking.json";
import { equityDrawdownOption, exposureOption, monthlyHeatmapOption } from "../visualization/performance/performance";
import { candleOption } from "../visualization/financial/market";
import { correlationOption, histogramOption, barRankOption } from "../visualization/statistical/stats";
import { binValues } from "../visualization/statistical/bins";
import { tsMs } from "../visualization/core/time";
import { fmtPct } from "../format";

const a: any = analytics;

describe("backtest equity / drawdown", () => {
  const opt: any = equityDrawdownOption(
    [
      { name: "equity", timestamps: a.equity.timestamps, values: a.equity.values },
      { name: "bench", timestamps: (bench as any).timestamps, values: (bench as any).values },
    ],
    [{ name: "drawdown", timestamps: a.equity.timestamps, values: a.drawdown }],
  );
  it("equity series equals the API equity curve point for point", () => {
    const s = opt.series[0].data;
    expect(s.length).toBe(a.equity.values.length);
    s.forEach(([x, y]: [number, number], i: number) => {
      expect(x).toBe(tsMs(a.equity.timestamps[i]));
      expect(y).toBe(a.equity.values[i]);
    });
  });
  it("benchmark is the API benchmark series (never synthesized)", () => {
    expect((bench as any).available).toBe(true);
    expect(opt.series[1].data.map((d: any) => d[1])).toEqual((bench as any).values);
  });
  it("drawdown is the API drawdown with the sign flipped for display only", () => {
    const dd = opt.series[2].data.map((d: any) => d[1]);
    dd.forEach((v: number | null, i: number) => {
      if (a.drawdown[i] === null) expect(v).toBeNull();
      else expect((v as number) + a.drawdown[i]).toBe(0);
    });
  });
  it("exposure and monthly returns are passed through unchanged", () => {
    if (a.exposure) expect((exposureOption(a.equity.timestamps, a.exposure) as any).series[0].data.map((d: any) => d[1])).toEqual(a.exposure);
    const m: any = monthlyHeatmapOption(a.monthly_returns);
    const plotted = m.series[0].data.map((d: any) => (Array.isArray(d) ? d[2] : d.value[2]));
    expect(plotted.filter((v: any) => v !== "-")).toEqual(a.monthly_returns.map((r: any) => r.return).filter((v: any) => v !== null));
  });
});

describe("trade return histogram", () => {
  it("bar heights equal the server bin counts", () => {
    const h: any = histogramOption(a.trade_return_histogram, { unit: "fraction", name: "t" });
    expect(h.series[0].data.map((d: any) => d.value)).toEqual(a.trade_return_histogram.counts);
  });
  it("P/L by instrument bars equal the API pnl", () => {
    const o: any = barRankOption(a.pnl_by_instrument.map((r: any) => ({ name: r.instrument_id, value: r.pnl })), { unit: "KRW", fmt: String });
    const vals = o.series[0].data.map((d: any) => (typeof d === "object" && d !== null ? d.value : d));
    expect([...vals].sort()).toEqual(a.pnl_by_instrument.map((r: any) => r.pnl).sort());
  });
});

describe("research", () => {
  it("return histogram equals server bins; counts sum to n", () => {
    const r: any = returns;
    const o: any = histogramOption(r.histogram, { unit: "fraction", name: "r" });
    expect(o.series[0].data.map((d: any) => d.value)).toEqual(r.histogram.counts);
    expect(r.histogram.counts.reduce((s: number, c: number) => s + c, 0)).toBe(r.returns.filter((x: any) => x !== null).length);
  });
  it("correlation cells carry the exact coefficients", () => {
    const c: any = corr;
    const o: any = correlationOption(c.instrument_ids, c.instrument_ids, c.matrix);
    for (const [j, i, v] of o.series[0].data) expect(v).toBe(c.matrix[i][j] === null ? "-" : c.matrix[i][j]);
  });
});

describe("market candles", () => {
  it("OHLC maps to ECharts [open, close, low, high] without change", () => {
    const d: any = ind;
    const o: any = candleOption({ data: d, overlays: [], panels: [] });
    o.series[0].data.forEach((c: any, i: number) => {
      const row = [d.ohlcv.open[i], d.ohlcv.close[i], d.ohlcv.low[i], d.ohlcv.high[i]];
      if (row.some((v) => v === null)) expect(c).toBe("-");
      else expect(c).toEqual(row);
    });
  });
});

describe("NULL is never 0", () => {
  it("abstained alpha candidates have null probability and are excluded, not binned at 0", () => {
    const cands: any[] = (ranking as any).candidates;
    const b = binValues(cands.map((c) => c.profit_probability), 10);
    const nulls = cands.filter((c) => c.profit_probability === null).length;
    expect(b.missing).toBe(nulls);
    expect(b.n).toBe(cands.length - nulls);
    expect(b.counts.reduce((s, c) => s + c, 0)).toBe(b.n);
  });
  it("formatting a null probability gives a dash, never 0%", () => {
    expect(fmtPct(null)).toBe("—");
    expect(fmtPct(undefined)).toBe("—");
    expect(fmtPct(0)).toBe("0.00%");
  });
  it("binning counts values only", () => {
    const b = binValues([0.1, null, 0.2, undefined, 0.3, NaN], 3);
    expect(b.n).toBe(3);
    expect(b.missing).toBe(3);
    expect(b.counts).toEqual([1, 1, 1]);
  });
});
