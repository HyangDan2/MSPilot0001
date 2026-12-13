import { useEffect, useMemo, useState } from "react";
import { api, type Job, type Schedule } from "../api";
import { errText, fmtTs, shortId } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Empty, ErrorBox, JsonView, Kv, ProgressBar, StateBadge } from "../components/ui";
import { DetailDrawer, Kpi } from "../components/viz";
import { useQuery } from "../state/query";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { durationOption, jobTimelineOption, scheduleOption, stateDistributionOption } from "../visualization/ops/jobs";

const STATES = ["ALL", "queued", "running", "done", "failed", "cancelled"];
const JOB_EVENTS = ["job.started", "job.progress", "job.completed", "job.failed"];

/** Job Manager: timeline of recorded submit/finish times, progress of
 *  active jobs, state distribution, recent durations, schedules; cancel,
 *  detail (result / error) in a drawer. */
export function JobManager() {
  const jobs = useQuery("jm-jobs", () => api.jobs(100), { refreshOn: JOB_EVENTS, throttleMs: 400 });
  const schedules = useQuery("jm-schedules", () => api.schedules());
  const [stateFilter, setStateFilter] = useState("ALL");
  const [selectedId, setSelectedId] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [cronDraft, setCronDraft] = useState<Record<string, string>>({});
  const [schedBusy, setSchedBusy] = useState("");
  const detail = useQuery(selectedId ? `jm-job:${selectedId}` : null, () => api.job(selectedId), { refreshOn: JOB_EVENTS, throttleMs: 400 });

  const all: Job[] = jobs.data ?? [];
  const active = all.filter((j) => j.state === "running" || j.state === "queued");
  // Poll fallback while anything is active (SSE may be unavailable).
  useEffect(() => {
    if (!active.length) return;
    const t = setInterval(() => jobs.reload(), 5000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active.length]);

  const cancel = async (job: Job) => {
    setErr("");
    setMsg("");
    try {
      const r = await api.cancelJob(job.job_id);
      setMsg(r.cancel_requested ? `Cancel requested for ${job.job_type} (${shortId(job.job_id)}).` : `Job ${shortId(job.job_id)} could not be cancelled (already finished?).`);
      jobs.reload();
      if (selectedId === job.job_id) detail.reload();
    } catch (e) {
      setErr(errText(e));
    }
  };
  const updateSchedule = async (s: Schedule, body: { enabled?: boolean; cron_expr?: string }) => {
    setSchedBusy(s.schedule_id);
    setErr("");
    setMsg("");
    try {
      const updated = await api.updateSchedule(s.schedule_id, body);
      setMsg(`Schedule ${updated.schedule_id} saved (enabled=${updated.enabled}, cron="${updated.cron_expr}").`);
      setCronDraft((d) => ({ ...d, [s.schedule_id]: updated.cron_expr }));
      schedules.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setSchedBusy("");
    }
  };

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const j of all) c[j.state] = (c[j.state] ?? 0) + 1;
    return c;
  }, [all]);
  const rows = all.filter((j) => stateFilter === "ALL" || j.state === stateFilter);
  const timelineOpt = useMemo(() => (all.length ? jobTimelineOption(all) : null), [all]);
  const stateOpt = useMemo(() => (all.length ? stateDistributionOption(counts) : null), [all, counts]);
  const durOpt = useMemo(() => (all.some((j) => ["done", "failed", "cancelled"].includes(j.state)) ? durationOption(all) : null), [all]);
  const sch: Schedule[] = schedules.data ?? [];
  const schOpt = useMemo(() => (sch.length ? scheduleOption(sch) : null), [sch]);
  const finished = all.filter((j) => j.state === "done" || j.state === "failed");
  const failRate = finished.length ? (counts.failed ?? 0) / finished.length : null;

  const jobColumns: Column<Job>[] = useMemo(
    () => [
      { key: "job_type", label: "Type", value: (j) => j.job_type },
      { key: "target", label: "Target", value: (j) => j.target, render: (j) => <span title={j.target}>{shortId(j.target ?? "", 28)}</span> },
      { key: "state", label: "State", value: (j) => j.state, render: (j) => <StateBadge state={j.state} /> },
      { key: "progress", label: "Progress", num: true, value: (j) => j.progress, render: (j) => <ProgressBar value={j.progress} state={j.state} /> },
      { key: "created_at", label: "Submitted", value: (j) => j.created_at, render: (j) => fmtTs(j.created_at) },
      { key: "updated_at", label: "Updated", value: (j) => j.updated_at, render: (j) => fmtTs(j.updated_at) },
      {
        key: "actions",
        label: "",
        sortable: false,
        value: () => "",
        render: (j) =>
          j.state === "running" || j.state === "queued" ? (
            <button
              onClick={(e) => {
                e.stopPropagation();
                void cancel(j);
              }}
            >
              Cancel
            </button>
          ) : null,
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [selectedId],
  );
  const d = detail.data;

  return (
    <div className="page stack" data-testid="page-jobs">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Job Manager</strong>
        <span className="muted">Live via SSE{active.length ? " + 5 s poll" : ""}</span>
        <span className="spacer" />
        <button
          onClick={() => {
            jobs.reload();
            schedules.reload();
          }}
        >
          Refresh
        </button>
      </div>
      <ErrorBox error={err} />
      {msg && <div className="ok-box">{msg}</div>}

      <div className="kpis" data-testid="jobs-kpis">
        <Kpi label="Running · queued" value={`${counts.running ?? 0} · ${counts.queued ?? 0}`} sub={`${all.length} recent jobs`} />
        <Kpi label="Done" value={counts.done ?? 0} />
        <Kpi label="Failed" value={counts.failed ?? 0} tone={(counts.failed ?? 0) > 0 ? "down" : ""} sub={failRate === null ? "" : `${(failRate * 100).toFixed(1)}% of finished`} />
        <Kpi label="Cancelled" value={counts.cancelled ?? 0} />
        <Kpi label="Schedules" value={`${sch.filter((s) => s.enabled).length}/${sch.length}`} sub="enabled" />
      </div>

      {active.length > 0 && (
        <ChartFrame title="Active jobs" unit="progress % reported by the job" testId="jobs-active">
          <div className="stack">
            {active.map((j) => (
              <div className="row" key={j.job_id}>
                <span style={{ minWidth: 160 }}>{j.job_type}</span>
                <StateBadge state={j.state} />
                <ProgressBar value={j.progress} state={j.state} />
                <span className="muted">submitted {fmtTs(j.created_at)}</span>
                <button onClick={() => void cancel(j)}>Cancel</button>
              </div>
            ))}
          </div>
        </ChartFrame>
      )}

      <ChartFrame
        title="Job timeline"
        unit="submit → finish, KST"
        loading={jobs.loading}
        error={jobs.error}
        empty={jobs.data && !all.length ? "No jobs yet. Collect data or run a backtest." : null}
        notes="Jobs record submission time and their last update only, so a bar spans submission to completion and includes queue wait. Queued and running jobs show a submission marker without an end."
        testId="chart-jobs-timeline"
      >
        <EChart option={timelineOpt} identity={`jt|${jobs.dataKey}`} height={Math.max(200, new Set(all.map((j) => j.job_type)).size * 30 + 70)} summary="job timeline" testId="jobs-timeline" onEvents={{ click: (p: any) => p?.data?.j && setSelectedId(p.data.j.job_id) }} />
      </ChartFrame>

      <div className="grid c3">
        <ChartFrame title="State distribution" unit={`last ${all.length} jobs`} loading={jobs.loading} empty={jobs.data && !all.length ? "No jobs." : null} testId="chart-jobs-states">
          <EChart option={stateOpt} identity={`js|${jobs.dataKey}`} height={220} summary="job state distribution" testId="jobs-states" />
        </ChartFrame>
        <ChartFrame title="Recent durations" unit="seconds, submit → finish, by type" loading={jobs.loading} empty={jobs.data && !durOpt ? "No finished jobs." : null} testId="chart-jobs-durations">
          <EChart option={durOpt} identity={`jd|${jobs.dataKey}`} height={220} summary="recent job durations" testId="jobs-durations" />
        </ChartFrame>
        <ChartFrame title="Schedules" unit="last / next run reported by the scheduler" loading={schedules.loading} error={schedules.error} empty={schedules.data && !sch.length ? "No schedules configured." : null} testId="chart-jobs-schedules">
          <EChart option={schOpt} identity={`jsch|${schedules.dataKey}`} height={220} summary="schedule last and next runs" testId="jobs-schedules" />
        </ChartFrame>
      </div>

      <ChartFrame title="Jobs" unit="click a row for result / error detail" loading={jobs.loading} testId="jobs-table">
        <DataTable
          rows={rows}
          columns={jobColumns}
          rowKey={(j) => j.job_id}
          searchPlaceholder="Search type / target / window…"
          onRowClick={(j) => setSelectedId(j.job_id)}
          selectedKey={selectedId}
          maxHeight={420}
          emptyText="No jobs in this state."
          filters={
            <select value={stateFilter} onChange={(e) => setStateFilter(e.target.value)} aria-label="state filter">
              {STATES.map((s) => (
                <option key={s} value={s}>
                  {s === "ALL" ? "State: all" : `${s} (${counts[s] ?? 0})`}
                </option>
              ))}
            </select>
          }
        />
      </ChartFrame>

      <ChartFrame title="Schedule settings" unit="persisted on the server; live-applied when possible" error={schedules.error} testId="jobs-schedule-table">
        {sch.length === 0 ? (
          <Empty text="No schedules configured." />
        ) : (
          <div className="table-wrap" style={{ maxHeight: 300 }}>
            <table>
              <thead>
                <tr>
                  <th>Schedule</th>
                  <th>Job type</th>
                  <th>Target</th>
                  <th>Cron</th>
                  <th>Enabled</th>
                  <th>Last run</th>
                  <th>Next run</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {sch.map((s) => {
                  const draft = cronDraft[s.schedule_id] ?? s.cron_expr;
                  const dirty = draft !== s.cron_expr;
                  return (
                    <tr key={s.schedule_id}>
                      <td>{s.schedule_id}</td>
                      <td>{s.job_type}</td>
                      <td>{s.target}</td>
                      <td>
                        <input value={draft} onChange={(e) => setCronDraft((dr) => ({ ...dr, [s.schedule_id]: e.target.value }))} style={{ width: 150, fontFamily: "ui-monospace, monospace" }} aria-label={`cron for ${s.schedule_id}`} />
                      </td>
                      <td>
                        <label>
                          <input type="checkbox" checked={s.enabled} disabled={schedBusy === s.schedule_id} onChange={(e) => void updateSchedule(s, { enabled: e.target.checked })} />
                          {s.enabled ? "on" : "off"}
                        </label>
                      </td>
                      <td>{fmtTs(s.last_run_at)}</td>
                      <td>{fmtTs(s.next_run_at)}</td>
                      <td>
                        <button disabled={!dirty || schedBusy === s.schedule_id} onClick={() => void updateSchedule(s, { cron_expr: draft })}>
                          Save cron
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </ChartFrame>

      {selectedId && (
        <DetailDrawer title={`Job ${shortId(selectedId, 16)}`} onClose={() => setSelectedId("")}>
          <ErrorBox error={detail.error} onRetry={() => detail.reload()} />
          {d ? (
            <>
              <div className="row">
                <StateBadge state={d.state} />
                <ProgressBar value={d.progress} state={d.state} />
                {(d.state === "running" || d.state === "queued") && <button onClick={() => void cancel(d)}>Cancel job</button>}
              </div>
              <Kv
                items={[
                  ["Type / target", `${d.job_type} · ${d.target}`],
                  ["Window", d.window || "—"],
                  ["Submitted / updated", `${fmtTs(d.created_at)} / ${fmtTs(d.updated_at)}`],
                ]}
              />
              {d.error && (
                <>
                  <h3 style={{ marginTop: 8 }}>Error</h3>
                  <div className="error-box">{d.error}</div>
                </>
              )}
              <h3 style={{ marginTop: 8 }}>Result</h3>
              {d.result === null || d.result === undefined ? <Empty text={d.state === "done" ? "Job finished with no result payload." : "No result yet."} /> : <JsonView value={d.result} maxHeight={420} />}
            </>
          ) : (
            <Empty text={detail.loading ? "Loading job detail…" : "No detail."} />
          )}
        </DetailDrawer>
      )}
    </div>
  );
}
