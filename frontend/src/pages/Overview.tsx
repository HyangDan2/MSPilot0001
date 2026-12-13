import { useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { useLoad } from "../hooks";
import { errText, fmtInt, fmtNum, fmtTs, shortId, todayKst } from "../format";
import { Card, Empty, ErrorBox, JobStatus, KindBadge, Kv, Loading, ProgressBar, StateBadge } from "../components/ui";

export function Overview() {
  const { navigate, settings } = useApp();
  const ov = useLoad(() => api.overview());
  const health = useLoad(() => api.health());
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
      const inserted = (done.result?.batches ?? []).reduce(
        (a: number, b: any) => a + (b.rows_inserted ?? 0),
        0,
      );
      setActionMsg(
        `Collection ${day} done${inserted ? `: ${fmtInt(inserted)} rows inserted` : ""}.`,
      );
      await ov.reload();
    } catch (e) {
      setActionErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const d = ov.data;
  const regime = d?.regime;

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Overview</strong>
        <KindBadge kind={d?.data_kind ?? settings?.data_kind} provider={d?.active_provider ?? settings?.active_provider} />
        <button className="primary" onClick={collectToday} disabled={busy}>
          {busy ? "Collecting…" : `Collect today (${todayKst()})`}
        </button>
        <button onClick={() => navigate("market")}>Market</button>
        <button onClick={() => navigate("data")}>Data Manager</button>
        <button onClick={() => navigate("jobs")}>Job Manager</button>
        <button onClick={() => navigate("settings")}>Settings</button>
        <span className="spacer" />
        <button onClick={() => { void ov.reload(); void health.reload(); }}>Refresh</button>
      </div>
      <JobStatus job={job} />
      {actionMsg && <div className="ok-box">{actionMsg}</div>}
      <ErrorBox error={actionErr} />
      <ErrorBox error={ov.error} onRetry={() => void ov.reload()} />
      {ov.loading && !d && <Loading />}
      {d && (
        <>
          <div className="grid c4">
            <Card title="Server" sub={`v${d.version}`}>
              <Kv
                items={[
                  ["Status", health.data ? <StateBadge state={health.data.status} /> : health.error ? <span className="err">{health.error}</span> : "…"],
                  ["Started", health.data ? fmtTs(health.data.started_at) : "—"],
                  ["DuckDB", health.data ? (health.data.dependencies.duckdb ? "connected" : "DOWN") : "—"],
                  ["SQLite", health.data ? (health.data.dependencies.sqlite ? "connected (WAL)" : "DOWN") : "—"],
                  ["Active provider", <>{d.active_provider} <KindBadge kind={d.data_kind} /></>],
                ]}
              />
            </Card>
            <Card title="Coverage" right={<button onClick={() => navigate("data")}>Manage →</button>}>
              <Kv
                items={[
                  ["Instruments", fmtInt(d.coverage.instruments)],
                  ["Bars 1m / 5m / 1d", `${fmtInt(d.coverage.bars_1m)} / ${fmtInt(d.coverage.bars_5m)} / ${fmtInt(d.coverage.bars_1d)}`],
                  ["Last bar", fmtTs(d.coverage.last_bar)],
                  ["Datasets", fmtInt(d.datasets)],
                  ["Quality issues", fmtInt(d.quality_issues)],
                ]}
              />
            </Card>
            <Card title="Market regime" right={<button onClick={() => navigate("research")}>Research →</button>}>
              {regime ? (
                <>
                  <div className="big">{regime.regime ?? "—"}</div>
                  <p className="muted" style={{ margin: "4px 0 0" }}>
                    {regime.rationale ?? ""}
                    {regime.instrument_id ? ` · ${regime.instrument_id} ${regime.interval ?? ""}` : ""}
                  </p>
                </>
              ) : (
                <Empty text="No regime yet — collect daily bars first." />
              )}
            </Card>
            <Card title="Alpha · Paper · Strategies">
              <Kv
                items={[
                  ["Alpha models", `${fmtInt(d.alpha.models)}${d.alpha.latest_model_id ? ` · latest ${shortId(d.alpha.latest_model_id, 12)}` : ""}`],
                  ["Paper accounts", fmtInt(d.paper.accounts)],
                  ["Paper equity", `${fmtInt(d.paper.total_equity)} KRW`],
                  ["Strategies", fmtInt(d.strategies)],
                  ["Jobs", `${fmtInt(d.jobs.running)} running · ${fmtInt(d.jobs.queued)} queued`],
                ]}
              />
              <div className="row" style={{ marginTop: 8 }}>
                <button onClick={() => navigate("alpha")}>Alpha →</button>
                <button onClick={() => navigate("paper")}>Paper →</button>
                <button onClick={() => navigate("strategy")}>Strategy →</button>
              </div>
            </Card>
          </div>

          <div className="grid c3" style={{ marginTop: 10 }}>
            <Card title="Providers" sub="live is UNVERIFIED until the Final API Configuration Gate">
              {d.providers.length === 0 ? (
                <Empty text="No providers reported." />
              ) : (
                <table>
                  <thead>
                    <tr><th>Provider</th><th>Enabled</th><th>Configured</th><th>Health</th></tr>
                  </thead>
                  <tbody>
                    {d.providers.map((p) => (
                      <tr key={p.provider}>
                        <td>{p.provider}{p.provider === d.active_provider ? " ●" : ""}</td>
                        <td>{p.enabled ? "yes" : "no"}</td>
                        <td>{p.configured ? "yes" : "no"}</td>
                        <td><StateBadge state={p.health_state} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
            <Card
              title="Top ranking"
              sub="score is a ranking signal, not a profit probability"
              right={<button onClick={() => navigate("screener")}>Screener →</button>}
            >
              {d.ranking_top.length === 0 ? (
                <Empty text="No evaluation yet — run Strategy → Evaluate." />
              ) : (
                <table>
                  <thead>
                    <tr><th>#</th><th>Code</th><th>Signal</th><th className="num">Score</th></tr>
                  </thead>
                  <tbody>
                    {d.ranking_top.slice(0, 8).map((r: any, i: number) => (
                      <tr key={`${r.instrument_id}-${i}`}>
                        <td>{r.rank ?? i + 1}</td>
                        <td>{r.instrument_id}</td>
                        <td>{r.signal ?? "—"}</td>
                        <td className="num">{fmtNum(r.score)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
            <Card title="Recent jobs" right={<button onClick={() => navigate("jobs")}>All jobs →</button>}>
              {d.jobs.recent.length === 0 ? (
                <Empty text="No jobs yet." />
              ) : (
                <table>
                  <thead>
                    <tr><th>Type</th><th>Target</th><th>State</th><th>Progress</th></tr>
                  </thead>
                  <tbody>
                    {d.jobs.recent.slice(0, 8).map((j) => (
                      <tr key={j.job_id}>
                        <td>{j.job_type}</td>
                        <td>{j.target}</td>
                        <td><StateBadge state={j.state} /></td>
                        <td><ProgressBar value={j.progress} state={j.state} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
