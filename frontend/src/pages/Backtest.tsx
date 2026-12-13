import { useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { useLoad } from "../hooks";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs, shortId } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, JobStatus, JsonView, KindBadge, Kv, Loading } from "../components/ui";

/** Backtest: single + portfolio + compare + persisted runs.
 *  Undefined metrics render as — (never invented). Mock results are
 *  not real investment performance. */
export function BacktestPage() {
  const { settings } = useApp();
  const strategies = useLoad(() => api.strategies());
  const instruments = useLoad(() => api.instruments());
  const runs = useLoad(() => api.backtestRuns());

  const [strategy, setStrategy] = useState("momentum");
  const [instrument, setInstrument] = useState("005930");
  const [start, setStart] = useState("2026-09-01");
  const [end, setEnd] = useState("2026-12-04");
  const [datasetId, setDatasetId] = useState("");
  const [policy, setPolicy] = useState("swing");
  const [fee, setFee] = useState("0.015");
  const [slippage, setSlippage] = useState("5");
  const [busy, setBusy] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState("");

  // Portfolio / compare
  const [pfStrategy, setPfStrategy] = useState("momentum");
  const [compareB, setCompareB] = useState("mean_reversion");
  const [pfInstruments, setPfInstruments] = useState("005930,000660,035420");
  const [maxPositions, setMaxPositions] = useState("3");
  const [pfResult, setPfResult] = useState<any>(null);
  const [compare, setCompare] = useState<any>(null);

  const [runId, setRunId] = useState("");
  const runDetail = useLoad(
    () => (runId ? api.backtestRun(runId) : Promise.resolve(null)),
    [runId],
  );

  const strategyOptions = (strategies.data ?? []).map((s) => (
    <option key={s.strategy_id} value={s.strategy_id}>
      {s.name} ({s.strategy_id})
    </option>
  ));

  const runSingle = async () => {
    setBusy("single");
    setErr("");
    setResult(null);
    try {
      const done = await runJob(
        () =>
          api.backtest({
            strategy_id: strategy,
            instrument_id: instrument,
            start,
            end,
            fee_rate: Number(fee) / 100,
            slippage_bp: Number(slippage),
            seed: 42,
            dataset_id: datasetId || undefined,
            policy,
          }),
        setJob,
      );
      setResult(done.result);
      await runs.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  const pfBody = () => ({
    instrument_ids: pfInstruments.split(",").map((s) => s.trim()).filter(Boolean),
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

  const runPortfolio = async () => {
    setBusy("portfolio");
    setErr("");
    setPfResult(null);
    try {
      const done = await runJob(
        () => api.portfolioBacktest({ strategy_id: pfStrategy, ...pfBody() }),
        setJob,
      );
      setPfResult(done.result);
      await runs.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  const runCompare = async () => {
    setBusy("compare");
    setErr("");
    setCompare(null);
    try {
      const done = await runJob(
        () => api.backtestCompare({ strategy_ids: [pfStrategy, compareB], ...pfBody() }),
        setJob,
      );
      setCompare(done.result);
      await runs.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  const runColumns: Column<any>[] = useMemo(
    () => [
      { key: "run_id", label: "Run", value: (r) => r.run_id, render: (r) => shortId(r.run_id, 12), title: (r) => r.run_id },
      { key: "kind", label: "Kind", value: (r) => r.kind },
      { key: "strategy_id", label: "Strategy", value: (r) => r.strategy_id },
      { key: "policy", label: "Policy", value: (r) => r.policy },
      { key: "dataset_id", label: "Dataset", value: (r) => r.dataset_id },
      { key: "data_kind", label: "Data", value: (r) => r.data_kind, render: (r) => <KindBadge kind={r.data_kind} provider={r.provider} /> },
      { key: "final_equity", label: "Final equity", num: true, value: (r) => r.final_equity, render: (r) => fmtInt(r.final_equity) },
      {
        key: "ret", label: "Return", num: true,
        value: (r) => r.metrics?.total_return ?? r.metrics?.cumulative_return,
        render: (r) => fmtPct(r.metrics?.total_return ?? r.metrics?.cumulative_return),
      },
      { key: "mdd", label: "MDD", num: true, value: (r) => r.metrics?.max_drawdown, render: (r) => fmtPct(r.metrics?.max_drawdown) },
      { key: "sharpe", label: "Sharpe", num: true, value: (r) => r.metrics?.sharpe, render: (r) => fmtNum(r.metrics?.sharpe, 3) },
      { key: "trades", label: "Trades", num: true, value: (r) => r.metrics?.trade_count, render: (r) => fmtInt(r.metrics?.trade_count) },
      { key: "created_at", label: "Created", value: (r) => r.created_at, render: (r) => fmtTs(r.created_at) },
    ],
    [],
  );

  const m = pfResult?.metrics;
  const equity: any[] = result?.equity_curve ?? [];

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Backtest</strong>
        <KindBadge kind={settings?.data_kind} provider={settings?.active_provider} />
        <span className="badge gray">UNVERIFIED</span>
        <span className="muted">
          Next-bar-open execution, fee + slippage on every fill, fixed dataset
          snapshot only. Undefined metrics show —.
        </span>
      </div>
      <ErrorBox error={strategies.error} onRetry={() => void strategies.reload()} />

      <Card title="Single-instrument backtest">
        <div className="row">
          <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
            {strategyOptions}
            {!strategies.data && <option value="momentum">Momentum (momentum)</option>}
          </select>
          <select value={instrument} onChange={(e) => setInstrument(e.target.value)}>
            {(instruments.data ?? []).map((i) => (
              <option key={i.instrument_id} value={i.instrument_id}>
                {i.instrument_id} {i.name}
              </option>
            ))}
            {!instruments.data && <option value="005930">005930</option>}
          </select>
          <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          <span>→</span>
          <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
            <option value="swing">Swing (1d)</option>
            <option value="intraday">Intraday (5m)</option>
          </select>
          <input
            placeholder="fixed dataset_id (snapshot)"
            value={datasetId}
            onChange={(e) => setDatasetId(e.target.value)}
            style={{ width: 190 }}
          />
          <label>Fee % <input value={fee} onChange={(e) => setFee(e.target.value)} style={{ width: 60 }} /></label>
          <label>Slippage bp <input value={slippage} onChange={(e) => setSlippage(e.target.value)} style={{ width: 60 }} /></label>
          <button className="primary" onClick={runSingle} disabled={busy !== ""}>
            {busy === "single" ? "Running…" : "Run backtest"}
          </button>
        </div>
        <p className="muted">
          Unknown datasets error instead of substituting other bars. Same
          dataset + config + seed ⇒ identical result. Mock results are not
          real investment performance.
        </p>
        <JobStatus job={job} />
        <ErrorBox error={err} />
        {result && (
          <>
            <div className="grid c4" style={{ marginTop: 6 }}>
              <div><div className="muted">Cumulative return</div><div className="big">{fmtPct(result.cumulative_return)}</div></div>
              <div><div className="muted">Win rate · Profit factor</div><div className="big">{fmtPct(result.win_rate)} · {fmtNum(result.profit_factor)}</div></div>
              <div><div className="muted">Max drawdown · Trades</div><div className="big">{fmtPct(result.max_drawdown)} · {fmtInt(result.trade_count)}</div></div>
              <div><div className="muted">Final equity · Costs</div><div className="big">{fmtInt(result.final_equity)}</div><div className="muted">costs {fmtInt(result.trading_costs)} KRW</div></div>
            </div>
            <div className="grid c2" style={{ marginTop: 10 }}>
              <div>
                <h3>Equity curve <span className="sub">run {shortId(result.run_id, 12)} · seed {result.seed ?? "—"}</span></h3>
                {equity.length < 2 ? (
                  <Empty text="No equity curve points." />
                ) : (
                  <svg width="100%" height="160" viewBox="0 0 600 160" preserveAspectRatio="none">
                    {(() => {
                      const vals = equity.map((p: any) => p.equity);
                      const lo = Math.min(...vals);
                      const hi = Math.max(...vals);
                      const pts = equity
                        .map((p: any, i: number) =>
                          `${(i / (equity.length - 1)) * 590 + 5},${150 - ((p.equity - lo) / (hi - lo || 1)) * 140}`)
                        .join(" ");
                      return <polyline points={pts} fill="none" stroke="#0b5fff" strokeWidth="1.5" />;
                    })()}
                  </svg>
                )}
              </div>
              <div>
                <h3>Trades</h3>
                {(result.trades ?? []).length === 0 ? (
                  <Empty text="No trades in this window." />
                ) : (
                  <div className="table-wrap" style={{ maxHeight: 220 }}>
                    <table>
                      <thead>
                        <tr><th>Entry</th><th className="num">Price</th><th>Exit</th><th className="num">Price</th><th className="num">PnL</th><th className="num">Return</th></tr>
                      </thead>
                      <tbody>
                        {result.trades.slice(0, 30).map((t: any, i: number) => (
                          <tr key={i}>
                            <td>{String(t.entry_ts).slice(0, 10)}</td>
                            <td className="num">{fmtInt(t.entry_price)}</td>
                            <td>{String(t.exit_ts).slice(0, 10)}</td>
                            <td className="num">{fmtInt(t.exit_price)}</td>
                            <td className="num">{fmtInt(t.pnl)}</td>
                            <td className="num">{fmtPct(t.return_pct)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </Card>

      <Card title="Portfolio backtest · strategy comparison" style={{ marginTop: 10 }}>
        <div className="row">
          <select value={pfStrategy} onChange={(e) => setPfStrategy(e.target.value)}>
            {strategyOptions}
            {!strategies.data && <option value="momentum">Momentum (momentum)</option>}
          </select>
          <span className="muted">vs</span>
          <select value={compareB} onChange={(e) => setCompareB(e.target.value)}>
            {strategyOptions}
            {!strategies.data && <option value="mean_reversion">Mean Reversion</option>}
          </select>
          <input value={pfInstruments} onChange={(e) => setPfInstruments(e.target.value)} style={{ width: 210 }} title="Comma-separated instrument ids" />
          <label>Max pos <input value={maxPositions} onChange={(e) => setMaxPositions(e.target.value)} style={{ width: 45 }} /></label>
          <span className="muted">{start} → {end}{datasetId ? ` · ${datasetId}` : ""}</span>
          <button className="primary" onClick={runPortfolio} disabled={busy !== ""}>
            {busy === "portfolio" ? "Running…" : "Run portfolio"}
          </button>
          <button onClick={runCompare} disabled={busy !== "" || pfStrategy === compareB}>
            {busy === "compare" ? "Comparing…" : "Compare strategies"}
          </button>
        </div>
        <p className="muted">
          Equal allocation, exposure/position caps, commission + sell tax +
          slippage, partial fills, target +5% / stop −3% barriers (same-bar =
          conservative stop-first; optimistic shown as sensitivity).
        </p>
        {m && (
          <table>
            <tbody>
              <tr>
                <td>Final equity</td><td className="num">{fmtInt(pfResult.final_equity)} KRW</td>
                <td>Total / annualised</td><td className="num">{fmtPct(m.total_return)} / {fmtPct(m.annualized_return)}</td>
              </tr>
              <tr>
                <td>Win rate · PF · expectancy</td>
                <td className="num">{fmtPct(m.win_rate)} · {fmtNum(m.profit_factor, 3)} · {fmtNum(m.expectancy, 3)}</td>
                <td>MDD · Sharpe · Sortino · Calmar</td>
                <td className="num">{fmtPct(m.max_drawdown)} · {fmtNum(m.sharpe, 3)} · {fmtNum(m.sortino, 3)} · {fmtNum(m.calmar, 3)}</td>
              </tr>
              <tr>
                <td>Trades · fill rate · turnover</td>
                <td className="num">{fmtInt(m.trade_count)} · {fmtPct(m.fill_rate)} · {fmtNum(m.turnover, 3)}</td>
                <td>Costs · avg exposure</td>
                <td className="num">{fmtInt(m.trading_costs)} KRW · {fmtPct(m.avg_exposure)}</td>
              </tr>
              {pfResult.sensitivity?.optimistic_target_first && (
                <tr>
                  <td>Sensitivity (optimistic barrier)</td>
                  <td className="num" colSpan={3}>
                    final equity {fmtInt(pfResult.sensitivity.optimistic_target_first.final_equity)} KRW
                    (Δ {fmtInt(pfResult.sensitivity.optimistic_target_first.final_equity_delta_vs_conservative)})
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}
        {compare && (
          <table style={{ marginTop: 8 }}>
            <thead>
              <tr><th>Strategy</th><th className="num">Final equity</th><th className="num">Return</th><th className="num">MDD</th><th className="num">Sharpe</th><th className="num">Trades</th></tr>
            </thead>
            <tbody>
              {(compare.comparison ?? []).map((c: any) => (
                <tr key={c.strategy_id}>
                  <td>{c.strategy_id}</td>
                  <td className="num">{fmtInt(c.final_equity)}</td>
                  <td className="num">{fmtPct(c.metrics?.total_return)}</td>
                  <td className="num">{fmtPct(c.metrics?.max_drawdown)}</td>
                  <td className="num">{fmtNum(c.metrics?.sharpe, 3)}</td>
                  <td className="num">{fmtInt(c.metrics?.trade_count)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card
        title="Persisted runs"
        sub="click a row for detail"
        right={<button onClick={() => void runs.reload()}>Refresh</button>}
        style={{ marginTop: 10 }}
      >
        <ErrorBox error={runs.error} onRetry={() => void runs.reload()} />
        {runs.loading && !runs.data ? (
          <Loading />
        ) : (runs.data ?? []).length === 0 && !runs.error ? (
          <Empty text="No backtest runs persisted yet." />
        ) : (
          <DataTable
            rows={runs.data ?? []}
            columns={runColumns}
            rowKey={(r) => r.run_id}
            searchPlaceholder="Search run / strategy / dataset…"
            onRowClick={(r) => setRunId(r.run_id)}
            selectedKey={runId}
            maxHeight={380}
            emptyText="No runs match."
          />
        )}
        {runId && (
          <div style={{ marginTop: 8 }}>
            <ErrorBox error={runDetail.error} onRetry={() => void runDetail.reload()} />
            {runDetail.loading && !runDetail.data ? (
              <Loading text="Loading run detail…" />
            ) : runDetail.data ? (
              <>
                <Kv
                  items={[
                    ["Run", runDetail.data.run_id],
                    ["Strategy", `${runDetail.data.strategy_id ?? "—"} ${runDetail.data.strategy_version ?? ""}`],
                    ["Dataset / seed", `${runDetail.data.dataset_id ?? "—"} · seed ${runDetail.data.seed ?? "—"}`],
                    ["Trades / equity points", `${fmtInt(runDetail.data.trades?.length)} / ${fmtInt(runDetail.data.equity?.length)}`],
                  ]}
                />
                <JsonView value={runDetail.data.result?.metrics ?? runDetail.data.result} maxHeight={220} />
              </>
            ) : null}
          </div>
        )}
      </Card>
    </div>
  );
}
