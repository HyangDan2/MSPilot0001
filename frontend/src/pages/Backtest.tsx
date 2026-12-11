import { useState } from "react";
import { api, waitJob } from "../api";

function fmtPct(x: number) {
  return `${(x * 100).toFixed(2)}%`;
}

export function BacktestPage() {
  const [strategy, setStrategy] = useState("momentum");
  const [instrument, setInstrument] = useState("005930");
  const [start, setStart] = useState("2026-09-01");
  const [end, setEnd] = useState("2026-12-04");
  const [fee, setFee] = useState("0.015");
  const [slippage, setSlippage] = useState("5");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState("");

  const run = async () => {
    setBusy(true);
    setErr("");
    setResult(null);
    try {
      const job = await api.backtest({
        strategy_id: strategy,
        instrument_id: instrument,
        start,
        end,
        fee_rate: Number(fee) / 100,
        slippage_bp: Number(slippage),
        seed: 42,
      });
      const done = await waitJob(job.job_id);
      if (done.state !== "done") throw new Error(done.error || done.state);
      setResult(done.result);
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <div className="card">
        <div className="row">
          <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
            <option value="momentum">Momentum v1</option>
            <option value="mean_reversion">Mean Reversion v1</option>
          </select>
          <input value={instrument} onChange={(e) => setInstrument(e.target.value)} style={{ width: 90 }} />
          <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          <span>→</span>
          <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          <label>Fee % <input value={fee} onChange={(e) => setFee(e.target.value)} style={{ width: 60 }} /></label>
          <label>Slippage bp <input value={slippage} onChange={(e) => setSlippage(e.target.value)} style={{ width: 60 }} /></label>
          <button className="primary" onClick={run} disabled={busy}>{busy ? "Running…" : "Run backtest"}</button>
          <span className="badge mock">Mock data</span>
        </div>
        {err && <p className="err">{err}</p>}
        <p className="muted">
          Execution at the next bar's open (never on the signal bar). Fee + slippage on every fill.
          Same dataset + config + seed ⇒ identical result. Mock results are not real investment performance.
        </p>
      </div>
      {result && (
        <>
          <div className="grid c3" style={{ marginTop: 10 }}>
            <div className="card"><h3>Cumulative return</h3><div style={{ fontSize: 22 }}>{fmtPct(result.cumulative_return)}</div></div>
            <div className="card"><h3>Win rate · Profit factor</h3><div style={{ fontSize: 22 }}>{fmtPct(result.win_rate)} · {result.profit_factor === null ? "—" : Number(result.profit_factor).toFixed(2)}</div></div>
            <div className="card"><h3>Max drawdown · Trades</h3><div style={{ fontSize: 22 }}>{fmtPct(result.max_drawdown)} · {result.trade_count}</div></div>
          </div>
          <div className="grid c2" style={{ marginTop: 10 }}>
            <div className="card">
              <h3>Equity curve <span className="sub">run {result.run_id} · seed {result.seed}</span></h3>
              <svg width="100%" height="180" viewBox="0 0 600 180" preserveAspectRatio="none">
                {(() => {
                  const eq = result.equity_curve;
                  if (eq.length < 2) return null;
                  const vals = eq.map((p: any) => p.equity);
                  const lo = Math.min(...vals), hi = Math.max(...vals);
                  const pts = eq.map((p: any, i: number) =>
                    `${(i / (eq.length - 1)) * 590 + 5},${170 - ((p.equity - lo) / (hi - lo || 1)) * 160}`,
                  ).join(" ");
                  return <polyline points={pts} fill="none" stroke="#0b5fff" strokeWidth="1.5" />;
                })()}
              </svg>
              <p className="muted">Final equity {Number(result.final_equity).toLocaleString()} KRW · costs {Number(result.trading_costs).toLocaleString()} KRW</p>
            </div>
            <div className="card">
              <h3>Trades</h3>
              {result.trades.length === 0 ? <p className="muted">No trades in this window.</p> : (
                <table>
                  <thead><tr><th>Entry</th><th className="num">Price</th><th>Exit</th><th className="num">Price</th><th className="num">PnL</th><th className="num">Return</th></tr></thead>
                  <tbody>
                    {result.trades.slice(0, 12).map((t: any, i: number) => (
                      <tr key={i}>
                        <td>{t.entry_ts.slice(0, 10)}</td><td className="num">{t.entry_price.toLocaleString()}</td>
                        <td>{t.exit_ts.slice(0, 10)}</td><td className="num">{t.exit_price.toLocaleString()}</td>
                        <td className="num">{t.pnl.toLocaleString()}</td><td className="num">{fmtPct(t.return_pct)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
