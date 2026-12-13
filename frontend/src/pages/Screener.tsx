import { useMemo, useState } from "react";
import { api } from "../api";
import { useApp } from "../context";
import { useLoad } from "../hooks";
import { fmtNum, fmtTs } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, Loading } from "../components/ui";

export function Screener() {
  const { navigate } = useApp();
  const strategies = useLoad(() => api.strategies());
  const [strategy, setStrategy] = useState("momentum");
  const [signal, setSignal] = useState("ALL");
  const [minScore, setMinScore] = useState("");
  const ranking = useLoad(() => api.ranking(strategy), [strategy]);

  const rows = ranking.data ?? [];
  const signals = useMemo(
    () => ["ALL", ...Array.from(new Set(rows.map((r: any) => r.signal).filter(Boolean)))],
    [rows],
  );
  const filtered = rows.filter(
    (r: any) =>
      (signal === "ALL" || r.signal === signal) &&
      (minScore === "" || (typeof r.score === "number" && r.score >= Number(minScore))),
  );

  const columns: Column<any>[] = useMemo(
    () => [
      { key: "rank", label: "#", num: true, value: (r) => r.rank },
      { key: "instrument_id", label: "Code", value: (r) => r.instrument_id },
      { key: "signal", label: "Signal", value: (r) => r.signal },
      { key: "score", label: "Score", num: true, value: (r) => r.score, render: (r) => fmtNum(r.score) },
      { key: "rationale", label: "Rationale", value: (r) => r.rationale, render: (r) => <span className="wrap">{r.rationale ?? "—"}</span> },
      { key: "policy", label: "Policy", value: (r) => r.policy },
      { key: "dataset_id", label: "Dataset", value: (r) => r.dataset_id },
      { key: "decision_at", label: "Evaluated", value: (r) => r.decision_at, render: (r) => fmtTs(r.decision_at) },
    ],
    [],
  );

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Screener</strong>
        <select value={strategy} onChange={(e) => { setStrategy(e.target.value); setSignal("ALL"); }}>
          {(strategies.data ?? []).map((s) => (
            <option key={s.strategy_id} value={s.strategy_id}>
              {s.name} ({s.strategy_id}{s.policy ? ` · ${s.policy}` : ""})
            </option>
          ))}
          {!strategies.data && <option value="momentum">Momentum (momentum)</option>}
        </select>
        <span className="muted">
          Score is a ranking signal — never a profit probability. Calibrated
          probabilities live in Alpha.
        </span>
        <span className="spacer" />
        <button onClick={() => navigate("alpha")}>Alpha →</button>
        <button onClick={() => void ranking.reload()}>Refresh</button>
      </div>
      <ErrorBox error={strategies.error} onRetry={() => void strategies.reload()} />
      <ErrorBox error={ranking.error} onRetry={() => void ranking.reload()} />

      <Card title="Ranking" sub={strategy}>
        {ranking.loading && !ranking.data ? (
          <Loading />
        ) : rows.length === 0 && !ranking.error ? (
          <div className="row">
            <Empty text={`No ranking for ${strategy} yet — evaluate it first (legacy strategies) or run a backtest.`} />
            <button onClick={() => navigate("strategy")}>Strategy → Evaluate</button>
          </div>
        ) : (
          <DataTable
            rows={filtered}
            columns={columns}
            rowKey={(r) => `${r.instrument_id}-${r.rank}`}
            searchPlaceholder="Search code / rationale…"
            initialSort={{ key: "rank", dir: 1 }}
            maxHeight={560}
            emptyText="No rows match the signal / score filters."
            filters={
              <>
                <select value={signal} onChange={(e) => setSignal(e.target.value)}>
                  {signals.map((s) => (
                    <option key={s} value={s}>{s === "ALL" ? "Signal: all" : s}</option>
                  ))}
                </select>
                <input
                  placeholder="min score"
                  inputMode="decimal"
                  value={minScore}
                  onChange={(e) => setMinScore(e.target.value)}
                  style={{ width: 90 }}
                />
              </>
            }
          />
        )}
      </Card>
    </div>
  );
}
