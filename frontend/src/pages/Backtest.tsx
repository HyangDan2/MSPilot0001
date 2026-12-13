import { useEffect, useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs, shortId } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { ErrorBox, JobStatus, JsonView, KindBadge } from "../components/ui";
import { DetailDrawer, Diagnostics, Kpi, Seg, useConvention, useInstruments } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { C } from "../visualization/core/theme";
import { tradeOverlayOption } from "../visualization/financial/market";
import { equityDrawdownOption, exposureOption, holdingScatterOption, monthlyHeatmapOption, runComparisonOption } from "../visualization/performance/performance";
import { barRankOption, categoryBarOption, histogramOption } from "../visualization/statistical/stats";

const pct = (v: number) => `${(v * 100).toFixed(2)}%`;
const won = (v: number) => Math.round(v).toLocaleString("ko-KR");
const retOf = (m: any) => m?.total_return ?? m?.cumulative_return ?? null;
type CmpMetric = "return" | "max_drawdown" | "win_rate" | "trade_count" | "trading_costs";

/** Backtest: single + portfolio + compare + persisted runs. Every chart is
 * drawn from the persisted run (/backtests/{id}/analytics, /prices,
 * /benchmark); metrics are echoed from the engine, never recomputed.
 * Mock results are not real investment performance. */
export function BacktestPage() {
  const { settings } = useApp();
  const { sel, set } = useWorkspace();
  const conv = useConvention();
  const inst = useInstruments();
  const strategies = useQuery("strategies", () => api.strategies());
  const runs = useQuery("backtest-runs", () => api.backtestRuns(), { refreshOn: ["backtest.completed", "job.completed"] });
  const datasets = useQuery("datasets", () => api.datasets(), { refreshOn: ["job.completed"] });
  const runList: any[] = runs.data ?? [];
  const [runId, setRunId] = useState("");
  const [cmpIds, setCmpIds] = useState<string[]>([]);
  const [cmpMetric, setCmpMetric] = useState<CmpMetric>("return");
  const [formOpen, setFormOpen] = useState(false);
  const [overlayInst, setOverlayInst] = useState("");
  useEffect(() => {
    if (!runId && runList.length) setRunId([...runList].sort((a, b) => (a.created_at < b.created_at ? 1 : -1))[0].run_id);
  }, [runList, runId]);

  const analytics = useQuery(runId ? `bt-analytics:${runId}` : null, (s) => api.backtestAnalytics(runId, s));
  const bench = useQuery(runId ? `bt-bench:${runId}` : null, (s) => api.backtestBenchmark(runId, s));
  const a = analytics.data;
  const tradedIds: string[] = useMemo(() => [...new Set(((a?.trades as any[]) ?? []).map((t) => t.instrument_id))].sort(), [a]);
  const target = overlayInst && tradedIds.includes(overlayInst) ? overlayInst : (tradedIds[0] ?? "");
  const prices = useQuery(runId && target ? `bt-prices:${runId}:${target}` : null, (s) => api.backtestPrices(runId, target, s));

  const compareKey = [...cmpIds].sort().join(",");
  const compare = useQuery(cmpIds.length >= 2 ? `bt-compare:${compareKey}` : null, (s) => Promise.all(cmpIds.map((id) => api.backtestAnalytics(id, s))));

  // ---------- charts (all from the persisted run) ----------
  const equityOpt = useMemo(() => {
    if (!a?.equity?.timestamps?.length) return null;
    const curves: any[] = [{ name: `${a.strategy_id} equity`, timestamps: a.equity.timestamps, values: a.equity.values, color: C.text }];
    if (bench.data?.available) curves.push({ name: bench.data.label, timestamps: bench.data.timestamps, values: bench.data.values, color: C.bench, dashed: true });
    return equityDrawdownOption(curves, [{ name: "drawdown", timestamps: a.equity.timestamps, values: a.drawdown }], { convention: conv });
  }, [a, bench.data, conv]);
  const monthlyOpt = useMemo(() => (a?.monthly_returns?.length ? monthlyHeatmapOption(a.monthly_returns, conv) : null), [a, conv]);
  const tradeHistOpt = useMemo(() => (a?.trade_return_histogram?.counts?.length ? histogramOption(a.trade_return_histogram, { unit: "fraction", name: "trade return", convention: conv }) : null), [a, conv]);
  const pnlOpt = useMemo(
    () =>
      a?.pnl_by_instrument?.length
        ? barRankOption(
            a.pnl_by_instrument.map((r: any) => ({ name: `${r.instrument_id} (${r.trades})`, value: r.pnl, id: r.instrument_id })),
            { unit: "KRW", fmt: won, signColors: true, convention: conv, selected: target },
          )
        : null,
    [a, conv, target],
  );
  const exposureOpt = useMemo(() => (a?.exposure ? exposureOption(a.equity.timestamps, a.exposure) : null), [a]);
  const holdingOpt = useMemo(
    () => (a?.trades?.length && a.holding_days?.length === a.trades.length ? holdingScatterOption(a.trades, a.holding_days, conv) : null),
    [a, conv],
  );
  const costCats = a ? (["fees", "slippage", "tax"] as const).filter((k) => a.costs?.[k] !== null && a.costs?.[k] !== undefined) : [];
  const costOpt = costCats.length ? categoryBarOption([...costCats], [{ name: "KRW", data: costCats.map((k) => a.costs[k]) }], { unit: "KRW", fmt: won }) : null;
  const exitOpt = a?.exit_reasons && Object.keys(a.exit_reasons).length ? categoryBarOption(Object.keys(a.exit_reasons), [{ name: "trades", data: Object.values(a.exit_reasons) as number[] }], { unit: "trades" }) : null;
  const overlayOpt = useMemo(() => (prices.data?.available ? tradeOverlayOption(prices.data, conv) : null), [prices.data, conv]);

  const cmp: any[] = compare.data ?? [];
  const cmpConditions = cmp.length ? [...new Set(cmp.map((c) => `${c.dataset_id}|${c.equity?.timestamps?.[0]?.slice(0, 10)}|${c.equity?.timestamps?.at(-1)?.slice(0, 10)}|${c.initial_capital}`))] : [];
  const cmpEquityOpt = useMemo(
    () =>
      cmp.length
        ? equityDrawdownOption(
            cmp.map((c) => ({ name: `${c.strategy_id} · ${shortId(c.run_id, 6)}`, timestamps: c.equity.timestamps, values: c.equity.values })),
            cmp.map((c) => ({ name: `DD ${shortId(c.run_id, 6)}`, timestamps: c.equity.timestamps, values: c.drawdown })),
            { convention: conv },
          )
        : null,
    [cmp, conv],
  );
  const cmpBarOpt = useMemo(() => {
    if (!cmp.length) return null;
    const unit = cmpMetric === "trade_count" ? "count" : cmpMetric === "trading_costs" ? "won" : "fraction";
    return runComparisonOption(
      cmp.map((c) => ({ label: `${c.strategy_id}·${shortId(c.run_id, 6)}`, metrics: { return: retOf(c.metrics), max_drawdown: c.metrics?.max_drawdown ?? null, win_rate: c.metrics?.win_rate ?? null, trade_count: c.metrics?.trade_count ?? null, trading_costs: c.metrics?.trading_costs ?? null } })),
      cmpMetric,
      unit,
      conv,
    );
  }, [cmp, cmpMetric, conv]);

  const m = a?.metrics ?? {};
  const runColumns: Column<any>[] = useMemo(
    () => [
      {
        key: "cmp",
        label: "Cmp",
        sortable: false,
        value: (r) => (cmpIds.includes(r.run_id) ? 1 : 0),
        render: (r) => (
          <input
            type="checkbox"
            aria-label={`compare ${r.run_id}`}
            checked={cmpIds.includes(r.run_id)}
            onClick={(e) => e.stopPropagation()}
            onChange={() => setCmpIds((l) => (l.includes(r.run_id) ? l.filter((x) => x !== r.run_id) : l.length >= 4 ? l : [...l, r.run_id]))}
          />
        ),
      },
      { key: "run_id", label: "Run", value: (r) => r.run_id, render: (r) => shortId(r.run_id, 12), title: (r) => r.run_id },
      { key: "kind", label: "Kind", value: (r) => r.kind ?? "single" },
      { key: "strategy_id", label: "Strategy", value: (r) => r.strategy_id },
      { key: "dataset_id", label: "Dataset", value: (r) => r.dataset_id },
      { key: "data_kind", label: "Data", value: (r) => r.data_kind, render: (r) => <KindBadge kind={r.data_kind} provider={r.provider} /> },
      { key: "ret", label: "Return", num: true, value: (r) => retOf(r.metrics), render: (r) => fmtPct(retOf(r.metrics)) },
      { key: "mdd", label: "MDD", num: true, value: (r) => r.metrics?.max_drawdown, render: (r) => fmtPct(r.metrics?.max_drawdown) },
      { key: "trades", label: "Trades", num: true, value: (r) => r.metrics?.trade_count, render: (r) => fmtInt(r.metrics?.trade_count) },
      { key: "created_at", label: "Created", value: (r) => r.created_at, render: (r) => fmtTs(r.created_at) },
    ],
    [cmpIds],
  );

  const reloadAfter = (newRun?: string) => {
    runs.reload();
    if (newRun) setRunId(newRun);
  };

  return (
    <div className="page stack" data-testid="page-backtest">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Backtest</strong>
        <KindBadge kind={a?.data_kind ?? settings?.data_kind} provider={a?.provider ?? settings?.active_provider} />
        <span className="badge gray">UNVERIFIED</span>
        <span className="lbl">Run</span>
        <select data-testid="backtest-run" value={runId} onChange={(e) => setRunId(e.target.value)}>
          {!runList.length && <option value="">—</option>}
          {[...runList]
            .sort((x, y) => (x.created_at < y.created_at ? 1 : -1))
            .map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.strategy_id} · {r.kind ?? "single"} · {shortId(r.run_id, 8)} · {fmtTs(r.created_at)}
              </option>
            ))}
        </select>
        <span className="spacer" />
        <button className="primary" data-testid="backtest-new" onClick={() => setFormOpen(true)}>
          New run
        </button>
        <button onClick={() => runs.reload()}>Refresh</button>
      </div>

      <div className="kpis" data-testid="backtest-kpis">
        <Kpi label="Return" value={fmtPct(retOf(m))} tone={retOf(m) === null ? "" : retOf(m) >= 0 ? "up" : "down"} sub={m.annualized_return !== undefined ? `annualised ${fmtPct(m.annualized_return)}` : a ? `${a.kind ?? "single"} · ${a.strategy_id}` : ""} />
        <Kpi label="Max drawdown" value={fmtPct(m.max_drawdown)} sub="engine value" />
        <Kpi label="Win rate · PF" value={`${fmtPct(m.win_rate)} · ${fmtNum(m.profit_factor)}`} sub={a ? `${a.wins} wins / ${a.losses} losses` : ""} />
        <Kpi label="Trades" value={fmtInt(m.trade_count)} sub={`E[ret]/trade ${fmtPct(m.expected_return_per_trade)}`} />
        <Kpi label="Sharpe · Sortino" value={`${fmtNum(m.sharpe, 2)} · ${fmtNum(m.sortino, 2)}`} sub={m.sharpe === undefined ? "not reported for single runs" : "engine value"} />
        <Kpi label="Final equity" value={a ? won(a.final_equity) : "—"} sub={a ? `from ${won(a.initial_capital ?? 0)} KRW · costs ${won(m.trading_costs ?? 0)}` : ""} />
      </div>

      <ChartFrame
        title="Equity & drawdown"
        unit="equity KRW · drawdown fraction below running peak · KST"
        kind={a?.data_kind}
        source={a ? `run ${shortId(a.run_id, 12)} · dataset ${a.dataset_id}${bench.data?.available ? ` · benchmark: ${bench.data.label}` : bench.data ? ` · benchmark unavailable: ${bench.data.reason}` : ""}` : ""}
        loading={analytics.loading}
        error={analytics.error}
        empty={runs.data && !runList.length ? "No backtest runs persisted yet. Use New run." : a && !a.equity?.timestamps?.length ? "Run has no equity curve." : null}
        notes={a?.units?.drawdown}
        testId="chart-backtest-equity"
      >
        <EChart option={equityOpt} identity={`eq|${analytics.dataKey}|${bench.dataKey}`} height={340} summary="equity curve with benchmark and drawdown" testId="backtest-equity" group="bt" />
      </ChartFrame>

      <div className="grid c2">
        <ChartFrame
          title={`Entries / exits${target ? ` · ${target}` : ""}`}
          unit="KRW · engine fill prices"
          kind={prices.data?.data_kind}
          loading={prices.loading}
          error={prices.error}
          empty={a && !tradedIds.length ? "No trades in this run." : prices.data && !prices.data.available ? `Prices unavailable: ${prices.data.reason}` : null}
          actions={
            tradedIds.length > 1 ? (
              <select value={target} onChange={(e) => setOverlayInst(e.target.value)} aria-label="instrument for entry/exit chart">
                {tradedIds.map((x) => (
                  <option key={x} value={x}>
                    {x} {inst.data?.find((i) => i.instrument_id === x)?.name ?? ""}
                  </option>
                ))}
              </select>
            ) : undefined
          }
          testId="chart-backtest-trades"
        >
          <EChart option={overlayOpt} identity={`ov|${prices.dataKey}`} height={280} summary="price with entries and exits" testId="backtest-trades" />
        </ChartFrame>
        <ChartFrame title="Monthly returns" unit="fraction, month-end equity vs previous" source={a ? `${a.monthly_returns.length} months with stored points` : ""} loading={analytics.loading} empty={a && !a.monthly_returns?.length ? "No monthly points." : null} notes={a?.units?.monthly_returns} testId="chart-backtest-monthly">
          <EChart option={monthlyOpt} identity={`mo|${analytics.dataKey}`} height={280} summary="monthly return heatmap" testId="backtest-monthly" />
        </ChartFrame>
        <ChartFrame title="Trade return distribution" unit="return per trade (fraction), trades per bin" source={a ? `n=${a.trade_returns.length} trades` : ""} loading={analytics.loading} empty={a && !a.trade_returns?.length ? "No closed trades." : null} testId="chart-backtest-tradehist">
          <EChart option={tradeHistOpt} identity={`th|${analytics.dataKey}`} height={240} summary="trade return histogram" testId="backtest-tradehist" />
        </ChartFrame>
        <ChartFrame title="P/L by instrument" unit="KRW, realised (trades)" loading={analytics.loading} empty={a && !a.pnl_by_instrument?.length ? "No trades." : null} testId="chart-backtest-pnl">
          <EChart option={pnlOpt} identity={`pnl|${analytics.dataKey}`} height={240} summary="profit and loss by instrument" testId="backtest-pnl" onEvents={{ click: (p: any) => p?.data?.id && setOverlayInst(p.data.id) }} />
        </ChartFrame>
        <ChartFrame title="Holding period vs return" unit="calendar days · fraction" loading={analytics.loading} empty={a && !holdingOpt ? "No closed trades." : null} testId="chart-backtest-holding">
          <EChart option={holdingOpt} identity={`hold|${analytics.dataKey}`} height={240} summary="holding period versus trade return" testId="backtest-holding" />
        </ChartFrame>
        <ChartFrame
          title="Exposure"
          unit="invested / equity"
          loading={analytics.loading}
          empty={a && !a.exposure ? "This run kind does not record exposure (single-instrument runs store equity only)." : null}
          testId="chart-backtest-exposure"
        >
          <EChart option={exposureOpt} identity={`exp|${analytics.dataKey}`} height={240} summary="exposure timeline" testId="backtest-exposure" />
        </ChartFrame>
        <ChartFrame title="Costs" unit="KRW, sum over fills" source={a ? `fill rate ${fmtPct(a.fill_stats?.fill_rate)}${a.costs?.tax === null ? " · tax not itemised in this run kind" : ""}` : ""} loading={analytics.loading} empty={a && !costCats.length ? "No cost data." : null} testId="chart-backtest-costs">
          <EChart option={costOpt} identity={`cost|${analytics.dataKey}`} height={220} summary="cost breakdown" testId="backtest-costs" />
        </ChartFrame>
        <ChartFrame title="Exit reasons" unit="trades" loading={analytics.loading} empty={a && !exitOpt ? "No trades." : null} testId="chart-backtest-exits">
          <EChart option={exitOpt} identity={`exit|${analytics.dataKey}`} height={220} summary="exit reasons" testId="backtest-exits" />
        </ChartFrame>
      </div>

      <ChartFrame
        title="Compare runs"
        unit={`${cmpIds.length} selected (tick up to 4 in the table)`}
        loading={compare.loading}
        error={compare.error}
        empty={cmpIds.length < 2 ? "Tick two to four runs in the table below to compare them." : null}
        source={cmp.length ? (cmpConditions.length > 1 ? "Different dataset, window or capital: these runs are not comparable like for like." : "Same dataset, window and initial capital.") : ""}
        actions={
          <Seg
            label="compare metric"
            value={cmpMetric}
            onChange={setCmpMetric}
            options={[
              { value: "return", label: "Return" },
              { value: "max_drawdown", label: "MDD" },
              { value: "win_rate", label: "Win" },
              { value: "trade_count", label: "Trades" },
              { value: "trading_costs", label: "Costs" },
            ]}
          />
        }
        testId="chart-backtest-compare"
      >
        <div className="grid c2-1">
          <EChart option={cmpEquityOpt} identity={`cmpeq|${compare.dataKey}`} height={300} summary="equity curves of compared runs" testId="backtest-compare-equity" />
          <EChart option={cmpBarOpt} identity={`cmpbar|${compare.dataKey}|${cmpMetric}`} height={300} summary="metric comparison" testId="backtest-compare-bar" />
        </div>
      </ChartFrame>

      <ChartFrame title="Persisted runs" unit={`${runList.length} runs · click to open, tick to compare`} loading={runs.loading} error={runs.error} testId="backtest-runs">
        <DataTable
          rows={runList}
          columns={runColumns}
          rowKey={(r) => r.run_id}
          searchPlaceholder="Search run / strategy / dataset…"
          onRowClick={(r) => setRunId(r.run_id)}
          selectedKey={runId}
          initialSort={{ key: "created_at", dir: -1 }}
          maxHeight={340}
          emptyText="No runs match."
        />
      </ChartFrame>

      <Diagnostics title="Run detail (engine output)">
        {a ? (
          <>
            <p className="muted">
              {a.strategy_id} · {a.kind ?? "single"} · dataset {a.dataset_id} · {a.source}
            </p>
            <JsonView value={a.metrics} maxHeight={240} />
          </>
        ) : (
          <span className="muted">No run selected.</span>
        )}
      </Diagnostics>

      {formOpen && (
        <DetailDrawer title="New backtest" onClose={() => setFormOpen(false)}>
          <BacktestForms strategies={strategies.data ?? []} instruments={inst.data ?? []} datasets={datasets.data ?? []} defaults={{ instrument: sel.instrument, strategy: sel.strategy, dataset: sel.dataset }} onDone={reloadAfter} onPick={(p) => set(p)} />
        </DetailDrawer>
      )}
    </div>
  );
}

/** The run forms (unchanged contracts): single, portfolio, compare. */
function BacktestForms({
  strategies,
  instruments,
  datasets,
  defaults,
  onDone,
  onPick,
}: {
  strategies: any[];
  instruments: any[];
  datasets: any[];
  defaults: { instrument: string; strategy: string; dataset?: string };
  onDone: (runId?: string) => void;
  onPick: (p: { instrument?: string; strategy?: string }) => void;
}) {
  const [strategy, setStrategy] = useState(defaults.strategy);
  const [instrument, setInstrument] = useState(defaults.instrument);
  const [start, setStart] = useState("2026-09-01");
  const [end, setEnd] = useState("2026-12-04");
  // Backtests read only a fixed snapshot. Default to the workspace dataset,
  // else the newest stored snapshot, so the form works out of the box.
  const newestDs = [...datasets].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0]?.dataset_id ?? "";
  const [datasetId, setDatasetId] = useState(defaults.dataset || newestDs);
  useEffect(() => {
    if (!datasetId && newestDs) setDatasetId(newestDs);
  }, [newestDs]); // eslint-disable-line react-hooks/exhaustive-deps
  const [policy, setPolicy] = useState("swing");
  const [fee, setFee] = useState("0.015");
  const [slippage, setSlippage] = useState("5");
  const [busy, setBusy] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [pfStrategy, setPfStrategy] = useState(defaults.strategy);
  const [compareB, setCompareB] = useState("mean_reversion");
  const [pfInstruments, setPfInstruments] = useState("005930,000660,035420");
  const [maxPositions, setMaxPositions] = useState("3");

  const opts = strategies.map((s) => (
    <option key={s.strategy_id} value={s.strategy_id}>
      {s.name} ({s.strategy_id})
    </option>
  ));
  const go = async (kind: string, submit: () => Promise<Job>) => {
    setBusy(kind);
    setErr("");
    setMsg("");
    try {
      const done = await runJob(submit, setJob);
      const rid = done.result?.run_id ?? done.result?.comparison?.[0]?.run_id;
      setMsg(kind === "compare" ? `Compared ${(done.result?.comparison ?? []).length} strategies; runs persisted.` : `Run ${rid ?? ""} persisted.`);
      onDone(rid);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };
  const pfBody = () => ({
    instrument_ids: pfInstruments
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
    start,
    end,
    dataset_id: datasetId || undefined,
    policy: "swing",
    initial_capital: 10000000,
    allocation: "equal",
    max_positions: Number(maxPositions) || 3,
    max_exposure_pct: 1.0,
    max_position_pct: 0.4,
    target_pct: 0.05,
    stop_pct: 0.03,
  });

  return (
    <div className="stack">
      <div className="row">
        <label>
          From <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label>
          To <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)} aria-label="dataset" data-testid="backtest-dataset" style={{ maxWidth: 260 }}>
          <option value="">dataset derived from window</option>
          {datasets.map((d) => (
            <option key={d.dataset_id} value={d.dataset_id}>
              {d.dataset_id} ({d.row_count} rows)
            </option>
          ))}
        </select>
      </div>
      <h4>Single instrument</h4>
      <div className="row">
        <select value={strategy} onChange={(e) => setStrategy(e.target.value)} aria-label="strategy">
          {opts}
        </select>
        <select value={instrument} onChange={(e) => setInstrument(e.target.value)} aria-label="instrument">
          {instruments.map((i) => (
            <option key={i.instrument_id} value={i.instrument_id}>
              {i.instrument_id} {i.name}
            </option>
          ))}
          {!instruments.length && <option value={instrument}>{instrument}</option>}
        </select>
        <select value={policy} onChange={(e) => setPolicy(e.target.value)} aria-label="policy">
          <option value="swing">Swing (1d)</option>
          <option value="intraday">Intraday (5m)</option>
        </select>
        <label>
          Fee % <input value={fee} onChange={(e) => setFee(e.target.value)} style={{ width: 60 }} />
        </label>
        <label>
          Slippage bp <input value={slippage} onChange={(e) => setSlippage(e.target.value)} style={{ width: 60 }} />
        </label>
        <button
          className="primary"
          data-testid="backtest-run-single"
          disabled={busy !== ""}
          onClick={() => {
            onPick({ instrument, strategy });
            void go("single", () =>
              api.backtest({ strategy_id: strategy, instrument_id: instrument, start, end, fee_rate: Number(fee) / 100, slippage_bp: Number(slippage), seed: 42, dataset_id: datasetId || undefined, policy }),
            );
          }}
        >
          {busy === "single" ? "Running…" : "Run backtest"}
        </button>
      </div>
      <h4>Portfolio · strategy comparison</h4>
      <div className="row">
        <select value={pfStrategy} onChange={(e) => setPfStrategy(e.target.value)} aria-label="portfolio strategy">
          {opts}
        </select>
        <span className="muted">vs</span>
        <select value={compareB} onChange={(e) => setCompareB(e.target.value)} aria-label="comparison strategy">
          {opts}
        </select>
        <input value={pfInstruments} onChange={(e) => setPfInstruments(e.target.value)} style={{ width: 210 }} title="Comma-separated instrument ids" aria-label="portfolio instruments" />
        <label>
          Max pos <input value={maxPositions} onChange={(e) => setMaxPositions(e.target.value)} style={{ width: 45 }} />
        </label>
        <button className="primary" disabled={busy !== ""} onClick={() => void go("portfolio", () => api.portfolioBacktest({ strategy_id: pfStrategy, ...pfBody() }))}>
          {busy === "portfolio" ? "Running…" : "Run portfolio"}
        </button>
        <button disabled={busy !== "" || pfStrategy === compareB} onClick={() => void go("compare", () => api.backtestCompare({ strategy_ids: [pfStrategy, compareB], ...pfBody() }))}>
          {busy === "compare" ? "Comparing…" : "Compare strategies"}
        </button>
      </div>
      <p className="muted">
        Next-bar-open execution, fee + slippage on every fill, fixed dataset snapshot only; unknown datasets error instead of substituting other bars. Same dataset + config + seed ⇒ identical result. Portfolio: equal allocation, exposure/position caps,
        commission + sell tax + slippage, target +5% / stop −3% barriers (same bar ⇒ stop first). Mock results are not real investment performance.
      </p>
      <JobStatus job={job} />
      {msg && <div className="ok-box">{msg}</div>}
      <ErrorBox error={err} />
    </div>
  );
}
