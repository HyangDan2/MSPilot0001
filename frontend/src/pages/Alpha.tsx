import { useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs, shortId } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { ErrorBox, JobStatus, JsonView, KindBadge, Kv } from "../components/ui";
import { Diagnostics, DetailDrawer, Kpi, Seg } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { binValues } from "../visualization/statistical/bins";
import { barRankOption, calibrationOption, categoryBarOption, histogramOption, scatterOption } from "../visualization/statistical/stats";
import { runComparisonOption } from "../visualization/performance/performance";

type HoldoutMetric = "auc_score" | "brier" | "ece" | "coverage" | "abstention_rate";
const HOLDOUT: { value: HoldoutMetric; label: string; unit: "fraction" | "ratio" }[] = [
  { value: "auc_score", label: "AUC", unit: "ratio" },
  { value: "brier", label: "Brier", unit: "ratio" },
  { value: "ece", label: "ECE", unit: "ratio" },
  { value: "coverage", label: "Coverage", unit: "fraction" },
  { value: "abstention_rate", label: "Abstention", unit: "fraction" },
];
const pct = (v: number) => `${(v * 100).toFixed(1)}%`;
/** NULL stays "—" — never 0%. */
const nullable = (v: unknown, fmt: (x: number) => string) => (typeof v === "number" && Number.isFinite(v) ? fmt(v) : "—");

/** Alpha: calibrated probability / net expected return / abstention, as
 * computed and stored by the Alpha engine. Score is a ranking signal;
 * probability exists only from held-out calibration. */
export function AlphaPage() {
  const { settings } = useApp();
  const { sel, set } = useWorkspace();
  const iv = sel.interval === "1w" ? "1d" : sel.interval;
  const strategies = useQuery("strategies", () => api.strategies());
  const models = useQuery("alpha-models", () => api.alphaModels(), { refreshOn: ["job.completed"] });
  const [rankModel, setRankModel] = useState("");
  const [metric, setMetric] = useState<HoldoutMetric>("auc_score");
  const [detailId, setDetailId] = useState("");
  const [diagOpen, setDiagOpen] = useState(false);
  const ranking = useQuery(`alpha-ranking:${iv}:${rankModel}`, () => api.alphaRanking(iv, rankModel || undefined), { refreshOn: ["job.completed"] });

  // Train (kept).
  const [horizon, setHorizon] = useState("5");
  const [trainStrategy, setTrainStrategy] = useState("");
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const train = async () => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const done = await runJob(
        () => api.trainAlpha({ provider: settings?.active_provider, interval: iv, horizon: Number(horizon) || 5, ...(trainStrategy ? { strategy_id: trainStrategy } : {}) }),
        setJob,
        600000,
      );
      const n = done.result?.models?.length;
      setMsg(`Training done${n ? `: ${n} model version(s) registered` : ""}. Predictive power UNVERIFIED.`);
      models.reload();
      ranking.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const modelRows: any[] = useMemo(() => (models.data ?? []).filter((m: any) => m.interval === iv), [models.data, iv]);
  const activeModelId = ranking.data?.model_id ?? rankModel ?? "";
  const focusId = detailId || activeModelId || modelRows[0]?.model_id || "";
  const detail = useQuery(focusId ? `alpha-model:${focusId}` : null, () => api.alphaModel(focusId));
  const dm = detail.data?.metrics;

  const rank = ranking.data;
  const allCands: any[] = useMemo(() => rank?.candidates ?? [], [rank]);
  // Candidates repeat per signal dataset; show one dataset at a time.
  const datasets = useMemo(() => {
    const m = new Map<string, string>();
    for (const c of allCands) if (!m.has(c.signal_dataset_id) || String(c.decision_at) > m.get(c.signal_dataset_id)!) m.set(c.signal_dataset_id, String(c.decision_at));
    return [...m.entries()].sort((a, b) => (a[1] < b[1] ? 1 : -1)).map(([d]) => d);
  }, [allCands]);
  const dataset = sel.dataset && datasets.includes(sel.dataset) ? sel.dataset : (datasets[0] ?? "");
  const cands = useMemo(() => allCands.filter((c) => c.signal_dataset_id === dataset), [allCands, dataset]);
  const withP = cands.filter((c) => typeof c.profit_probability === "number");
  const withEv = cands.filter((c) => typeof c.net_expected_return === "number");
  const abstained = cands.filter((c) => c.abstain).length;

  const cmpOpt = useMemo(() => {
    if (!modelRows.length) return null;
    const info = HOLDOUT.find((x) => x.value === metric)!;
    return runComparisonOption(
      modelRows.map((m) => ({ label: m.algorithm, metrics: { [metric]: m.holdout?.[metric] ?? null } })),
      metric,
      info.unit,
    );
  }, [modelRows, metric]);
  const nullModels = modelRows.filter((m) => typeof m.holdout?.[metric] !== "number").length;

  const curve = dm?.calibration_curve as any[] | null | undefined;
  const calOpt = useMemo(() => (curve?.length ? calibrationOption(curve) : null), [curve]);

  const evOpt = useMemo(
    () =>
      withEv.length
        ? barRankOption(
            [...withEv]
              .sort((a, b) => b.net_expected_return - a.net_expected_return)
              .slice(0, 15)
              .map((c) => ({ name: c.instrument_id, value: c.net_expected_return, id: c.instrument_id })),
            { unit: "net E[return]", fmt: pct, signColors: true, selected: sel.instrument },
          )
        : null,
    [withEv, sel.instrument],
  );
  const pBins = useMemo(() => binValues(withP.map((c) => c.profit_probability), 10), [withP]);
  const pOpt = pBins.n ? histogramOption(pBins, { unit: "fraction", name: "P(profit)" }) : null;
  const riskOpt = useMemo(() => {
    const pts = cands.map((c) => ({ id: c.instrument_id, name: c.instrument_id, x: c.risk_std, y: c.net_expected_return, group: c.abstain ? "abstain" : "candidate" }));
    return pts.some((p) => p.x !== null && p.y !== null) ? scatterOption(pts, { xName: "risk σ", yName: "net E[return]", xFmt: pct, yFmt: pct, selected: sel.instrument }) : null;
  }, [cands, sel.instrument]);
  const decisions = useMemo(() => {
    const m = new Map<string, number>();
    for (const c of cands) {
      const k = c.abstain ? `ABSTAIN · ${c.abstain_reason ?? "unspecified"}` : "CANDIDATE";
      m.set(k, (m.get(k) ?? 0) + 1);
    }
    return m;
  }, [cands]);
  const decOpt = decisions.size ? categoryBarOption([...decisions.keys()], [{ name: "instruments", data: [...decisions.values()] }], { unit: "instruments", rotate: decisions.size > 3 ? 15 : 0 }) : null;
  const fsScores = (dm?.feature_selection?.scores ?? {}) as Record<string, number | null>;
  const selectedFeatures = new Set<string>(dm?.feature_selection?.selected ?? []);
  const fsOpt = Object.keys(fsScores).length
    ? barRankOption(
        Object.entries(fsScores)
          .sort((a, b) => (b[1] ?? -1) - (a[1] ?? -1))
          .map(([k, v]) => ({ name: `${selectedFeatures.has(k) ? "● " : "○ "}${k}`, value: v })),
        { unit: "selection score", fmt: (v) => v.toFixed(3) },
      )
    : null;

  const rankColumns: Column<any>[] = useMemo(
    () => [
      { key: "rank", label: "#", num: true, value: (c) => c.rank, render: (c) => c.rank ?? "—" },
      { key: "instrument_id", label: "Code", value: (c) => c.instrument_id },
      { key: "signal", label: "Signal", value: (c) => c.strategy_signal },
      { key: "score", label: "Score", num: true, value: (c) => c.score, render: (c) => fmtNum(c.score, 3) },
      { key: "p_profit", label: "P(profit)", num: true, value: (c) => c.profit_probability, render: (c) => nullable(c.profit_probability, (v) => fmtPct(v, 1)) },
      { key: "p_target", label: "P(target)", num: true, value: (c) => c.target_hit_probability, render: (c) => nullable(c.target_hit_probability, (v) => fmtPct(v, 1)) },
      { key: "net_ev", label: "Net E[return]", num: true, value: (c) => c.net_expected_return, render: (c) => nullable(c.net_expected_return, (v) => fmtPct(v)) },
      { key: "cost", label: "Cost", num: true, value: (c) => c.trading_cost, render: (c) => nullable(c.trading_cost, (v) => fmtPct(v)) },
      { key: "risk", label: "Risk σ", num: true, value: (c) => c.risk_std, render: (c) => nullable(c.risk_std, (v) => fmtPct(v)) },
      {
        key: "decision",
        label: "Decision",
        value: (c) => (c.abstain ? `ABSTAIN ${c.abstain_reason ?? ""}` : "CANDIDATE"),
        render: (c) => (c.abstain ? <span className="badge warn">ABSTAIN{c.abstain_reason ? ` · ${c.abstain_reason}` : ""}</span> : <span className="badge ok">CANDIDATE</span>),
      },
    ],
    [],
  );

  const best = modelRows.find((m) => m.model_id === activeModelId) ?? null;
  const h = best?.holdout ?? modelRows[0]?.holdout;

  return (
    <div className="page stack" data-testid="page-alpha">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Alpha</strong>
        <KindBadge kind={rank?.data_kind ?? settings?.data_kind} provider={rank?.provider ?? settings?.active_provider} />
        <span className="badge gray">predictive power UNVERIFIED</span>
        <span className="lbl">Interval</span>
        <Seg label="interval" value={iv} onChange={(v) => set({ interval: v })} options={["1m", "5m", "1d"].map((x) => ({ value: x, label: x }))} />
        <span className="lbl">Model</span>
        <select data-testid="alpha-model" value={rankModel} onChange={(e) => setRankModel(e.target.value)}>
          <option value="">Recommended</option>
          {modelRows.map((m) => (
            <option key={m.model_id} value={m.model_id}>
              {m.algorithm} · {shortId(m.model_id, 10)} ({m.status})
            </option>
          ))}
        </select>
        <span className="lbl">Signals</span>
        <select value={dataset} onChange={(e) => set({ dataset: e.target.value })} aria-label="signal dataset">
          {datasets.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
          {!datasets.length && <option value="">—</option>}
        </select>
        <span className="spacer" />
        <button data-testid="alpha-train-open" onClick={() => setDiagOpen(true)}>
          Train / model detail
        </button>
      </div>

      <div className="kpis" data-testid="alpha-kpis">
        <Kpi label="Models" value={modelRows.length} sub={`${iv} · ${rank?.model_id ? "ranking available" : "no recommended model"}`} />
        <Kpi label="Ranking model" value={best?.algorithm ?? (rank?.model_id ? shortId(rank.model_id, 12) : "—")} sub={rank?.model_id ? shortId(rank.model_id, 22) : (rank?.note ?? "")} />
        <Kpi label="Holdout AUC" value={nullable(h?.auc_score, (v) => v.toFixed(3))} sub={`n=${h?.n ?? "—"} · base rate ${nullable(h?.base_rate, pct)}`} />
        <Kpi label="Calibrated" value={h ? (h.calibrated ? "yes" : "no") : "—"} sub={`Brier ${nullable(h?.brier, (v) => v.toFixed(4))} · ECE ${nullable(h?.ece, (v) => v.toFixed(4))}`} />
        <Kpi label="Coverage" value={nullable(h?.coverage, pct)} sub={`abstention ${nullable(h?.abstention_rate, pct)}`} />
        <Kpi label="Candidates" value={`${cands.length - abstained} / ${cands.length}`} sub={`${abstained} abstained · ${withP.length} with probability`} />
      </div>

      <div className="grid c2">
        <ChartFrame
          title="Net expected return ranking"
          unit="net E[return] after costs, fraction"
          kind={rank?.data_kind}
          source={rank ? `${withEv.length} of ${cands.length} have a net E[return]` : ""}
          loading={ranking.loading}
          error={ranking.error}
          empty={
            ranking.data && !withEv.length
              ? cands.length
                ? `All ${cands.length} candidates abstained (no calibrated probability), so there is no net expected return to rank.`
                : (rank?.note ?? "No candidates.")
              : null
          }
          testId="chart-alpha-ev"
        >
          <EChart option={evOpt} identity={`ev|${ranking.dataKey}|${dataset}`} height={260} summary="net expected return ranking" testId="alpha-ev" onEvents={{ click: (p: any) => p?.data?.id && set({ instrument: p.data.id }) }} />
        </ChartFrame>
        <ChartFrame
          title="Decisions"
          unit="instruments per decision"
          source={cands.length ? `dataset ${dataset}` : ""}
          loading={ranking.loading}
          error={ranking.error}
          empty={ranking.data && !cands.length ? (rank?.note ?? "No candidates.") : null}
          notes="Abstentions are no-trade judgments with a named reason; they are never counted as a 0% probability."
          testId="chart-alpha-decisions"
        >
          <EChart option={decOpt} identity={`dec|${ranking.dataKey}|${dataset}`} height={260} summary="recommendation and abstention counts" testId="alpha-decisions" />
        </ChartFrame>
        <ChartFrame
          title="P(profit) distribution"
          unit="calibrated probability, instruments per bin"
          source={cands.length ? `n=${pBins.n} · ${cands.length - pBins.n} without a probability excluded (not 0%)` : ""}
          loading={ranking.loading}
          empty={ranking.data && !pBins.n ? "No calibrated probabilities. The model abstains instead of reporting one." : null}
          testId="chart-alpha-prob"
        >
          <EChart option={pOpt} identity={`p|${ranking.dataKey}|${dataset}`} height={240} summary="probability histogram" testId="alpha-prob" />
        </ChartFrame>
        <ChartFrame
          title="E[return] vs risk"
          unit="net E[return] vs risk σ, fraction"
          loading={ranking.loading}
          empty={ranking.data && !riskOpt ? "No candidate has both a net E[return] and a risk estimate." : null}
          testId="chart-alpha-risk"
        >
          <EChart option={riskOpt} identity={`risk|${ranking.dataKey}|${dataset}`} height={240} summary="expected return versus risk" testId="alpha-risk" />
        </ChartFrame>
        <ChartFrame
          title="Holdout comparison"
          unit={`${iv} models · ${HOLDOUT.find((x) => x.value === metric)!.label}`}
          kind={modelRows[0]?.data_kind}
          source={nullModels ? `${nullModels} model(s) without this metric are left blank` : modelRows.length ? `holdout n=${modelRows[0]?.holdout?.n ?? "—"}` : ""}
          loading={models.loading}
          error={models.error}
          empty={models.data && !modelRows.length ? `No ${iv} model trained yet.` : null}
          actions={<Seg label="holdout metric" value={metric} onChange={setMetric} options={HOLDOUT.map(({ value, label }) => ({ value, label }))} />}
          notes="Brier and ECE exist only for calibrated models. Mock-trained metrics describe mock data, not real performance."
          testId="chart-alpha-holdout"
        >
          <EChart
            option={cmpOpt}
            identity={`hold|${models.dataKey}|${metric}|${iv}`}
            height={240}
            summary="holdout metric by model"
            testId="alpha-holdout"
            onEvents={{ click: (p: any) => modelRows[p?.dataIndex] && setDetailId(modelRows[p.dataIndex].model_id) }}
          />
        </ChartFrame>
        <ChartFrame
          title={`Calibration · ${detail.data?.algorithm ?? "—"}`}
          unit="observed frequency vs mean predicted, holdout"
          kind={detail.data?.data_kind}
          source={focusId ? shortId(focusId, 28) : ""}
          loading={detail.loading}
          error={detail.error}
          empty={detail.data && !curve?.length ? "This model is uncalibrated, so there is no calibration curve (probabilities are withheld)." : !focusId ? "No model." : null}
          testId="chart-alpha-calibration"
        >
          <EChart option={calOpt} identity={`cal|${detail.dataKey}`} height={240} summary="calibration curve" testId="alpha-calibration" />
        </ChartFrame>
      </div>

      <ChartFrame
        title={`Feature selection · ${detail.data?.algorithm ?? "—"}`}
        unit="selection score (● selected, ○ dropped)"
        source={
          dm?.provenance
            ? `samples ${fmtInt(dm.provenance.samples)} · train ${dm.split?.train ?? "—"} / calibration ${dm.split?.calibration ?? "—"} / holdout ${dm.split?.holdout ?? "—"} · embargo ${dm.split?.embargo_steps ?? "—"}`
            : ""
        }
        loading={detail.loading}
        empty={detail.data && !fsOpt ? "No feature-selection record." : null}
        testId="chart-alpha-features"
      >
        <EChart option={fsOpt} identity={`fs|${detail.dataKey}`} height={Math.max(220, Object.keys(fsScores).length * 14 + 40)} summary="feature selection scores" testId="alpha-features" />
      </ChartFrame>

      <ChartFrame title="Alpha ranking" unit={dataset} testId="alpha-table">
        <DataTable
          rows={cands}
          columns={rankColumns}
          rowKey={(c) => `${c.signal_dataset_id}-${c.instrument_id}`}
          searchPlaceholder="Search code / decision…"
          initialSort={{ key: "rank", dir: 1 }}
          onRowClick={(c) => set({ instrument: c.instrument_id })}
          maxHeight={420}
          emptyText={rank?.note ?? "No candidates."}
        />
      </ChartFrame>

      <Diagnostics title="Model registry">
        <div className="table-wrap" style={{ maxHeight: 260 }}>
          <table>
            <thead>
              <tr>
                <th>Model</th>
                <th>Status</th>
                <th>Dataset</th>
                <th className="num">AUC</th>
                <th className="num">Brier</th>
                <th className="num">ECE</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {modelRows.map((m) => (
                <tr key={m.model_id} onClick={() => setDetailId(m.model_id)} className={m.model_id === focusId ? "selected" : ""} style={{ cursor: "pointer" }}>
                  <td title={m.model_id}>{m.algorithm}</td>
                  <td>{m.status}</td>
                  <td>{m.dataset_id}</td>
                  <td className="num">{nullable(m.holdout?.auc_score, (v) => v.toFixed(3))}</td>
                  <td className="num">{nullable(m.holdout?.brier, (v) => v.toFixed(4))}</td>
                  <td className="num">{nullable(m.holdout?.ece, (v) => v.toFixed(4))}</td>
                  <td>{fmtTs(m.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Diagnostics>

      {diagOpen && (
        <DetailDrawer title="Train alpha model" onClose={() => setDiagOpen(false)}>
          <div className="row">
            <label>
              Horizon (bars) <input value={horizon} onChange={(e) => setHorizon(e.target.value)} inputMode="numeric" style={{ width: 60 }} />
            </label>
            <label>
              Strategy{" "}
              <select value={trainStrategy} onChange={(e) => setTrainStrategy(e.target.value)}>
                <option value="">(server default)</option>
                {(strategies.data ?? []).map((s) => (
                  <option key={s.strategy_id} value={s.strategy_id}>
                    {s.strategy_id}
                  </option>
                ))}
              </select>
            </label>
            <button className="primary" data-testid="alpha-train" onClick={train} disabled={busy}>
              {busy ? "Training…" : `Train ${iv}`}
            </button>
          </div>
          <p className="muted">
            Trains and validates baselines on collected {settings?.data_kind ?? ""} data from {settings?.active_provider ?? "the active provider"} and registers model versions with holdout metrics.
          </p>
          <JobStatus job={job} />
          {msg && <div className="ok-box">{msg}</div>}
          <ErrorBox error={err} />
          {detail.data && (
            <>
              <h4>Model detail</h4>
              <Kv
                items={[
                  ["Model", detail.data.model_id],
                  ["Algorithm", `${detail.data.algorithm ?? "—"} ${detail.data.model_version ?? ""}`],
                  ["Status", detail.data.status ?? "—"],
                  ["Dataset / provider", `${detail.data.dataset_id ?? "—"} · ${detail.data.provider ?? "—"} (${detail.data.data_kind ?? "—"})`],
                  ["Calibration", detail.data.artifact_summary?.calibration_method ?? "none (uncalibrated)"],
                  [
                    "Label",
                    detail.data.label_spec ? `horizon ${detail.data.label_spec.horizon} · target ${pct(detail.data.label_spec.target_pct)} · stop ${pct(detail.data.label_spec.stop_pct)}` : "—",
                  ],
                  ["Holdout n", fmtInt(dm?.n)],
                ]}
              />
              <JsonView value={dm} maxHeight={260} />
            </>
          )}
        </DetailDrawer>
      )}
    </div>
  );
}
