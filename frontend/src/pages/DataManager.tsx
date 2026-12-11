import { useEffect, useState } from "react";
import { api, waitJob } from "../api";

export function DataManager() {
  const [health, setHealth] = useState<any>(null);
  const [coverage, setCoverage] = useState<any[]>([]);
  const [datasets, setDatasets] = useState<any[]>([]);
  const [issues, setIssues] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [day, setDay] = useState("2026-09-01");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = () => {
    Promise.all([api.health(), api.coverage(), api.datasets(), api.qualityIssues(), api.jobs()])
      .then(([h, c, d, q, j]) => {
        setHealth(h); setCoverage(c); setDatasets(d); setIssues(q); setJobs(j);
      })
      .catch((e) => setErr(String(e)));
  };
  useEffect(load, []);

  const collect = async () => {
    setBusy(true);
    setErr("");
    try {
      const job = await api.collect(day);
      const done = await waitJob(job.job_id);
      if (done.state !== "done") throw new Error(done.error || done.state);
      const inserted = (done.result?.batches ?? []).reduce((a: number, b: any) => a + b.rows_inserted, 0);
      setMsg(`Collected ${day}: ${inserted.toLocaleString()} rows inserted.`);
      load();
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      {err && <p className="err">{err}</p>}
      {msg && <p>{msg}</p>}
      <div className="grid c2">
        <div className="card">
          <h3>Providers</h3>
          <table>
            <thead><tr><th>Provider</th><th>Version</th><th>Status</th></tr></thead>
            <tbody>
              {(health?.providers ?? []).map((p: any) => (
                <tr key={p.provider}>
                  <td>{p.provider}</td><td>{p.version}</td>
                  <td>{p.provider === "mock" ? "● real (B0.1)" : p.configured ? "● configured" : "○ interface only"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="row" style={{ marginTop: 10 }}>
            <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
            <button className="primary" onClick={collect} disabled={busy}>
              {busy ? "Collecting…" : "Collect Mock day"}
            </button>
            <span className="muted">KIS / Kiwoom / KRX / DART are interface + config only in B0.1.</span>
          </div>
        </div>
        <div className="card">
          <h3>Datasets</h3>
          {datasets.length === 0 ? <p className="muted">No snapshots yet.</p> : (
            <table>
              <thead><tr><th>ID</th><th>Kind</th><th className="num">Rows</th><th>SHA-256</th></tr></thead>
              <tbody>
                {datasets.map((d) => (
                  <tr key={d.dataset_id}>
                    <td>{d.dataset_id}</td><td>{d.kind}</td><td className="num">{d.row_count}</td>
                    <td>{String(d.sha256).slice(0, 12)}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <h3 style={{ marginTop: 14 }}>Quality issues</h3>
          {issues.length === 0 ? <p className="muted">None recorded.</p> : (
            <table>
              <thead><tr><th>Target</th><th>Check</th><th>Severity</th><th>Handling</th></tr></thead>
              <tbody>
                {issues.slice(0, 8).map((q) => (
                  <tr key={q.issue_id}><td>{q.target}</td><td>{q.check_code}</td><td>{q.severity}</td><td>{q.handling}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Collection coverage</h3>
        <table>
          <thead><tr><th>Instrument</th><th>Interval</th><th className="num">Bars</th><th>First bar</th><th>Last bar</th></tr></thead>
          <tbody>
            {coverage.map((c) => (
              <tr key={`${c.instrument_id}-${c.interval}`}>
                <td>{c.instrument_id}</td><td>{c.interval}</td>
                <td className="num">{c.bars.toLocaleString()}</td>
                <td>{c.first_bar.slice(0, 10)}</td><td>{c.last_bar.slice(0, 10)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card" style={{ marginTop: 10 }}>
        <h3>Jobs</h3>
        <table>
          <thead><tr><th>Type</th><th>Target</th><th>Window</th><th>State</th><th className="num">Progress</th><th></th></tr></thead>
          <tbody>
            {jobs.slice(0, 10).map((j) => (
              <tr key={j.job_id}>
                <td>{j.job_type}</td><td>{j.target}</td><td>{j.window}</td><td>{j.state}</td>
                <td className="num">{j.progress}%</td>
                <td>{(j.state === "running" || j.state === "queued") && <button onClick={() => api.cancelJob(j.job_id).then(load)}>Cancel</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
