import { useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { useLoad } from "../hooks";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs, shortId } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, JobStatus, JsonView, KindBadge, Kv, Loading } from "../components/ui";

/** Alpha: calibrated probability / net expected return / abstention.
 *  Score is a ranking signal; probability exists only from held-out
 *  calibration. Predictive power UNVERIFIED; Mock data labelled. */
export function AlphaPage() {
  const { settings } = useApp();
  const strategies = useLoad(() => api.strategies());
  const models = useLoad(() => api.alphaModels());
  const [interval, setInterval] = useState("1d");
  const [horizon, setHorizon] = useState("5");
  const [trainStrategy, setTrainStrategy] = useState("");
  const [rankModel, setRankModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [detailId, setDetailId] = useState<string>("");
  const detail = useLoad(
    () => (detailId ? api.alphaModel(detailId) : Promise.resolve(null)),
    [detailId],
  );
  const ranking = useLoad(
    () => api.alphaRanking(interval, rankModel || undefined),
    [interval, rankModel],
  );

  const train = async () => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const done = await runJob(
        () =>
          api.trainAlpha({
            provider: settings?.active_provider,
            interval,
            horizon: Number(horizon) || 5,
            ...(trainStrategy ? { strategy_id: trainStrategy } : {}),
          }),
        setJob,
        600000,
      );
      const n = done.result?.models?.length;
      setMsg(`Training done${n ? `: ${n} model version(s) registered` : ""}. Predictive power UNVERIFIED.`);
      await Promise.all([models.reload(), ranking.reload()]);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const modelRows = models.data ?? [];
  const modelColumns: Column<any>[] = useMemo(
    () => [
      { key: "model_id", label: "Model", value: (m) => m.model_id, render: (m) => shortId(m.model_id, 14), title: (m) => m.model_id },
      { key: "algorithm", label: "Algorithm", value: (m) => m.algorithm },
      { key: "status", label: "Status", value: (m) => m.status },
      { key: "interval", label: "Interval", value: (m) => m.interval },
      { key: "strategy_id", label: "Strategy", value: (m) => m.strategy_id },
      { key: "dataset_id", label: "Dataset", value: (m) => m.dataset_id },
      { key: "data_kind", label: "Data", value: (m) => m.data_kind, render: (m) => <KindBadge kind={m.data_kind} provider={m.provider} /> },
      { key: "brier", label: "Brier", num: true, value: (m) => m.holdout?.brier, render: (m) => fmtNum(m.holdout?.brier, 4) },
      { key: "auc", label: "AUC", num: true, value: (m) => m.holdout?.auc_score, render: (m) => fmtNum(m.holdout?.auc_score, 3) },
      { key: "ece", label: "ECE", num: true, value: (m) => m.holdout?.ece, render: (m) => fmtNum(m.holdout?.ece, 4) },
      { key: "coverage", label: "Coverage", num: true, value: (m) => m.holdout?.coverage, render: (m) => fmtPct(m.holdout?.coverage, 0) },
      { key: "abstain", label: "Abstain", num: true, value: (m) => m.holdout?.abstention_rate, render: (m) => fmtPct(m.holdout?.abstention_rate, 0) },
      { key: "created_at", label: "Created", value: (m) => m.created_at, render: (m) => fmtTs(m.created_at) },
    ],
    [],
  );

  const rank = ranking.data;
  const candidates: any[] = rank?.candidates ?? [];
  const rankColumns: Column<any>[] = useMemo(
    () => [
      { key: "rank", label: "#", num: true, value: (c) => c.rank },
      { key: "instrument_id", label: "Code", value: (c) => c.instrument_id },
      { key: "score", label: "Score", num: true, value: (c) => c.score, render: (c) => fmtNum(c.score, 3) },
      { key: "p_profit", label: "P(profit)", num: true, value: (c) => c.profit_probability, render: (c) => fmtPct(c.profit_probability, 1) },
      { key: "p_target", label: "P(target)", num: true, value: (c) => c.target_hit_probability, render: (c) => fmtPct(c.target_hit_probability, 1) },
      { key: "e_profit", label: "E[avg profit]", num: true, value: (c) => c.expected_avg_profit, render: (c) => fmtPct(c.expected_avg_profit) },
      { key: "e_loss", label: "E[avg loss]", num: true, value: (c) => c.expected_avg_loss, render: (c) => fmtPct(c.expected_avg_loss) },
      { key: "cost", label: "Cost", num: true, value: (c) => c.trading_cost, render: (c) => fmtPct(c.trading_cost) },
      { key: "net_ev", label: "Net E[return]", num: true, value: (c) => c.net_expected_return, render: (c) => fmtPct(c.net_expected_return) },
      { key: "risk", label: "Risk σ", num: true, value: (c) => c.risk_std, render: (c) => fmtPct(c.risk_std) },
      {
        key: "decision", label: "Decision", value: (c) => (c.abstain ? `ABSTAIN ${c.abstain_reason ?? ""}` : "CANDIDATE"),
        render: (c) =>
          c.abstain ? (
            <span className="badge warn">ABSTAIN{c.abstain_reason ? ` · ${c.abstain_reason}` : ""}</span>
          ) : (
            <span className="badge ok">CANDIDATE</span>
          ),
      },
    ],
    [],
  );

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Alpha</strong>
        <KindBadge kind={settings?.data_kind} provider={settings?.active_provider} />
        <span className="badge gray">predictive power UNVERIFIED</span>
        <span className="muted">
          Score ≠ probability. Probability exists only from held-out
          calibration; otherwise the model abstains.
        </span>
        <span className="spacer" />
        <button onClick={() => { void models.reload(); void ranking.reload(); }}>Refresh</button>
      </div>

      <Card title="Train alpha model" sub={`provider: ${settings?.active_provider ?? "…"}`}>
        <div className="row">
          <label>
            Interval{" "}
            <select value={interval} onChange={(e) => setInterval(e.target.value)}>
              {["1m", "5m", "1d"].map((iv) => (
                <option key={iv} value={iv}>{iv}</option>
              ))}
            </select>
          </label>
          <label>
            Horizon (bars){" "}
            <input value={horizon} onChange={(e) => setHorizon(e.target.value)} inputMode="numeric" style={{ width: 60 }} />
          </label>
          <label>
            Strategy{" "}
            <select value={trainStrategy} onChange={(e) => setTrainStrategy(e.target.value)}>
              <option value="">(server default)</option>
              {(strategies.data ?? []).map((s) => (
                <option key={s.strategy_id} value={s.strategy_id}>
                  {s.name} ({s.strategy_id})
                </option>
              ))}
            </select>
          </label>
          <button className="primary" onClick={train} disabled={busy}>
            {busy ? "Training…" : "Train"}
          </button>
          <span className="muted">
            Trains + validates baselines on collected {settings?.data_kind ?? ""} data and
            registers model versions with holdout metrics.
          </span>
        </div>
        <JobStatus job={job} />
        {msg && <div className="ok-box">{msg}</div>}
        <ErrorBox error={err} />
      </Card>

      <Card title="Models" sub="holdout metrics · click a row for provenance" style={{ marginTop: 10 }}>
        <ErrorBox error={models.error} onRetry={() => void models.reload()} />
        {models.loading && !models.data ? (
          <Loading />
        ) : modelRows.length === 0 && !models.error ? (
          <Empty text="No alpha model trained yet — collect data, then train above." />
        ) : (
          <DataTable
            rows={modelRows}
            columns={modelColumns}
            rowKey={(m) => m.model_id}
            searchPlaceholder="Search model / algorithm / dataset…"
            onRowClick={(m) => setDetailId(m.model_id)}
            selectedKey={detailId}
            maxHeight={360}
            emptyText="No models match."
          />
        )}
        {detailId && (
          <div style={{ marginTop: 8 }}>
            <ErrorBox error={detail.error} onRetry={() => void detail.reload()} />
            {detail.loading && !detail.data ? (
              <Loading text="Loading model detail…" />
            ) : detail.data ? (
              <>
                <Kv
                  items={[
                    ["Model", detail.data.model_id],
                    ["Algorithm", `${detail.data.algorithm ?? "—"} ${detail.data.model_version ?? ""}`],
                    ["Status", detail.data.status ?? "—"],
                    ["Dataset / provider", `${detail.data.dataset_id ?? "—"} · ${detail.data.provider ?? "—"} (${detail.data.data_kind ?? "—"})`],
                    ["Calibration", detail.data.artifact_summary?.calibration_method ?? "none (uncalibrated)"],
                    ["Selected features", (detail.data.selected_features ?? []).join(", ") || "—"],
                    ["Holdout n", fmtInt(detail.data.metrics?.n)],
                  ]}
                />
                <JsonView value={detail.data.metrics} maxHeight={200} />
              </>
            ) : null}
          </div>
        )}
      </Card>

      <Card
        title="Alpha ranking"
        sub={rank ? `${rank.interval ?? interval}${rank.model_id ? ` · model ${shortId(rank.model_id, 14)}` : ""}` : ""}
        right={
          <span className="row">
            {rank && <KindBadge kind={rank.data_kind} provider={rank.provider} />}
            <select value={rankModel} onChange={(e) => setRankModel(e.target.value)}>
              <option value="">Recommended model</option>
              {modelRows.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.algorithm} · {m.interval} · {shortId(m.model_id, 10)} ({m.status})
                </option>
              ))}
            </select>
          </span>
        }
        style={{ marginTop: 10 }}
      >
        <ErrorBox error={ranking.error} onRetry={() => void ranking.reload()} />
        {ranking.loading && !rank ? (
          <Loading />
        ) : candidates.length === 0 ? (
          <Empty text={rank?.note ?? "No candidates — train a model and evaluate a strategy first."} />
        ) : (
          <DataTable
            rows={candidates}
            columns={rankColumns}
            rowKey={(c) => c.instrument_id}
            searchPlaceholder="Search code / decision…"
            initialSort={{ key: "rank", dir: 1 }}
            maxHeight={480}
            emptyText="No candidates match."
          />
        )}
        <p className="muted">
          Score, calibrated P(profit)/P(target), expected profit/loss, cost,
          net expected return, risk and abstention are separate server fields.
          Mock-trained models are labelled mock end-to-end.
        </p>
      </Card>
    </div>
  );
}
