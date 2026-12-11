import { useEffect, useState } from "react";
import { api } from "../api";

export function Overview({ onNavigate }: { onNavigate: (p: string) => void }) {
  const [health, setHealth] = useState<any>(null);
  const [jobs, setJobs] = useState<any[]>([]);
  const [ranking, setRanking] = useState<any[]>([]);
  const [coverage, setCoverage] = useState<any[]>([]);
  const [err, setErr] = useState("");

  useEffect(() => {
    Promise.all([api.health(), api.jobs(), api.ranking("momentum"), api.coverage()])
      .then(([h, j, r, c]) => {
        setHealth(h);
        setJobs(j);
        setRanking(r);
        setCoverage(c);
      })
      .catch((e) => setErr(String(e)));
  }, []);

  if (err) return <div className="page err">{err}</div>;
  if (!health) return <div className="page">Loading…</div>;
  const running = jobs.filter((j) => j.state === "running" || j.state === "queued");
  const bars1m = coverage.filter((c) => c.interval === "1m").reduce((a, c) => a + c.bars, 0);
  const bars1d = coverage.filter((c) => c.interval === "1d").reduce((a, c) => a + c.bars, 0);

  return (
    <div className="page">
      <div className="grid c3">
        <div className="card">
          <h3>Server</h3>
          <dl className="kv">
            <dt>Status</dt><dd><span className="badge ok">● OK</span></dd>
            <dt>Version</dt><dd>{health.version}</dd>
            <dt>Started</dt><dd>{health.started_at.slice(0, 19).replace("T", " ")}</dd>
            <dt>DuckDB</dt><dd>{health.dependencies.duckdb ? "connected" : "DOWN"}</dd>
            <dt>SQLite</dt><dd>{health.dependencies.sqlite ? "connected (WAL)" : "DOWN"}</dd>
          </dl>
        </div>
        <div className="card">
          <h3>Collection <span className="sub">Mock provider</span></h3>
          <dl className="kv">
            <dt>1m bars</dt><dd>{bars1m.toLocaleString()}</dd>
            <dt>1d bars</dt><dd>{bars1d.toLocaleString()}</dd>
            <dt>Instruments</dt><dd>10 (KRX mock universe)</dd>
            <dt>Running jobs</dt><dd>{running.length}</dd>
          </dl>
          <div className="row" style={{ marginTop: 8 }}>
            <button onClick={() => onNavigate("data")}>Data Manager →</button>
          </div>
        </div>
        <div className="card">
          <h3>Active strategies</h3>
          <dl className="kv">
            <dt>Momentum</dt><dd>v1.0.0 — enabled</dd>
            <dt>Mean Reversion</dt><dd>v1.0.0 — enabled</dd>
          </dl>
          <div className="row" style={{ marginTop: 8 }}>
            <button onClick={() => onNavigate("strategy")}>Strategy →</button>
          </div>
        </div>
      </div>
      <div className="grid c2" style={{ marginTop: 10 }}>
        <div className="card">
          <h3>Latest ranking <span className="sub">Momentum · score is a ranking signal, not a profit probability</span></h3>
          {ranking.length === 0 ? (
            <p className="muted">No evaluation yet — run Strategy → Evaluate.</p>
          ) : (
            <table>
              <thead><tr><th>#</th><th>Code</th><th>Signal</th><th className="num">Score</th><th>Rationale</th></tr></thead>
              <tbody>
                {ranking.slice(0, 5).map((r) => (
                  <tr key={r.instrument_id}>
                    <td>{r.rank}</td><td>{r.instrument_id}</td><td>{r.signal}</td>
                    <td className="num">{r.score.toFixed(2)}</td><td>{r.rationale}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <div className="card">
          <h3>Recent jobs</h3>
          {jobs.length === 0 ? <p className="muted">No jobs yet.</p> : (
            <table>
              <thead><tr><th>Type</th><th>Target</th><th>State</th><th className="num">Progress</th></tr></thead>
              <tbody>
                {jobs.slice(0, 5).map((j) => (
                  <tr key={j.job_id}>
                    <td>{j.job_type}</td><td>{j.target}</td><td>{j.state}</td>
                    <td className="num">{j.progress}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
