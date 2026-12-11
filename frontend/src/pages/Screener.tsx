import { useEffect, useState } from "react";
import { api } from "../api";

export function Screener() {
  const [strategy, setStrategy] = useState("momentum");
  const [signal, setSignal] = useState("ALL");
  const [minScore, setMinScore] = useState("");
  const [rows, setRows] = useState<any[]>([]);
  const [err, setErr] = useState("");

  const load = () => {
    api.ranking(strategy)
      .then(setRows)
      .catch((e) => setErr(String(e)));
  };
  useEffect(load, [strategy]);

  const filtered = rows.filter(
    (r) => (signal === "ALL" || r.signal === signal) && (minScore === "" || r.score >= Number(minScore)),
  );

  return (
    <div className="page">
      <div className="row">
        <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
          <option value="momentum">Momentum v1</option>
          <option value="mean_reversion">Mean Reversion v1</option>
        </select>
        <select value={signal} onChange={(e) => setSignal(e.target.value)}>
          <option value="ALL">Signal: all</option>
          <option value="BUY">BUY</option>
          <option value="SELL">SELL</option>
          <option value="HOLD">HOLD</option>
        </select>
        <input placeholder="min score" value={minScore} onChange={(e) => setMinScore(e.target.value)} style={{ width: 90 }} />
        <button onClick={load}>Run</button>
        <span className="muted">Scores are ranking signals, never profit probabilities.</span>
      </div>
      {err && <p className="err">{err}</p>}
      <div className="card" style={{ marginTop: 10 }}>
        {filtered.length === 0 ? (
          <p className="muted">No results — run Strategy → Evaluate first.</p>
        ) : (
          <table>
            <thead><tr><th>#</th><th>Code</th><th>Signal</th><th className="num">Score</th><th>Rationale</th><th>Evaluated</th></tr></thead>
            <tbody>
              {filtered.map((r) => (
                <tr key={r.instrument_id}>
                  <td>{r.rank}</td><td>{r.instrument_id}</td><td>{r.signal}</td>
                  <td className="num">{r.score.toFixed(2)}</td><td>{r.rationale}</td>
                  <td>{String(r.decision_at ?? r.evaluated_at ?? "").slice(0, 19).replace("T", " ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
