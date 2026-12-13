import { useMemo, useState } from "react";
import { api, runJob, type Job, type StrategyInfo } from "../api";
import { useLoad } from "../hooks";
import { errText, fmtNum } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, JobStatus, Kv, Loading } from "../components/ui";

const LEGACY = ["momentum", "mean_reversion"];

export function StrategyPage() {
  const strategies = useLoad(() => api.strategies());
  const instruments = useLoad(() => api.instruments());
  const [policy, setPolicy] = useState("ALL");
  const [selectedId, setSelectedId] = useState<string>("momentum");
  const [evalStrategy, setEvalStrategy] = useState("momentum");
  const [instrument, setInstrument] = useState("005930");
  const [interval, setInterval] = useState("1d");
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState("");

  const all = strategies.data ?? [];
  const policies = useMemo(
    () => ["ALL", ...Array.from(new Set(all.map((s) => s.policy).filter(Boolean) as string[]))],
    [all],
  );
  const rows = all.filter((s) => policy === "ALL" || s.policy === policy);
  const selected = all.find((s) => s.strategy_id === selectedId) ?? null;

  const run = async () => {
    setBusy(true);
    setErr("");
    setResult(null);
    try {
      const done = await runJob(() => api.evaluate(evalStrategy, instrument, interval), setJob);
      setResult(done.result);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const columns: Column<StrategyInfo>[] = useMemo(
    () => [
      { key: "strategy_id", label: "ID", value: (s) => s.strategy_id },
      { key: "name", label: "Name", value: (s) => s.name },
      { key: "policy", label: "Policy", value: (s) => s.policy ?? (s.policies ?? []).join("/") },
      { key: "version", label: "Ver", value: (s) => s.version },
      {
        key: "caps", label: "Required capabilities",
        value: (s) => (s.required_capabilities ?? []).join(", "),
        render: (s) => (s.required_capabilities?.length ? s.required_capabilities.join(", ") : "—"),
      },
      {
        key: "features", label: "Required features",
        value: (s) => (s.required_features ?? []).join(", "),
        render: (s) => (s.required_features?.length ? s.required_features.join(", ") : "—"),
      },
      {
        key: "withheld", label: "Withheld when",
        value: (s) => s.withheld_conditions,
        render: (s) => <span className="wrap" title={s.withheld_conditions}>{s.withheld_conditions ?? "—"}</span>,
      },
      {
        key: "profit", label: "Profitability",
        value: (s) => s.profitability_status,
        render: (s) => <span className="badge gray">{s.profitability_status ?? "UNVERIFIED"}</span>,
      },
    ],
    [],
  );

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Strategy</strong>
        <span className="badge gray">{all.length} strategies · profitability UNVERIFIED</span>
        <span className="muted">
          Scores are ranking signals, never profit probabilities. Strategies
          with unavailable capabilities/data return WITHHELD with a reason.
        </span>
        <span className="spacer" />
        <button onClick={() => void strategies.reload()}>Refresh</button>
      </div>
      <ErrorBox error={strategies.error} onRetry={() => void strategies.reload()} />

      <Card title="Catalog" sub="2 legacy + 24 library (12 intraday / 12 swing) · click a row for detail">
        {strategies.loading && !strategies.data ? (
          <Loading />
        ) : all.length === 0 && !strategies.error ? (
          <Empty text="No strategies reported by the server." />
        ) : (
          <DataTable
            rows={rows}
            columns={columns}
            rowKey={(s) => s.strategy_id}
            searchPlaceholder="Search id / name / capability…"
            onRowClick={(s) => setSelectedId(s.strategy_id)}
            selectedKey={selectedId}
            maxHeight={460}
            emptyText="No strategies match."
            filters={
              <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
                {policies.map((p) => (
                  <option key={p} value={p}>{p === "ALL" ? "Policy: all" : p}</option>
                ))}
              </select>
            }
          />
        )}
      </Card>

      <div className="grid c2" style={{ marginTop: 10 }}>
        <Card title={selected ? `${selected.name} (${selected.strategy_id})` : "Strategy detail"}>
          {selected ? (
            <Kv
              items={[
                ["Policy", selected.policy ?? (selected.policies ?? []).join(" / ") ?? "—"],
                ["Version", selected.version],
                ["Params", selected.params ? JSON.stringify(selected.params) : "—"],
                ["Signal contract", selected.signal_contract ?? "—"],
                ["Entry rules", selected.entry_rules ?? "—"],
                ["Exit rules", selected.exit_rules ?? "—"],
                ["Risk conditions", selected.risk_conditions ?? "—"],
                ["Withheld conditions", selected.withheld_conditions ?? "—"],
                ["Limitations", selected.limitations ?? "—"],
                ["Profitability", selected.profitability_status ?? "UNVERIFIED"],
              ]}
            />
          ) : (
            <Empty text="Select a strategy in the catalog." />
          )}
        </Card>

        <Card title="Evaluate" sub="legacy strategies · all instruments at the latest bar">
          <div className="row">
            <select value={evalStrategy} onChange={(e) => setEvalStrategy(e.target.value)}>
              {LEGACY.map((id) => {
                const s = all.find((x) => x.strategy_id === id);
                return (
                  <option key={id} value={id}>
                    {s ? `${s.name} (${id})` : id}
                  </option>
                );
              })}
            </select>
            <select value={instrument} onChange={(e) => setInstrument(e.target.value)}>
              {(instruments.data ?? []).map((i) => (
                <option key={i.instrument_id} value={i.instrument_id}>
                  {i.instrument_id} {i.name}
                </option>
              ))}
              {!instruments.data && <option value="005930">005930</option>}
            </select>
            <select value={interval} onChange={(e) => setInterval(e.target.value)}>
              {["1m", "5m", "1d"].map((iv) => (
                <option key={iv} value={iv}>{iv}</option>
              ))}
            </select>
            <button className="primary" onClick={run} disabled={busy}>
              {busy ? "Evaluating…" : "Run evaluation"}
            </button>
          </div>
          <p className="muted">
            Reference instrument/interval set the decision time; the job scores
            the whole universe point-in-time. Library strategies are exercised
            via Backtest / Alpha until an evaluate contract covers them.
          </p>
          <JobStatus job={job} />
          <ErrorBox error={err} />
          {result && (
            <>
              <p className="muted">
                {result.strategy_id} · decision {String(result.decision_at ?? "").slice(0, 19).replace("T", " ")}
                {result.dataset_id ? ` · dataset ${result.dataset_id}` : ""}
              </p>
              {(result.results ?? []).length === 0 ? (
                <Empty text="Evaluation returned no rows." />
              ) : (
                <div className="table-wrap" style={{ maxHeight: 320 }}>
                  <table>
                    <thead>
                      <tr><th>Code</th><th>Signal</th><th className="num">Score</th><th>Rationale</th></tr>
                    </thead>
                    <tbody>
                      {result.results.map((r: any) => (
                        <tr key={r.instrument_id}>
                          <td>{r.instrument_id}</td>
                          <td>{r.signal ?? r.status ?? "—"}</td>
                          <td className="num">{fmtNum(r.score)}</td>
                          <td className="wrap">{r.rationale ?? r.withheld_reason ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </Card>
      </div>
    </div>
  );
}
