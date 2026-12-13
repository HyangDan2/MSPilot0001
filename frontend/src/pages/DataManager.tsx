import { useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { useLoad, useSseEvent } from "../hooks";
import { errText, fmtDate, fmtInt, fmtTs, shortId, todayKst } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, JobStatus, JsonView, KindBadge, Loading, StateBadge } from "../components/ui";

const INTERVALS = ["1m", "5m", "1d", "1w"];

/** Data Manager: providers, coverage, datasets (+verify), quality
 *  issues, and every collection action as a real job submission. */
export function DataManager() {
  const { navigate, settings } = useApp();
  const providers = useLoad(() => api.providers());
  const coverage = useLoad(() => api.coverage());
  const datasets = useLoad(() => api.datasets());
  const issues = useLoad(() => api.qualityIssues());

  const [provider, setProvider] = useState("");
  const activeProvider = provider || settings?.active_provider || "mock";
  const [day, setDay] = useState(todayKst());
  const [start, setStart] = useState("2026-09-01");
  const [end, setEnd] = useState(todayKst());
  const [intervals, setIntervals] = useState<string[]>(["1d"]);
  const [snapshotId, setSnapshotId] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [covInterval, setCovInterval] = useState("ALL");
  const [busy, setBusy] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [jobResult, setJobResult] = useState<any>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [verify, setVerify] = useState<Record<string, string>>({});

  const refreshLists = async () => {
    await Promise.all([coverage.reload(), datasets.reload(), issues.reload(), providers.reload()]);
  };
  useSseEvent((type) => {
    if (type === "job.completed" || type === "market.data.received") void refreshLists();
  });

  const submit = async (label: string, fn: () => Promise<Job>) => {
    setBusy(label);
    setErr("");
    setMsg("");
    setJobResult(null);
    try {
      const done = await runJob(fn, setJob, 600000);
      setJobResult(done.result);
      setMsg(`${label} done.`);
      await refreshLists();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };

  const toggleInterval = (iv: string, on: boolean) =>
    setIntervals((s) => (on ? [...s, iv] : s.filter((x) => x !== iv)));

  const doVerify = async (datasetId: string) => {
    setVerify((v) => ({ ...v, [datasetId]: "verifying…" }));
    try {
      const r = await api.verifyDataset(datasetId);
      setVerify((v) => ({ ...v, [datasetId]: r.sha256_ok ? "✓ SHA-256 OK" : "✗ SHA-256 MISMATCH" }));
    } catch (e) {
      setVerify((v) => ({ ...v, [datasetId]: `error: ${errText(e)}` }));
    }
  };

  const covRows = (coverage.data ?? []).filter(
    (c: any) => covInterval === "ALL" || c.interval === covInterval,
  );
  const covColumns: Column<any>[] = useMemo(
    () => [
      { key: "instrument_id", label: "Instrument", value: (c) => c.instrument_id },
      { key: "interval", label: "Interval", value: (c) => c.interval },
      { key: "provider", label: "Provider", value: (c) => c.provider },
      { key: "dataset_id", label: "Dataset", value: (c) => c.dataset_id },
      { key: "bars", label: "Bars", num: true, value: (c) => c.bars, render: (c) => fmtInt(c.bars) },
      { key: "first_bar", label: "First bar", value: (c) => c.first_bar, render: (c) => fmtTs(c.first_bar) },
      { key: "last_bar", label: "Last bar", value: (c) => c.last_bar, render: (c) => fmtTs(c.last_bar) },
    ],
    [],
  );

  const issueColumns: Column<any>[] = useMemo(
    () => [
      { key: "target", label: "Target", value: (q) => q.target },
      { key: "check_code", label: "Check", value: (q) => q.check_code },
      { key: "severity", label: "Severity", value: (q) => q.severity, render: (q) => <StateBadge state={q.severity} /> },
      { key: "handling", label: "Handling", value: (q) => q.handling },
      { key: "detail", label: "Detail", value: (q) => q.detail, render: (q) => <span className="wrap">{q.detail ?? "—"}</span> },
      { key: "created_at", label: "Created", value: (q) => q.created_at, render: (q) => fmtTs(q.created_at) },
    ],
    [],
  );

  const providerNames = (providers.data ?? []).map((p: any) => p.provider);
  const intervalPicker = (
    <span className="row" style={{ gap: 6 }}>
      {INTERVALS.map((iv) => (
        <label key={iv}>
          <input
            type="checkbox"
            checked={intervals.includes(iv)}
            onChange={(e) => toggleInterval(iv, e.target.checked)}
          />
          {iv}
        </label>
      ))}
    </span>
  );

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Data Manager</strong>
        <KindBadge kind={settings?.data_kind} provider={settings?.active_provider} />
        <span className="muted">
          Every action submits a real job; progress streams via SSE and the
          Job Manager.
        </span>
        <span className="spacer" />
        <button onClick={() => navigate("jobs")}>Job Manager →</button>
        <button onClick={() => void refreshLists()}>Refresh</button>
      </div>

      <div className="grid c2">
        <Card title="Providers" sub="capability matrix + health · configure in Settings">
          <ErrorBox error={providers.error} onRetry={() => void providers.reload()} />
          {providers.loading && !providers.data ? (
            <Loading />
          ) : (providers.data ?? []).length === 0 ? (
            !providers.error && <Empty text="No providers reported." />
          ) : (
            <div className="table-wrap" style={{ maxHeight: 260 }}>
              <table>
                <thead>
                  <tr><th>Provider</th><th>Data</th><th>Configured</th><th>Health</th><th className="num">Capabilities</th><th>Live verified</th></tr>
                </thead>
                <tbody>
                  {(providers.data ?? []).map((p: any) => (
                    <tr key={p.provider}>
                      <td>{p.provider}{p.version ? <span className="muted"> v{p.version}</span> : ""}</td>
                      <td><KindBadge kind={p.data_kind} /></td>
                      <td>{p.configured ? "yes" : "no"}</td>
                      <td><StateBadge state={p.health?.state ?? (p.configured ? "configured" : "not configured")} /></td>
                      <td className="num">
                        {(p.capabilities ?? []).filter((c: any) => c.supported).length}/{(p.capabilities ?? []).length}
                      </td>
                      <td>{p.live_verified ? "yes" : "no (UNVERIFIED)"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="row" style={{ marginTop: 8 }}>
            <button onClick={() => navigate("settings")}>Provider settings →</button>
          </div>
        </Card>

        <Card title="Collection actions" sub={`provider: ${activeProvider}`}>
          <div className="row">
            <label>
              Provider{" "}
              <select value={activeProvider} onChange={(e) => setProvider(e.target.value)}>
                {(providerNames.length ? providerNames : ["mock", "kis", "kiwoom", "krx", "dart"]).map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
            </label>
            {intervalPicker}
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
            <button className="primary" disabled={busy !== ""} onClick={() => void submit("Collect day", () => api.collect(day, activeProvider))}>
              {busy === "Collect day" ? "Collecting…" : "Collect day"}
            </button>
            <button disabled={busy !== "" || intervals.length === 0} onClick={() => void submit("Incremental", () => api.incremental({ provider: activeProvider, intervals }))}>
              Incremental
            </button>
            <button disabled={busy !== ""} onClick={() => void submit("Collect master", () => api.collectMaster(activeProvider))}>
              Collect master
            </button>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
            <span>→</span>
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
            <button disabled={busy !== "" || intervals.length === 0} onClick={() => void submit("Backfill", () => api.backfill({ provider: activeProvider, start, end, intervals }))}>
              Backfill
            </button>
            <button disabled={busy !== ""} onClick={() => void submit("Collect aux", () => api.collectAux({ provider: activeProvider, start, end }))}>
              Collect aux (flow/financials/disclosures)
            </button>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <input
              placeholder="dataset_id for snapshot"
              value={snapshotId}
              onChange={(e) => setSnapshotId(e.target.value)}
              style={{ width: 210 }}
            />
            <button disabled={busy !== "" || !snapshotId} onClick={() => void submit("Snapshot", () => api.snapshot(snapshotId, activeProvider))}>
              Snapshot dataset
            </button>
            <label>
              <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
              retention dry-run
            </label>
            <button
              disabled={busy !== ""}
              onClick={() => {
                if (!dryRun && !window.confirm("Retention with dry-run OFF deletes expired intraday bars. Continue?")) return;
                void submit("Retention", () => api.retention(dryRun));
              }}
            >
              Run retention
            </button>
          </div>
          <JobStatus job={job} />
          {msg && <div className="ok-box">{msg}</div>}
          <ErrorBox error={err} />
          {jobResult !== null && <JsonView value={jobResult} maxHeight={180} />}
        </Card>
      </div>

      <Card title="Collection coverage" style={{ marginTop: 10 }}>
        <ErrorBox error={coverage.error} onRetry={() => void coverage.reload()} />
        {coverage.loading && !coverage.data ? (
          <Loading />
        ) : (coverage.data ?? []).length === 0 && !coverage.error ? (
          <Empty text="No bars collected yet — run Collect day above." />
        ) : (
          <DataTable
            rows={covRows}
            columns={covColumns}
            rowKey={(c) => `${c.instrument_id}-${c.interval}-${c.provider}-${c.dataset_id}`}
            searchPlaceholder="Search instrument / dataset…"
            maxHeight={380}
            emptyText="No coverage rows match."
            filters={
              <select value={covInterval} onChange={(e) => setCovInterval(e.target.value)}>
                <option value="ALL">Interval: all</option>
                {INTERVALS.map((iv) => (
                  <option key={iv} value={iv}>{iv}</option>
                ))}
              </select>
            }
          />
        )}
      </Card>

      <div className="grid c2" style={{ marginTop: 10 }}>
        <Card title="Datasets" sub="immutable snapshots with SHA-256">
          <ErrorBox error={datasets.error} onRetry={() => void datasets.reload()} />
          {datasets.loading && !datasets.data ? (
            <Loading />
          ) : (datasets.data ?? []).length === 0 && !datasets.error ? (
            <Empty text="No dataset snapshots yet — snapshot one above." />
          ) : (
            <div className="table-wrap" style={{ maxHeight: 340 }}>
              <table>
                <thead>
                  <tr><th>ID</th><th>Kind</th><th className="num">Rows</th><th>SHA-256</th><th>Created</th><th></th></tr>
                </thead>
                <tbody>
                  {(datasets.data ?? []).map((d: any) => (
                    <tr key={d.dataset_id}>
                      <td title={d.dataset_id}>{shortId(d.dataset_id, 28)}</td>
                      <td>{d.kind ?? "—"}</td>
                      <td className="num">{fmtInt(d.row_count)}</td>
                      <td title={d.sha256 ?? ""}>{d.sha256 ? `${String(d.sha256).slice(0, 12)}…` : "—"}</td>
                      <td>{fmtDate(d.created_at)}</td>
                      <td>
                        <button onClick={() => void doVerify(d.dataset_id)}>Verify</button>{" "}
                        <span className="muted">{verify[d.dataset_id] ?? ""}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="Quality issues">
          <ErrorBox error={issues.error} onRetry={() => void issues.reload()} />
          {issues.loading && !issues.data ? (
            <Loading />
          ) : (issues.data ?? []).length === 0 && !issues.error ? (
            <Empty text="No quality issues recorded." />
          ) : (
            <DataTable
              rows={issues.data ?? []}
              columns={issueColumns}
              rowKey={(q) => String(q.issue_id ?? `${q.target}-${q.check_code}-${q.created_at}`)}
              searchPlaceholder="Search target / check…"
              maxHeight={340}
              emptyText="No issues match."
            />
          )}
        </Card>
      </div>
    </div>
  );
}
