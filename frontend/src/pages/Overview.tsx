import { useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs, shortId, todayKst } from "../format";
import { ErrorBox, JobStatus, KindBadge, ProgressBar, StateBadge } from "../components/ui";
import { Diagnostics, Kpi, useConvention } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { indexLineOption } from "../visualization/financial/market";
import { barRankOption, categoryBarOption } from "../visualization/statistical/stats";
import { runComparisonOption } from "../visualization/performance/performance";
import { kstDate } from "../visualization/core/time";

const SSE_DATA = ["collection.completed", "market.data.received"];

export function Overview() {
  const { navigate, settings } = useApp();
  const { go } = useWorkspace();
  const conv = useConvention();
  const ov = useQuery("overview", (s) => api.overview(s), { refreshOn: [...SSE_DATA, "job.completed", "alpha.updated", "paper.filled"] });
  const health = useQuery("health", () => api.health());
  const kospi = useQuery("index:0001", (s) => api.indexSeries("0001", "1d", 250, s), { refreshOn: SSE_DATA });
  const kosdaq = useQuery("index:1001", (s) => api.indexSeries("1001", "1d", 250, s), { refreshOn: SSE_DATA });
  const breadth = useQuery("breadth:1d", (s) => api.breadth("1d", s), { refreshOn: SSE_DATA });
  const alpha = useQuery("alpha-ranking:1d", () => api.alphaRanking("1d"), { refreshOn: ["alpha.updated"] });
  const runs = useQuery("backtest-runs", () => api.backtestRuns(), { refreshOn: ["job.completed"] });
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionErr, setActionErr] = useState("");
  const [actionMsg, setActionMsg] = useState("");

  const collectToday = async () => {
    setBusy(true);
    setActionErr("");
    setActionMsg("");
    try {
      const day = todayKst();
      const done = await runJob(() => api.collect(day), setJob);
      const inserted = (done.result?.batches ?? []).reduce((a: number, b: any) => a + (b.rows_inserted ?? 0), 0);
      setActionMsg(`Collection ${day} done${inserted ? `: ${fmtInt(inserted)} rows inserted` : ""}.`);
      ov.reload();
    } catch (e) {
      setActionErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const d = ov.data;
  const kind = d?.data_kind ?? settings?.data_kind;

  const indexOpt = useMemo(() => {
    const s = [kospi.data, kosdaq.data].filter((x) => x && x.close.length);
    return s.length ? indexLineOption(s.map((x: any) => ({ name: x.name, timestamps: x.timestamps, close: x.close }))) : null;
  }, [kospi.data, kosdaq.data]);
  const indexEmpty = !kospi.loading && !kosdaq.loading && !kospi.error && !indexOpt ? "No index bars stored yet (Data → collect auxiliary data)." : null;

  const b = breadth.data;
  const breadthOpt = useMemo(
    () => (b ? categoryBarOption(["Advance", "Decline", "Unchanged", "No data"], [{ name: "instruments", data: [b.advance, b.decline, b.unchanged, b.no_change_data] }], { unit: "count" }) : null),
    [b],
  );
  const sectorOpt = useMemo(
    () =>
      b
        ? barRankOption(
            [...b.sectors]
              .sort((x: any, y: any) => (y.mean_change_pct ?? -1e9) - (x.mean_change_pct ?? -1e9))
              .map((s: any) => ({ name: `${s.sector} (n=${s.with_change})`, value: s.mean_change_pct })),
            { unit: "%p", fmt: (v) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`, signColors: true, convention: conv },
          )
        : null,
    [b, conv],
  );

  const cands: any[] = alpha.data?.candidates ?? [];
  const alphaOpt = useMemo(
    () =>
      cands.length
        ? barRankOption(
            cands.slice(0, 10).map((c) => ({ name: c.instrument_id, value: c.net_ev ?? null, id: c.instrument_id })),
            { unit: "net E[return]", fmt: (v) => fmtPct(v, 2), signColors: true, convention: conv },
          )
        : null,
    [cands, conv],
  );

  const runList: any[] = runs.data ?? [];
  const runOpt = useMemo(
    () =>
      runList.length
        ? runComparisonOption(
            [...runList]
              .reverse()
              .slice(-12)
              .map((r) => ({ label: `${r.strategy_id} ${String(r.created_at ?? "").slice(5, 10)}`, metrics: r.metrics ?? {} })),
            "cumulative_return",
            "fraction",
            conv,
          )
        : null,
    [runList, conv],
  );

  return (
    <div className="page stack" data-testid="page-overview">
      <div className="row">
        <strong style={{ fontSize: 15 }}>Overview</strong>
        <KindBadge kind={kind} provider={d?.active_provider ?? settings?.active_provider} />
        <button className="primary" onClick={collectToday} disabled={busy}>
          {busy ? "Collecting…" : `Collect today (${todayKst()})`}
        </button>
        <span className="spacer" />
        <button
          onClick={() => {
            ov.reload();
            health.reload();
            kospi.reload();
            kosdaq.reload();
            breadth.reload();
          }}
        >
          Refresh
        </button>
      </div>
      <JobStatus job={job} />
      {actionMsg && <div className="ok-box">{actionMsg}</div>}
      <ErrorBox error={actionErr} />
      <ErrorBox error={ov.error} onRetry={() => ov.reload()} />

      <div className="kpis" data-testid="overview-kpis">
        <Kpi label="Server" value={health.data ? <StateBadge state={health.data.status} /> : "…"} sub={d ? `v${d.version}` : ""} />
        <Kpi label="Instruments" value={fmtInt(d?.coverage.instruments)} sub={`last bar ${d?.coverage.last_bar ? kstDate(d.coverage.last_bar) : "—"}`} />
        <Kpi label="Advance / Decline" value={b ? `${b.advance} / ${b.decline}` : "—"} sub={b ? `sample of ${b.universe_size}` : ""} />
        <Kpi label="Regime (005930 1d)" value={d?.regime?.regime ?? "—"} sub={d?.regime ? "" : "no regime yet"} />
        <Kpi label="Alpha models" value={fmtInt(d?.alpha.models)} sub={d?.alpha.latest_model_id ? shortId(d.alpha.latest_model_id, 10) : "none"} />
        <Kpi label="Paper equity" value={d ? fmtInt(d.paper.total_equity) : "—"} sub={`KRW · ${fmtInt(d?.paper.accounts)} virtual acct`} />
        <Kpi label="Jobs" value={d ? `${d.jobs.running} / ${d.jobs.queued}` : "—"} sub="running / queued" />
        <Kpi label="Quality issues" value={fmtInt(d?.quality_issues)} sub={`${fmtInt(d?.datasets)} datasets`} />
      </div>

      <div className="grid c2-1">
        <ChartFrame
          title="KOSPI · KOSDAQ"
          unit="index points, daily close (KST)"
          kind={kospi.data?.data_kind}
          source={kospi.data ? `${kospi.data.timestamps.length} bars · ${kospi.data.dataset_ids?.[0] ?? ""}` : ""}
          loading={kospi.loading || kosdaq.loading}
          error={kospi.error || kosdaq.error}
          empty={indexEmpty}
          testId="chart-index"
        >
          <EChart option={indexOpt} identity={`idx|${kospi.dataKey}|${kosdaq.dataKey}`} height={260} summary="KOSPI and KOSDAQ daily close" testId="ov-index" />
        </ChartFrame>
        <ChartFrame
          title="Breadth"
          unit="instruments (last close vs previous)"
          kind={b?.data_kind}
          source={b ? `stored sample, N=${b.universe_size} (not the full market)` : ""}
          loading={breadth.loading}
          error={breadth.error}
          empty={b && b.universe_size === 0 ? "No daily bars yet." : null}
          testId="chart-breadth"
        >
          <EChart option={breadthOpt} identity={`br|${breadth.dataKey}`} height={260} summary="advance decline unchanged counts" testId="ov-breadth" />
        </ChartFrame>
      </div>

      <div className="grid c3">
        <ChartFrame
          title="Sector change"
          unit="mean change, %p"
          kind={b?.data_kind}
          source={b ? `equal-weighted, sample N=${b.universe_size}` : ""}
          loading={breadth.loading}
          error={breadth.error}
          empty={b && b.sectors.length === 0 ? "No sector data." : null}
          notes={b ? `${b.aggregation}. Universe: stored instruments only (sample), so sector values are not market-wide.` : null}
          testId="chart-sector"
        >
          <EChart option={sectorOpt} identity={`sec|${breadth.dataKey}`} height={260} summary="sector mean change" testId="ov-sector" />
        </ChartFrame>
        <ChartFrame
          title="Alpha candidates"
          unit="net expected return (fraction, after cost)"
          kind={alpha.data?.data_kind}
          source={alpha.data?.model_id ? `model ${shortId(alpha.data.model_id, 10)}` : ""}
          loading={alpha.loading}
          error={alpha.error}
          empty={!alpha.loading && !alpha.error && !cands.length ? alpha.data?.note ?? "No alpha candidates." : null}
          actions={<button className="link" onClick={() => navigate("alpha")}>Alpha →</button>}
          testId="chart-alpha-top"
        >
          <EChart
            option={alphaOpt}
            identity={`al|${alpha.dataKey}`}
            height={260}
            summary="top alpha candidates by net expected return"
            testId="ov-alpha"
            onEvents={{ click: (p: any) => p?.data?.id && go("market", { instrument: p.data.id }) }}
          />
        </ChartFrame>
        <ChartFrame
          title="Recent backtests"
          unit="cumulative return (fraction)"
          kind={kind}
          source={runList.length ? `${Math.min(12, runList.length)} latest persisted runs` : ""}
          loading={runs.loading}
          error={runs.error}
          empty={!runs.loading && !runs.error && !runList.length ? "No persisted backtest runs." : null}
          actions={<button className="link" onClick={() => navigate("backtest")}>Backtest →</button>}
          testId="chart-runs"
        >
          <EChart option={runOpt} identity={`runs|${runs.dataKey}`} height={260} summary="cumulative return of recent backtests" testId="ov-runs" />
        </ChartFrame>
      </div>

      <div className="grid c2">
        <ChartFrame
          title="Top ranking"
          unit="strategy score 0-100 (ranking signal, not a probability)"
          kind={kind}
          loading={ov.loading && !d}
          empty={d && d.ranking_top.length === 0 ? "No evaluation yet — run Strategy → Evaluate." : null}
          actions={<button className="link" onClick={() => navigate("screener")}>Screener →</button>}
        >
          <div className="table-wrap">
          <table>
            <thead>
              <tr><th>#</th><th>Code</th><th>Signal</th><th className="num">Score</th><th>Dataset</th></tr>
            </thead>
            <tbody>
              {(d?.ranking_top ?? []).slice(0, 6).map((r: any, i: number) => (
                <tr key={`${r.instrument_id}-${i}`} className="clickable" onClick={() => go("market", { instrument: r.instrument_id })}>
                  <td>{r.rank ?? i + 1}</td>
                  <td>{r.instrument_id}</td>
                  <td>{r.signal ?? "—"}</td>
                  <td className="num">{fmtNum(r.score)}</td>
                  <td className="muted">{r.dataset_id}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </ChartFrame>
        <ChartFrame title="Operations" unit="providers · recent jobs" kind={kind} loading={ov.loading && !d}>
          <div className="row" style={{ marginBottom: 6 }}>
            {(d?.providers ?? []).map((p) => (
              <span key={p.provider} className="tag" title={`enabled ${p.enabled}, configured ${p.configured}`}>
                {p.provider}
                {p.provider === d?.active_provider ? " ●" : ""} <StateBadge state={p.health_state} />
              </span>
            ))}
          </div>
          <div className="table-wrap">
          <table>
            <tbody>
              {(d?.jobs.recent ?? []).slice(0, 5).map((j) => (
                <tr key={j.job_id}>
                  <td>{j.job_type}</td>
                  <td className="muted">{j.target}</td>
                  <td><StateBadge state={j.state} /></td>
                  <td><ProgressBar value={j.progress} state={j.state} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          {d && d.jobs.recent.length === 0 && <p className="muted">No jobs yet.</p>}
        </ChartFrame>
      </div>

      <Diagnostics title="Server details">
        <div className="muted">
          Started {fmtTs(health.data?.started_at)} · DuckDB {health.data?.dependencies?.duckdb ? "connected" : "—"} · SQLite{" "}
          {health.data?.dependencies?.sqlite ? "connected (WAL)" : "—"} · bars 1m / 5m / 1d {fmtInt(d?.coverage.bars_1m)} / {fmtInt(d?.coverage.bars_5m)} /{" "}
          {fmtInt(d?.coverage.bars_1d)}. Live providers stay UNVERIFIED until the API Configuration Gate.
        </div>
      </Diagnostics>
    </div>
  );
}
