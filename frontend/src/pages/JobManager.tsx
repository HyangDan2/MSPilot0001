import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Job, type Schedule } from "../api";
import { useLoad, useSseEvent } from "../hooks";
import { errText, fmtTs, shortId } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, JsonView, Kv, Loading, ProgressBar, StateBadge } from "../components/ui";

const STATES = ["ALL", "queued", "running", "done", "failed", "cancelled"];

/** Job Manager: live job table (SSE refresh + poll fallback), cancel,
 *  detail with result/error JSON, and persisted schedules. */
export function JobManager() {
  const jobs = useLoad(() => api.jobs(100));
  const schedules = useLoad(() => api.schedules());
  const [stateFilter, setStateFilter] = useState("ALL");
  const [selectedId, setSelectedId] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [cronDraft, setCronDraft] = useState<Record<string, string>>({});
  const [schedBusy, setSchedBusy] = useState("");
  const debounce = useRef<number | undefined>(undefined);

  const detail = useLoad(
    () => (selectedId ? api.job(selectedId) : Promise.resolve(null)),
    [selectedId],
  );

  // SSE live refresh (debounced) + 5s poll while anything is active.
  useSseEvent((type) => {
    if (!type.startsWith("job.")) return;
    window.clearTimeout(debounce.current);
    debounce.current = window.setTimeout(() => {
      void jobs.reload();
      if (selectedId) void detail.reload();
    }, 400);
  });
  const anyActive = (jobs.data ?? []).some((j) => j.state === "running" || j.state === "queued");
  useEffect(() => {
    if (!anyActive) return;
    const t = setInterval(() => void jobs.reload(), 5000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anyActive]);

  const cancel = async (job: Job) => {
    setErr("");
    setMsg("");
    try {
      const r = await api.cancelJob(job.job_id);
      setMsg(
        r.cancel_requested
          ? `Cancel requested for ${job.job_type} (${shortId(job.job_id)}).`
          : `Job ${shortId(job.job_id)} could not be cancelled (already finished?).`,
      );
      await jobs.reload();
      if (selectedId === job.job_id) await detail.reload();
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
      setMsg(
        `Schedule ${updated.schedule_id} saved (enabled=${updated.enabled}, cron="${updated.cron_expr}").`,
      );
      setCronDraft((d) => ({ ...d, [s.schedule_id]: updated.cron_expr }));
      await schedules.reload();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setSchedBusy("");
    }
  };

  const rows = (jobs.data ?? []).filter(
    (j) => stateFilter === "ALL" || j.state === stateFilter,
  );
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const j of jobs.data ?? []) c[j.state] = (c[j.state] ?? 0) + 1;
    return c;
  }, [jobs.data]);

  const jobColumns: Column<Job>[] = useMemo(
    () => [
      { key: "job_type", label: "Type", value: (j) => j.job_type },
      { key: "target", label: "Target", value: (j) => j.target },
      { key: "window", label: "Window", value: (j) => j.window, render: (j) => <span className="wrap">{j.window || "—"}</span> },
      { key: "state", label: "State", value: (j) => j.state, render: (j) => <StateBadge state={j.state} /> },
      {
        key: "progress", label: "Progress", num: true, value: (j) => j.progress,
        render: (j) => <ProgressBar value={j.progress} state={j.state} />,
      },
      { key: "created_at", label: "Created", value: (j) => j.created_at, render: (j) => fmtTs(j.created_at) },
      { key: "updated_at", label: "Updated", value: (j) => j.updated_at, render: (j) => fmtTs(j.updated_at) },
      {
        key: "actions", label: "", sortable: false, value: () => "",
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
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Job Manager</strong>
        {STATES.slice(1).map((s) => (
          <span key={s} className="badge gray">
            {s}: {counts[s] ?? 0}
          </span>
        ))}
        <span className="muted">Live via SSE{anyActive ? " + 5s poll" : ""}.</span>
        <span className="spacer" />
        <button onClick={() => { void jobs.reload(); void schedules.reload(); }}>Refresh</button>
      </div>
      <ErrorBox error={err} />
      {msg && <div className="ok-box">{msg}</div>}

      <Card title="Jobs" sub="click a row for result / error detail">
        <ErrorBox error={jobs.error} onRetry={() => void jobs.reload()} />
        {jobs.loading && !jobs.data ? (
          <Loading />
        ) : (jobs.data ?? []).length === 0 && !jobs.error ? (
          <Empty text="No jobs yet — collect data or run a backtest." />
        ) : (
          <DataTable
            rows={rows}
            columns={jobColumns}
            rowKey={(j) => j.job_id}
            searchPlaceholder="Search type / target / window…"
            onRowClick={(j) => setSelectedId(j.job_id)}
            selectedKey={selectedId}
            maxHeight={440}
            emptyText="No jobs in this state."
            filters={
              <select value={stateFilter} onChange={(e) => setStateFilter(e.target.value)}>
                {STATES.map((s) => (
                  <option key={s} value={s}>{s === "ALL" ? "State: all" : s}</option>
                ))}
              </select>
            }
          />
        )}
        {selectedId && (
          <div style={{ marginTop: 10 }}>
            <ErrorBox error={detail.error} onRetry={() => void detail.reload()} />
            {detail.loading && !d ? (
              <Loading text="Loading job detail…" />
            ) : d ? (
              <>
                <div className="row">
                  <strong>Job {shortId(d.job_id, 16)}</strong>
                  <StateBadge state={d.state} />
                  <ProgressBar value={d.progress} state={d.state} />
                  {(d.state === "running" || d.state === "queued") && (
                    <button onClick={() => void cancel(d)}>Cancel job</button>
                  )}
                </div>
                <Kv
                  items={[
                    ["Type / target", `${d.job_type} · ${d.target}`],
                    ["Window", d.window || "—"],
                    ["Created / updated", `${fmtTs(d.created_at)} / ${fmtTs(d.updated_at)}`],
                  ]}
                />
                {d.error && (
                  <>
                    <h3 style={{ marginTop: 8 }}>Error</h3>
                    <div className="error-box">{d.error}</div>
                  </>
                )}
                <h3 style={{ marginTop: 8 }}>Result</h3>
                {d.result === null || d.result === undefined ? (
                  <Empty text={d.state === "done" ? "Job finished with no result payload." : "No result yet."} />
                ) : (
                  <JsonView value={d.result} maxHeight={300} />
                )}
              </>
            ) : null}
          </div>
        )}
      </Card>

      <Card
        title="Schedules"
        sub="persisted on the server; live-applied when possible"
        style={{ marginTop: 10 }}
      >
        <ErrorBox error={schedules.error} onRetry={() => void schedules.reload()} />
        {schedules.loading && !schedules.data ? (
          <Loading />
        ) : (schedules.data ?? []).length === 0 && !schedules.error ? (
          <Empty text="No schedules configured." />
        ) : (
          <div className="table-wrap" style={{ maxHeight: 360 }}>
            <table>
              <thead>
                <tr>
                  <th>Schedule</th><th>Job type</th><th>Target</th><th>Cron</th>
                  <th>Enabled</th><th>Last run</th><th>Next run</th><th></th>
                </tr>
              </thead>
              <tbody>
                {(schedules.data ?? []).map((s) => {
                  const draft = cronDraft[s.schedule_id] ?? s.cron_expr;
                  const dirty = draft !== s.cron_expr;
                  return (
                    <tr key={s.schedule_id}>
                      <td>{s.schedule_id}</td>
                      <td>{s.job_type}</td>
                      <td>{s.target}</td>
                      <td>
                        <input
                          value={draft}
                          onChange={(e) => setCronDraft((dr) => ({ ...dr, [s.schedule_id]: e.target.value }))}
                          style={{ width: 150, fontFamily: "ui-monospace, monospace" }}
                          aria-label={`cron for ${s.schedule_id}`}
                        />
                      </td>
                      <td>
                        <label>
                          <input
                            type="checkbox"
                            checked={s.enabled}
                            disabled={schedBusy === s.schedule_id}
                            onChange={(e) => void updateSchedule(s, { enabled: e.target.checked })}
                          />
                          {s.enabled ? "on" : "off"}
                        </label>
                      </td>
                      <td>{fmtTs(s.last_run_at)}</td>
                      <td>{fmtTs(s.next_run_at)}</td>
                      <td>
                        <button
                          disabled={!dirty || schedBusy === s.schedule_id}
                          onClick={() => void updateSchedule(s, { cron_expr: draft })}
                        >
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
        <p className="muted">
          Changes are persisted immediately and live-applied to the scheduler
          when possible; otherwise they take effect on the next server start.
        </p>
      </Card>
    </div>
  );
}
