import { useMemo, useState } from "react";
import { api, runJob, type Job, type StrategyInfo } from "../api";
import { useApp } from "../context";
import { errText, fmtNum, fmtTs } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Empty, ErrorBox, JobStatus, Kv } from "../components/ui";
import { DetailDrawer, Kpi, Seg, useConvention, useInstruments } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { C } from "../visualization/core/theme";
import { tradeOverlayOption } from "../visualization/financial/market";
import { runComparisonOption } from "../visualization/performance/performance";
import { categoryBarOption, gridHeatmapOption } from "../visualization/statistical/stats";

const LEGACY = ["momentum", "mean_reversion"];
type PolicyFilter = "all" | "intraday" | "swing" | "both";
type Metric = "cumulative_return" | "win_rate" | "max_drawdown" | "trade_count";
const METRICS: { value: Metric; label: string; unit: "fraction" | "count" }[] = [
  { value: "cumulative_return", label: "Return", unit: "fraction" },
  { value: "win_rate", label: "Win rate", unit: "fraction" },
  { value: "max_drawdown", label: "Max DD", unit: "fraction" },
  { value: "trade_count", label: "Trades", unit: "count" },
];

const policyOf = (s: StrategyInfo) => s.policy ?? (s.policies ?? []).join("/");

export function StrategyPage() {
  const { settings } = useApp();
  const { sel, set, go } = useWorkspace();
  const conv = useConvention();
  const inst = useInstruments();
  const strategies = useQuery("strategies", () => api.strategies());
  const runs = useQuery("backtest-runs", () => api.backtestRuns(), { refreshOn: ["backtest.completed", "job.completed"] });
  const [policy, setPolicy] = useState<PolicyFilter>("all");
  const [metric, setMetric] = useState<Metric>("cumulative_return");
  const [drawer, setDrawer] = useState<string | null>(null);
  const selectedId = sel.strategy;
  const ranking = useQuery(`ranking:${selectedId}`, () => api.ranking(selectedId), { refreshOn: ["backtest.completed", "strategy.evaluated"] });

  // Evaluate (legacy contract) — unchanged behaviour.
  const [evalStrategy, setEvalStrategy] = useState(LEGACY.includes(selectedId) ? selectedId : "momentum");
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState("");
  const run = async () => {
    setBusy(true);
    setErr("");
    setResult(null);
    try {
      const done = await runJob(() => api.evaluate(evalStrategy, sel.instrument, sel.interval === "1w" ? "1d" : sel.interval), setJob);
      setResult(done.result);
      ranking.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const all = strategies.data ?? [];
  const rows = all.filter((s) => policy === "all" || (policy === "both" ? !!s.policies?.length : s.policy === policy));
  const selected = all.find((s) => s.strategy_id === selectedId) ?? null;
  const drawerStrategy = all.find((s) => s.strategy_id === drawer) ?? null;

  // Support scope: required capability × active provider's reported capabilities.
  const active = settings?.providers.find((p) => p.provider === settings.active_provider);
  const capState = (cap: string): 2 | 1 | 0 => {
    const c = active?.capabilities.find((x) => x.capability === cap);
    if (!c) return 1; // not reported by the provider registry
    return c.supported ? 2 : 0;
  };
  const caps = useMemo(() => [...new Set(all.flatMap((s) => s.required_capabilities ?? []))].sort(), [all]);
  const support = (s: StrategyInfo) => {
    const states = (s.required_capabilities ?? []).map(capState);
    return states.includes(0) ? "unsupported" : states.includes(1) ? "unverified" : "supported";
  };
  const supportCounts = { supported: 0, unverified: 0, unsupported: 0 } as Record<string, number>;
  all.forEach((s) => (supportCounts[support(s)] += 1));
  const matrixOpt = useMemo(() => {
    if (!rows.length || !caps.length) return null;
    const cells: [number, number, number | null][] = [];
    rows.forEach((s, y) => caps.forEach((c, x) => cells.push([x, y, (s.required_capabilities ?? []).includes(c) ? capState(c) : null])));
    const opt: any = gridHeatmapOption(caps, rows.map((s) => s.strategy_id), cells, {
      min: 0,
      max: 2,
      colors: ["#dc2626", "#f59e0b", "#16a34a"],
      fmt: (v) => (v === 2 ? "supported" : v === 1 ? "not reported" : "unsupported"),
      visual: false,
    });
    opt.grid = { left: 170, right: 12, top: 8, bottom: 64 };
    opt.yAxis.axisLabel = { fontSize: 9, color: C.text };
    opt.xAxis.axisLabel = { fontSize: 9, rotate: 30 };
    return opt;
  }, [rows, caps, active]); // eslint-disable-line react-hooks/exhaustive-deps

  // Signal distribution from the stored ranking (latest dataset only).
  const rank: any[] = ranking.data ?? [];
  const latestDs = useMemo(() => {
    let best = "";
    let ts = "";
    for (const r of rank) if (String(r.decision_at) > ts) [ts, best] = [String(r.decision_at), r.dataset_id];
    return best;
  }, [rank]);
  const rankRows = rank.filter((r) => r.dataset_id === latestDs);
  const sigCats = [...new Set(rankRows.map((r) => r.signal ?? "—"))].sort();
  const evalRows: any[] = result?.results ?? [];
  const evalCats = [...new Set(evalRows.map((r) => r.signal ?? r.status ?? "—"))];
  const cats = [...new Set([...sigCats, ...evalCats])].sort();
  const sigOpt = cats.length
    ? categoryBarOption(
        cats,
        [
          ...(rankRows.length ? [{ name: `stored · ${latestDs}`, data: cats.map((c) => rankRows.filter((r) => (r.signal ?? "—") === c).length) }] : []),
          ...(evalRows.length ? [{ name: "this evaluation", data: cats.map((c) => evalRows.filter((r) => (r.signal ?? r.status ?? "—") === c).length), color: C.warn }] : []),
        ],
        { unit: "instruments" },
      )
    : null;

  // Backtest comparison across strategies (stored runs only; never re-derived).
  const runList: any[] = runs.data ?? [];
  const latestByStrategy = useMemo(() => {
    const m = new Map<string, any>();
    for (const r of runList) if (!r.kind && (!m.has(r.strategy_id) || r.created_at > m.get(r.strategy_id).created_at)) m.set(r.strategy_id, r);
    return [...m.values()];
  }, [runList]);
  const mInfo = METRICS.find((m) => m.value === metric)!;
  const cmpOpt = latestByStrategy.length
    ? runComparisonOption(
        latestByStrategy.map((r) => ({ label: r.strategy_id, metrics: r.metrics ?? {} })),
        metric,
        mInfo.unit,
        conv,
      )
    : null;

  const stratRuns = runList.filter((r) => r.strategy_id === selectedId && !r.kind).sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  const latestRun = stratRuns[0];
  const prices = useQuery(latestRun ? `run-prices:${latestRun.run_id}` : null, (s) => api.backtestPrices(latestRun.run_id, undefined, s));
  const overlayOpt = useMemo(() => (prices.data?.available ? tradeOverlayOption(prices.data, conv) : null), [prices.data, conv]);

  const columns: Column<StrategyInfo>[] = useMemo(
    () => [
      { key: "strategy_id", label: "ID", value: (s) => s.strategy_id },
      { key: "name", label: "Name", value: (s) => s.name },
      { key: "policy", label: "Policy", value: policyOf },
      {
        key: "support",
        label: `On ${settings?.active_provider ?? "provider"}`,
        value: (s) => support(s),
        render: (s) => {
          const v = support(s);
          return <span className={`badge ${v === "supported" ? "ok" : v === "unsupported" ? "bad" : "warn"}`}>{v}</span>;
        },
      },
      { key: "caps", label: "Requires", value: (s) => (s.required_capabilities ?? []).join(", "), render: (s) => <span className="wrap">{(s.required_capabilities ?? []).join(", ") || "—"}</span> },
      { key: "profit", label: "Profitability", value: (s) => s.profitability_status, render: (s) => <span className="badge gray">{s.profitability_status ?? "UNVERIFIED"}</span> },
    ],
    [settings, active], // eslint-disable-line react-hooks/exhaustive-deps
  );

  const intraday = all.filter((s) => s.policy === "intraday").length;
  const swing = all.filter((s) => s.policy === "swing").length;
  const both = all.filter((s) => s.policies?.length).length;

  return (
    <div className="page stack" data-testid="page-strategy">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Strategy</strong>
        <span className="lbl">Policy</span>
        <Seg
          label="policy"
          value={policy}
          onChange={setPolicy}
          options={[
            { value: "all", label: `All ${all.length}` },
            { value: "intraday", label: `Intraday ${intraday}` },
            { value: "swing", label: `Swing ${swing}` },
            { value: "both", label: `Both ${both}` },
          ]}
        />
        <span className="lbl">Selected</span>
        <select data-testid="strategy-select" value={selectedId} onChange={(e) => set({ strategy: e.target.value })}>
          {all.map((s) => (
            <option key={s.strategy_id} value={s.strategy_id}>
              {s.strategy_id}
            </option>
          ))}
        </select>
        <button onClick={() => setDrawer(selectedId)}>Details</button>
        <span className="spacer" />
        <button onClick={() => go("screener")}>Screener →</button>
        <button onClick={() => go("backtest")}>Backtest →</button>
      </div>

      <div className="kpis" data-testid="strategy-kpis">
        <Kpi label="Strategies" value={all.length} sub={`${intraday} intraday · ${swing} swing · ${both} both`} />
        <Kpi label={`Supported on ${settings?.active_provider ?? "—"}`} value={supportCounts.supported} sub="all required capabilities reported" />
        <Kpi label="Not verifiable" value={supportCounts.unverified} sub="a capability the provider does not report" />
        <Kpi label="Unsupported" value={supportCounts.unsupported} sub="would return WITHHELD" />
        <Kpi label="Profitability" value="UNVERIFIED" sub="scores are not probabilities" />
      </div>

      <div className="grid c2">
        <ChartFrame
          title="Support scope"
          unit={`required capability vs ${settings?.active_provider ?? "active provider"}`}
          kind={settings?.data_kind}
          loading={strategies.loading}
          error={strategies.error}
          empty={strategies.data && !rows.length ? "No strategies match." : null}
          notes="Green = provider reports the capability as supported, red = reported unsupported (signals WITHHELD), amber = capability not reported by the provider registry (e.g. derived sector bars, order book) so support cannot be verified. Blank = not required. Click a row to open its details."
          testId="chart-strategy-support"
        >
          <EChart
            option={matrixOpt}
            identity={`support|${policy}|${settings?.active_provider}`}
            height={Math.max(240, rows.length * 16 + 80)}
            summary="strategy by capability support matrix"
            testId="strategy-support"
            onEvents={{ click: (p: any) => rows[p?.value?.[1]] && (set({ strategy: rows[p.value[1]].strategy_id }), setDrawer(rows[p.value[1]].strategy_id)) }}
          />
        </ChartFrame>
        <div className="stack">
          <ChartFrame
            title={`Signal distribution · ${selectedId}`}
            unit="instruments per signal"
            source={rankRows.length ? `stored ranking ${latestDs} · n=${rankRows.length}` : ""}
            loading={ranking.loading}
            error={ranking.error}
            empty={ranking.data && !cats.length ? "No stored signals for this strategy. Evaluate it below or run a backtest." : null}
            notes="Counts of the latest stored evaluation only. Earlier signals are not reconstructed from the latest one."
            testId="chart-strategy-signals"
          >
            <EChart option={sigOpt} identity={`sig|${ranking.dataKey}|${result?.decision_at ?? ""}`} height={200} summary="signal distribution" testId="strategy-signals" />
          </ChartFrame>
          <ChartFrame
            title="Backtest comparison"
            unit={`latest stored single-instrument run per strategy · ${mInfo.label}`}
            loading={runs.loading}
            error={runs.error}
            empty={runs.data && !latestByStrategy.length ? "No stored backtest runs yet." : null}
            actions={<Seg label="metric" value={metric} onChange={setMetric} options={METRICS.map(({ value, label }) => ({ value, label }))} />}
            notes="Runs may differ in dataset, instrument and window; compare under the same conditions in Backtest → Compare."
            testId="chart-strategy-compare"
          >
            <EChart option={cmpOpt} identity={`cmp|${runs.dataKey}|${metric}`} height={200} summary="backtest metric by strategy" testId="strategy-compare" />
          </ChartFrame>
        </div>
      </div>

      <ChartFrame
        title={`Entries / exits · ${selectedId}`}
        unit={prices.data?.available ? `${prices.data.instrument_id} · ${prices.data.interval} · KRW · fills from the engine` : "KRW"}
        kind={prices.data?.data_kind}
        source={latestRun ? `run ${latestRun.run_id} · ${fmtTs(latestRun.created_at)} · dataset ${latestRun.dataset_id}` : ""}
        loading={prices.loading || runs.loading}
        error={prices.error}
        empty={
          runs.data && !latestRun
            ? `No backtest run for ${selectedId} yet. Run one in Backtest.`
            : prices.data && !prices.data.available
              ? `Prices unavailable: ${prices.data.reason}`
              : null
        }
        notes="▲ entry fill price, ▼ exit fill price, as stored by the backtest engine on the run's fixed dataset."
        testId="chart-strategy-trades"
      >
        <EChart option={overlayOpt} identity={`trades|${prices.dataKey}`} height={300} summary="price with entry and exit markers" testId="strategy-trades" />
      </ChartFrame>

      <div className="grid c2-1">
        <ChartFrame title="Catalog" unit={`${rows.length} shown`} testId="strategy-catalog">
          <DataTable
            rows={rows}
            columns={columns}
            rowKey={(s) => s.strategy_id}
            searchPlaceholder="Search id / name / capability…"
            onRowClick={(s) => {
              set({ strategy: s.strategy_id });
              setDrawer(s.strategy_id);
            }}
            selectedKey={selectedId}
            maxHeight={380}
            emptyText="No strategies match."
          />
        </ChartFrame>
        <ChartFrame title="Evaluate" unit="legacy strategies · whole universe at the latest bar" testId="strategy-evaluate">
          <div className="row">
            <select value={evalStrategy} onChange={(e) => setEvalStrategy(e.target.value)} aria-label="strategy to evaluate">
              {LEGACY.map((id) => (
                <option key={id} value={id}>
                  {all.find((x) => x.strategy_id === id)?.name ?? id} ({id})
                </option>
              ))}
            </select>
            <span className="muted">
              ref {sel.instrument} {(inst.data ?? []).find((i) => i.instrument_id === sel.instrument)?.name ?? ""} · {sel.interval === "1w" ? "1d" : sel.interval}
            </span>
            <button className="primary" onClick={run} disabled={busy}>
              {busy ? "Evaluating…" : "Run evaluation"}
            </button>
          </div>
          <JobStatus job={job} />
          <ErrorBox error={err} />
          {result && (
            <>
              <p className="muted">
                {result.strategy_id} · decision {fmtTs(result.decision_at)}
                {result.dataset_id ? ` · dataset ${result.dataset_id}` : ""} · {evalRows.length} rows
              </p>
              {evalRows.length === 0 ? (
                <Empty text="Evaluation returned no rows." />
              ) : (
                <div className="table-wrap" style={{ maxHeight: 240 }}>
                  <table>
                    <thead>
                      <tr>
                        <th>Code</th>
                        <th>Signal</th>
                        <th className="num">Score</th>
                        <th>Rationale</th>
                      </tr>
                    </thead>
                    <tbody>
                      {evalRows.map((r: any) => (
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
          <p className="muted">Library strategies are exercised via Backtest and Alpha until an evaluate contract covers them.</p>
        </ChartFrame>
      </div>

      {selected === null && strategies.data && <Empty text="Selected strategy is not in the catalog." />}
      {drawerStrategy && (
        <DetailDrawer title={`${drawerStrategy.name} (${drawerStrategy.strategy_id})`} onClose={() => setDrawer(null)}>
          <Kv
            items={[
              ["Policy", policyOf(drawerStrategy) || "—"],
              ["Version", drawerStrategy.version],
              ["Support", support(drawerStrategy)],
              ["Required capabilities", (drawerStrategy.required_capabilities ?? []).join(", ") || "—"],
              ["Required features", (drawerStrategy.required_features ?? []).join(", ") || "—"],
              ["Params", drawerStrategy.params ? Object.entries(drawerStrategy.params).map(([k, v]) => `${k}=${v}`).join(", ") : "—"],
              ["Signal contract", drawerStrategy.signal_contract ?? "—"],
              ["Entry rules", drawerStrategy.entry_rules ?? "—"],
              ["Exit rules", drawerStrategy.exit_rules ?? "—"],
              ["Risk conditions", drawerStrategy.risk_conditions ?? "—"],
              ["Withheld conditions", drawerStrategy.withheld_conditions ?? "—"],
              ["Limitations", drawerStrategy.limitations ?? "—"],
              ["Profitability", drawerStrategy.profitability_status ?? "UNVERIFIED"],
              ["Stored runs", String(runList.filter((r) => r.strategy_id === drawerStrategy.strategy_id).length)],
            ]}
          />
          <p className="muted">
            Parameter sensitivity needs at least two stored runs of this strategy with different parameters; it is not estimated from a single run.
          </p>
        </DetailDrawer>
      )}
    </div>
  );
}
