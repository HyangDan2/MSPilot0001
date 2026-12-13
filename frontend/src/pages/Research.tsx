import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { fmtNum } from "../format";
import { KindBadge } from "../components/ui";
import { Diagnostics, Kpi, useConvention, useInstruments, WorkspaceBar } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { C } from "../visualization/core/theme";
import { kstDate } from "../visualization/core/time";
import { boxplotOption, correlationOption, histogramOption, lineOption, regimeTimelineOption, scatterOption } from "../visualization/statistical/stats";

const pct = (v: number | null | undefined, d = 2) => (v === null || v === undefined || !Number.isFinite(v) ? "—" : `${(v * 100).toFixed(d)}%`);

/** Research: every statistic is computed by the Statistical / Feature /
 * Regime engines on the server. The page lays them out only. */
export function Research() {
  const { sel, set, go } = useWorkspace();
  const conv = useConvention();
  const inst = useInstruments();
  const iv = sel.interval === "1w" ? "1d" : sel.interval;
  const id = sel.instrument;
  const ids = useMemo(() => (inst.data ?? []).map((i) => i.instrument_id), [inst.data]);
  const name = (x: string) => inst.data?.find((i) => i.instrument_id === x)?.name ?? x;
  const [bench, setBench] = useState("");
  const benchmark = bench && bench !== id ? bench : (ids.find((x) => x !== id) ?? "");
  const [corrIds, setCorrIds] = useState<string[]>([]);
  useEffect(() => {
    if (!corrIds.length && ids.length) setCorrIds(ids.slice(0, 10));
  }, [ids, corrIds.length]);
  const refresh = { refreshOn: ["collection.completed", "market.data.received"] };

  const returns = useQuery(`returns:${id}:${iv}`, (s) => api.researchReturns(id, iv, 500, s), refresh);
  const benchReturns = useQuery(benchmark ? `returns:${benchmark}:${iv}` : null, (s) => api.researchReturns(benchmark, iv, 500, s), refresh);
  const regime = useQuery(`regime-series:${id}:${iv}`, (s) => api.regimeSeries(id, iv, 400, s), refresh);
  const vol = useQuery(`ind-series:${id}:${iv}:vol`, (s) => api.indicatorSeries(id, iv, 400, s), refresh);
  const rr = useQuery(`risk-return:${iv}`, (s) => api.riskReturn(iv, 250, s), refresh);
  const corrKey = [...corrIds].sort().join(",");
  const corr = useQuery(corrIds.length >= 2 ? `corr:${iv}:${corrKey}` : null, (s) => api.correlation(corrIds, iv, 250, s), refresh);
  const reg = useQuery(benchmark ? `reg:${id}:${benchmark}:${iv}` : null, (s) => api.regression(id, benchmark, iv, 250, s), refresh);

  const r = returns.data;
  const s = r?.summary;
  const ci = r?.mean_ci;
  const hist = useMemo(
    () =>
      r?.histogram
        ? histogramOption(r.histogram, {
            unit: "fraction",
            name: "log return",
            convention: conv,
            markers: s
              ? [
                  { value: s.mean, label: "mean" },
                  { value: s.median, label: "median" },
                ]
              : [],
          })
        : null,
    [r, s, conv],
  );
  const box = useMemo(() => {
    const rows: any[] = [];
    if (s) rows.push({ name: id, min: s.min, q1: s.q1, median: s.median, q3: s.q3, max: s.max });
    const b = benchReturns.data?.summary;
    if (b) rows.push({ name: benchmark, min: b.min, q1: b.q1, median: b.median, q3: b.q3, max: b.max });
    return rows.length ? boxplotOption(rows, "fraction") : null;
  }, [s, benchReturns.data, id, benchmark]);

  const regimeOpt = useMemo(() => (regime.data?.timestamps?.length ? regimeTimelineOption(regime.data) : null), [regime.data]);
  const volOpt = useMemo(
    () =>
      vol.data?.timestamps?.length
        ? lineOption(vol.data.timestamps, [{ name: "volatility_20 (annualised)", data: vol.data.series.volatility_20 ?? [], color: C.warn, area: true }], { unit: "annualised stdev", fmt: (v) => pct(v, 0), interval: iv })
        : null,
    [vol.data, iv],
  );
  const corrOpt = useMemo(
    () => (corr.data?.matrix ? correlationOption(corr.data.instrument_ids, corr.data.instrument_ids.map((x: string) => `${x} ${name(x)}`.slice(0, 12)), corr.data.matrix) : null),
    [corr.data, inst.data], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const rrPoints = ((rr.data?.rows as any[]) ?? []).map((x) => ({ id: x.instrument_id, name: x.name ?? x.instrument_id, x: x.ann_volatility, y: x.ann_return, group: x.market }));
  const rrMissing = rrPoints.filter((p) => p.x === null || p.y === null).length;
  const rrOpt = useMemo(
    () => (rrPoints.length ? scatterOption(rrPoints, { xName: "annualised volatility", yName: "annualised mean log return", xFmt: (v) => pct(v, 0), yFmt: (v) => pct(v, 0), selected: id }) : null),
    [rr.data, id], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const g = reg.data;
  const regOpt = useMemo(() => {
    if (!g?.x?.length) return null;
    const pts = g.x.map((xv: number, i: number) => ({ id: String(i), name: kstDate(g.timestamps[i]), x: xv, y: g.y[i] }));
    const opt: any = scatterOption(pts, { xName: `${benchmark} log return`, yName: `${id} log return`, xFmt: (v) => pct(v, 1), yFmt: (v) => pct(v, 1), fit: { intercept: g.intercept, slope: g.slope } });
    opt.series.forEach((x: any) => x.label && (x.label.show = false));
    return opt;
  }, [g, id, benchmark]);

  const periodText = r?.period ? `${kstDate(r.period.start)} – ${kstDate(r.period.end)} KST` : "";
  const ciLevel = ci ? Math.round((1 - ci.alpha) * 100) : 95;

  return (
    <div className="page stack" data-testid="page-research">
      <div className="row">
        <strong style={{ fontSize: 15 }}>Research</strong>
        <KindBadge kind={r?.data_kind} provider={r?.provider} />
        <span className="muted">All statistics are computed on the server. Correlation and regression show association, not causation or profitability.</span>
        <span className="spacer" />
        <button onClick={() => go("market")}>Market →</button>
        <button onClick={() => go("backtest")}>Backtest →</button>
      </div>
      <WorkspaceBar intervals={["1m", "5m", "1d"]}>
        <span className="lbl">Compare with</span>
        <select data-testid="research-benchmark" value={benchmark} onChange={(e) => setBench(e.target.value)}>
          {ids
            .filter((x) => x !== id)
            .map((x) => (
              <option key={x} value={x}>
                {x} {name(x)}
              </option>
            ))}
        </select>
      </WorkspaceBar>

      <div className="kpis" data-testid="research-kpis">
        <Kpi label="Returns (n)" value={s ? s.n : "—"} sub={periodText || "log returns per bar"} />
        <Kpi label="Mean per bar" value={pct(s?.mean, 3)} sub={ci ? `${ciLevel}% CI ${pct(ci.ci_low, 3)} ~ ${pct(ci.ci_high, 3)}` : "—"} />
        <Kpi label="Stdev per bar" value={pct(s?.stdev, 3)} sub={s ? `SEM ${pct(s.sem, 3)}` : ""} />
        <Kpi label="Median" value={pct(s?.median, 3)} sub={s ? `IQR ${pct(s.q1, 2)} ~ ${pct(s.q3, 2)}` : ""} />
        <Kpi label="Skew / ex. kurtosis" value={s ? `${fmtNum(s.skewness)} / ${fmtNum(s.excess_kurtosis)}` : "—"} sub="sample moments" />
        <Kpi label={`β vs ${benchmark || "—"}`} value={g ? fmtNum(g.slope, 3) : "—"} sub={g ? `R² ${fmtNum(g.r_squared, 3)} · p(HAC) ${fmtNum(g.slope_hac_p_value, 3)}` : ""} />
      </div>

      <div className="grid c2">
        <ChartFrame
          title={`Return distribution · ${id}`}
          unit="log return per bar (fraction), count per bin"
          kind={r?.data_kind}
          source={r ? `n=${s?.n} · ${periodText} · ${r.missing_policy}` : ""}
          loading={returns.loading}
          error={returns.error}
          notes={`Bins from the server (${r?.histogram?.bins ?? "—"} equal-width). Mean CI: ${ci?.method ?? "t"} interval at ${ciLevel}%.`}
          testId="chart-research-hist"
        >
          <EChart option={hist} identity={`hist|${returns.dataKey}`} height={260} summary="histogram of log returns" testId="research-hist" />
        </ChartFrame>
        <ChartFrame
          title="Quartiles"
          unit="log return per bar (fraction)"
          source={s ? `whiskers = min / max · ${id} n=${s.n}${benchReturns.data?.summary ? ` · ${benchmark} n=${benchReturns.data.summary.n}` : ""}` : ""}
          loading={returns.loading}
          error={returns.error || benchReturns.error}
          testId="chart-research-box"
        >
          <EChart option={box} identity={`box|${returns.dataKey}|${benchReturns.dataKey}`} height={260} summary="box plot of return quartiles" testId="research-box" />
        </ChartFrame>
        <ChartFrame
          title="Correlation"
          unit={`Pearson r of aligned ${iv} log returns`}
          kind={corr.data?.data_kind}
          source={corr.data ? `${corr.data.observations} aligned observations · ${corr.data.instrument_ids.length} instruments` : ""}
          loading={corr.loading}
          error={corr.error}
          empty={corrIds.length < 2 ? "Pick at least two instruments." : null}
          actions={
            <details className="diag" style={{ margin: 0 }}>
              <summary>Instruments ({corrIds.length})</summary>
              <div style={{ maxHeight: 200, overflow: "auto" }}>
                {ids.map((x) => (
                  <label key={x} style={{ display: "block", fontSize: 12 }}>
                    <input type="checkbox" checked={corrIds.includes(x)} onChange={() => setCorrIds((l) => (l.includes(x) ? l.filter((y) => y !== x) : [...l, x]))} /> {x} {name(x)}
                  </label>
                ))}
              </div>
            </details>
          }
          notes="Correlation is not causation and not profitability."
          testId="chart-research-corr"
        >
          <EChart option={corrOpt} identity={`corr|${corr.dataKey}`} height={320} summary="correlation heatmap with coefficients" testId="research-corr" />
        </ChartFrame>
        <ChartFrame
          title="Risk / return"
          unit={`annualised, ${iv} log returns, last ≤250 bars`}
          kind={rr.data?.data_kind}
          source={rr.data ? `${rrPoints.length - rrMissing} plotted${rrMissing ? ` · ${rrMissing} with <10 returns not plotted` : ""} · periods/year ${rr.data.periods_per_year}` : ""}
          loading={rr.loading}
          error={rr.error}
          testId="chart-research-rr"
        >
          <EChart option={rrOpt} identity={`rr|${rr.dataKey}`} height={320} summary="risk return scatter" testId="research-rr" onEvents={{ click: (p: any) => p?.value?.[3] && set({ instrument: p.value[3] }) }} />
        </ChartFrame>
        <ChartFrame
          title={`Regime timeline · ${id}`}
          unit="close KRW · realised volatility (annualised)"
          kind={regime.data?.data_kind}
          source={regime.data ? `${regime.data.timestamps.length} bars · regime engine` : ""}
          loading={regime.loading}
          error={regime.error}
          notes="Bars before the engine has enough history are labelled unknown (not guessed)."
          testId="chart-research-regime"
        >
          <EChart option={regimeOpt} identity={`regime|${regime.dataKey}`} height={300} summary="regime timeline" testId="research-regime" />
        </ChartFrame>
        <ChartFrame
          title={`Rolling volatility · ${id}`}
          unit="20-bar stdev of log returns × √periods/year"
          kind={vol.data?.data_kind}
          loading={vol.loading}
          error={vol.error}
          notes={vol.data?.specs?.volatility?.definition}
          testId="chart-research-vol"
        >
          <EChart option={volOpt} identity={`vol|${vol.dataKey}`} height={300} summary="rolling volatility" testId="research-vol" />
        </ChartFrame>
      </div>

      <ChartFrame
        title={`Regression · ${id} on ${benchmark}`}
        unit="log return per bar on both axes"
        kind={g?.data_kind}
        source={g ? `OLS n=${g.n} · slope ${fmtNum(g.slope, 4)} ± ${fmtNum(g.slope_std_error, 4)} · p ${fmtNum(g.slope_p_value, 3)} (HAC ${fmtNum(g.slope_hac_p_value, 3)}) · R² ${fmtNum(g.r_squared, 3)}` : ""}
        loading={reg.loading}
        error={reg.error}
        empty={!benchmark ? "Need a second instrument." : null}
        notes={g?.note ?? "Association only; regression slope is not causation or profitability."}
        testId="chart-research-reg"
      >
        <EChart option={regOpt} identity={`reg|${reg.dataKey}`} height={300} summary="regression scatter with fitted line" testId="research-reg" />
      </ChartFrame>

      <Diagnostics title="Descriptive statistics (server)">
        <div className="table-wrap" style={{ maxHeight: 280 }}>
          <table>
            <tbody>
              {s &&
                Object.entries(s).map(([k, v]) => (
                  <tr key={k}>
                    <td>{k}</td>
                    <td className="num">{typeof v === "number" ? fmtNum(v, 6) : "—"}</td>
                  </tr>
                ))}
              {ci &&
                Object.entries(ci).map(([k, v]) => (
                  <tr key={`ci-${k}`}>
                    <td>mean_ci.{k}</td>
                    <td className="num">{typeof v === "number" ? fmtNum(v, 6) : String(v)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </Diagnostics>
    </div>
  );
}
