import { useEffect, useState } from "react";
import { api, waitJob } from "../api";

export function StrategyPage() {
  const [strategies, setStrategies] = useState<any[]>([]);
  const [strategy, setStrategy] = useState("momentum");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.strategies().then(setStrategies).catch((e) => setErr(String(e)));
  }, []);

  const run = async () => {
    setBusy(true);
    setErr("");
    setResult(null);
    try {
      const job = await api.evaluate(strategy);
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
      <div className="grid c2">
        <div className="card">
          <h3>Strategies</h3>
          {strategies.map((s) => (
            <div key={s.strategy_id} className="row" style={{ marginBottom: 8 }}>
              <input
                type="radio"
                checked={strategy === s.strategy_id}
                onChange={() => setStrategy(s.strategy_id)}
              />
              <strong>{s.name}</strong>
              <span className="muted">v{s.version} · ● on</span>
              <span className="muted">{JSON.stringify(s.params)}</span>
            </div>
          ))}
          <div className="row" style={{ marginTop: 12 }}>
            <button className="primary" onClick={run} disabled={busy}>
              {busy ? "Evaluating…" : "Run evaluation"}
            </button>
            <span className="muted">Evaluates all 10 mock instruments on daily bars as of the latest available bar.</span>
          </div>
          {err && <p className="err">{err}</p>}
        </div>
        <div className="card">
          <h3>About the strategies</h3>
          <dl className="kv">
            <dt>Momentum v1</dt><dd>MA20 vs MA60 trend, 20-bar relative return, volume change.</dd>
            <dt>Mean Reversion v1</dt><dd>60-bar MA deviation, stddev, Z-score; buy ≤ −2, sell ≥ +2.</dd>
          </dl>
          <p className="muted">
            Scores are ranking signals in [−100, 100]. They are never profit probabilities.
            When data is insufficient the engine withholds the recommendation and records why.
          </p>
        </div>
      </div>
      {result && (
        <div className="card" style={{ marginTop: 10 }}>
          <h3>Evaluation result <span className="sub">{result.strategy_id} · {result.decision_at}</span></h3>
          <table>
            <thead><tr><th>Code</th><th>Signal</th><th className="num">Score</th><th>Rationale</th></tr></thead>
            <tbody>
              {result.results.map((r: any) => (
                <tr key={r.instrument_id}>
                  <td>{r.instrument_id}</td><td>{r.signal}</td>
                  <td className="num">{r.score.toFixed(2)}</td><td>{r.rationale}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
