import { useMemo, useState } from "react";
import { api, runJob, type Job } from "../api";
import { useApp } from "../context";
import { errText, fmtDate, fmtInt, fmtTs, shortId, todayKst } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { ErrorBox, JobStatus, JsonView, KindBadge, StateBadge } from "../components/ui";
import { DetailDrawer, Diagnostics, Kpi, Seg } from "../components/viz";
import { useQuery } from "../state/query";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { categoryBarOption, gridHeatmapOption } from "../visualization/statistical/stats";

const INTERVALS = ["1m", "5m", "1d", "1w"];
const COLLECTION_JOBS = new Set(["collection", "backfill", "incremental", "collect_master", "collect_aux", "snapshot", "retention"]);
const REFRESH = ["job.completed", "market.data.received"];

/** Data Manager: provider health + capabilities, coverage, stored-bar
 *  inventory, datasets (+verify), quality issues, collection durations,
 *  and every collection action as a real job submission. No completeness
 *  percentage is shown: that needs an exchange calendar of expected
 *  trading days, which this system does not hold. */
export function DataManager() {
  const { navigate, settings } = useApp();
  const providers = useQuery("dm-providers", () => api.providers(), { refreshOn: REFRESH });
  const coverage = useQuery("dm-coverage", () => api.coverage(), { refreshOn: REFRESH });
  const datasets = useQuery("dm-datasets", () => api.datasets(), { refreshOn: REFRESH });
  const issues = useQuery("dm-issues", () => api.qualityIssues(), { refreshOn: REFRESH });
  const jobs = useQuery("dm-jobs", () => api.jobs(200), { refreshOn: REFRESH });
  const [provider, setProvider] = useState("");
  const activeProvider = provider || settings?.active_provider || "mock";
  const [hmInterval, setHmInterval] = useState("1d");
  const counts = useQuery(`dm-counts:${activeProvider}:${hmInterval}`, (s) => api.dailyCounts(hmInterval, 40, s, activeProvider), { refreshOn: REFRESH });
  const [drawer, setDrawer] = useState(false);

  const provs: any[] = providers.data ?? [];
  const prov = provs.find((p) => p.provider === activeProvider);
  const capNames: string[] = useMemo(() => [...new Set(provs.flatMap((p) => (p.capabilities ?? []).map((c: any) => c.capability)))], [provs]);
  const intervalSupported = (iv: string) => {
    if (!prov) return null;
    return (prov.capabilities ?? []).some((c: any) => c.supported && (c.intervals ?? []).includes(iv));
  };

  // ---------- derived (counting only) ----------
  const covAll: any[] = coverage.data ?? [];
  const cov = covAll.filter((c) => c.provider === activeProvider);
  const perInst = useMemo(() => {
    const m = new Map<string, Record<string, number>>();
    for (const c of cov) {
      const r = m.get(c.instrument_id) ?? {};
      r[c.interval] = (r[c.interval] ?? 0) + Number(c.bars ?? 0);
      m.set(c.instrument_id, r);
    }
    return m;
  }, [cov]);
  const instIds = [...perInst.keys()].sort();
  const ivPresent = INTERVALS.filter((iv) => cov.some((c) => c.interval === iv));
  const totalBars = cov.reduce((s, c) => s + Number(c.bars ?? 0), 0);
  const lastBar = cov.reduce<string | null>((m, c) => (c.last_bar && (!m || c.last_bar > m) ? c.last_bar : m), null);

  const capOpt = useMemo(() => {
    if (!provs.length || !capNames.length) return null;
    const ys = provs.map((p) => `${p.provider} (${p.health?.state ?? "?"})`);
    const cells: [number, number, number | null][] = [];
    provs.forEach((p, yi) =>
      capNames.forEach((cap, xi) => {
        const c = (p.capabilities ?? []).find((x: any) => x.capability === cap);
        cells.push([xi, yi, c ? (c.supported ? 2 : 1) : 0]);
      }),
    );
    return gridHeatmapOption(capNames, ys, cells, { min: 0, max: 2, colors: ["#e5e7eb", "#fca5a5", "#86efac"], fmt: (v) => (v === 2 ? "supported" : v === 1 ? "unsupported" : "not reported"), visual: false });
  }, [provs, capNames]);

  const covOpt = useMemo(
    () =>
      instIds.length
        ? categoryBarOption(
            instIds,
            ivPresent.map((iv) => ({ name: iv, data: instIds.map((id) => perInst.get(id)?.[iv] ?? null), stack: "bars" })),
            { unit: "bars", fmt: (v) => fmtInt(v), rotate: instIds.length > 10 ? 45 : 0 },
          )
        : null,
    [instIds, ivPresent, perInst],
  );

  const hm = counts.data;
  const hmOpt = useMemo(() => {
    if (!hm?.dates?.length) return null;
    const xi = new Map<string, number>(hm.dates.map((d: string, i: number) => [d, i]));
    const yi = new Map<string, number>(hm.instruments.map((d: string, i: number) => [d, i]));
    const max = Math.max(1, ...hm.counts.map((c: any) => c[2]));
    // Only cells with a stored bar are drawn; an absent cell = no stored bar.
    const cells: [number, number, number | null][] = hm.counts.map((c: any) => [xi.get(c[0])!, yi.get(c[1])!, c[2]]);
    return gridHeatmapOption(
      hm.dates.map((d: string) => d.slice(5)),
      hm.instruments,
      cells,
      { min: 0, max, colors: ["#dbeafe", "#1e40af"], fmt: (v) => `${fmtInt(v)} bars` },
    );
  }, [hm]);

  const dsList: any[] = datasets.data ?? [];
  const dsOpt = useMemo(
    () => (dsList.length ? categoryBarOption(dsList.map((d) => shortId(d.dataset_id, 22)), [{ name: "rows", data: dsList.map((d) => d.row_count ?? null) }], { unit: "rows", fmt: (v) => fmtInt(v), rotate: dsList.length > 4 ? 30 : 0 }) : null),
    [dsList],
  );

  const iss: any[] = issues.data ?? [];
  const sevs = [...new Set(iss.map((q) => String(q.severity ?? "unknown")))].sort();
  const checks = [...new Set(iss.map((q) => String(q.check_code ?? "unknown")))].sort();
  const qOpt = iss.length
    ? categoryBarOption(
        checks,
        sevs.map((s) => ({ name: s, data: checks.map((c) => iss.filter((q) => String(q.check_code ?? "unknown") === c && String(q.severity ?? "unknown") === s).length || null), stack: "sev" })),
        { unit: "issues", rotate: checks.length > 6 ? 30 : 0 },
      )
    : null;

  // Submission → completion of finished collection jobs (includes queue wait).
  const doneJobs = (jobs.data ?? []).filter((j) => COLLECTION_JOBS.has(j.job_type) && ["done", "failed", "cancelled"].includes(j.state)).slice(0, 20).reverse();
  const durOpt = doneJobs.length
    ? categoryBarOption(
        doneJobs.map((j) => `${j.job_type} ${fmtTs(j.created_at).slice(5, 16)}`),
        [{ name: "seconds", data: doneJobs.map((j) => { const d = (Date.parse(j.updated_at ?? "") - Date.parse(j.created_at ?? "")) / 1000; return Number.isFinite(d) ? d : null; }) }],
        { unit: "s", fmt: (v) => v.toFixed(1), rotate: 35 },
      )
    : null;

  const sevCount = (s: string) => iss.filter((q) => q.severity === s).length;
  const okProviders = provs.filter((p) => p.health?.ok).length;
  const hmSupported = intervalSupported(hmInterval);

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

  return (
    <div className="page stack" data-testid="page-data">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Data Manager</strong>
        <KindBadge kind={prov?.data_kind ?? settings?.data_kind} provider={activeProvider} />
        <span className="lbl">Provider</span>
        <select value={activeProvider} onChange={(e) => setProvider(e.target.value)} aria-label="provider">
          {(provs.length ? provs.map((p) => p.provider) : [activeProvider]).map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
        <span className="spacer" />
        <button className="primary" onClick={() => setDrawer(true)} data-testid="data-actions-open">
          Collect / maintain
        </button>
        <button onClick={() => navigate("jobs")}>Job Manager →</button>
        <button onClick={() => navigate("settings")}>Provider settings →</button>
      </div>

      <div className="kpis" data-testid="data-kpis">
        <Kpi label="Providers healthy" value={`${okProviders}/${provs.length || "—"}`} sub={`${provs.filter((p) => p.configured).length} configured`} />
        <Kpi label={`Stored bars · ${activeProvider}`} value={fmtInt(totalBars)} sub={ivPresent.length ? ivPresent.join(" · ") : "none"} />
        <Kpi label="Instruments covered" value={fmtInt(instIds.length)} sub={lastBar ? `last bar ${fmtTs(lastBar)}` : ""} />
        <Kpi label="Datasets" value={fmtInt(dsList.length)} sub={`${fmtInt(dsList.reduce((s, d) => s + (d.row_count ?? 0), 0))} rows`} />
        <Kpi label="Quality issues" value={fmtInt(iss.length)} sub={iss.length ? `error ${sevCount("error")} · warn ${sevCount("warning")}` : "none recorded"} />
        <Kpi label="Completeness" value="—" sub="needs an exchange calendar; not computed" />
      </div>

      <div className="grid c2">
        <ChartFrame title="Provider capabilities & health" unit="green supported · red unsupported · grey not reported" source="/providers (capabilities, health)" loading={providers.loading} error={providers.error} empty={providers.data && !provs.length ? "No providers reported." : null} testId="chart-data-providers">
          <EChart option={capOpt} identity={`cap|${providers.dataKey}`} height={Math.max(180, provs.length * 34 + 70)} summary="provider capability matrix" testId="data-providers" />
        </ChartFrame>
        <ChartFrame title={`Coverage by instrument · ${activeProvider}`} unit="stored bars, stacked by interval" source="/coverage (sum over collection datasets)" loading={coverage.loading} error={coverage.error} empty={coverage.data && !cov.length ? "No bars stored for this provider. Use Collect / maintain." : null} testId="chart-data-coverage">
          <EChart option={covOpt} identity={`cov|${coverage.dataKey}|${activeProvider}`} height={260} summary="stored bars by instrument and interval" testId="data-coverage" />
        </ChartFrame>
      </div>

      <ChartFrame
        title={`Stored bars per instrument per day · ${hmInterval}`}
        unit="bars per day (latest revision) · last 40 days with any bar"
        kind={hm?.data_kind}
        source={hm ? `${hm.dates.length} days × ${hm.instruments.length} instruments` : ""}
        loading={counts.loading}
        error={counts.error}
        empty={
          hmSupported === false
            ? `${activeProvider} does not support ${hmInterval} bars (unsupported, not missing).`
            : hm && !hm.dates.length
              ? `No ${hmInterval} bars stored for ${activeProvider}.`
              : null
        }
        notes="An empty cell means no stored bar for that instrument and day. Without an exchange calendar it cannot tell a holiday, a halt or no trade from a collection gap, so no completeness % is shown."
        actions={<Seg label="heatmap interval" value={hmInterval} onChange={setHmInterval} options={INTERVALS.map((v) => ({ value: v, label: v }))} />}
        testId="chart-data-missing"
      >
        <EChart option={hmOpt} identity={`hm|${counts.dataKey}`} height={Math.max(220, (hm?.instruments?.length ?? 8) * 22 + 70)} summary="stored bar count heatmap" testId="data-missing" />
      </ChartFrame>

      <div className="grid c3">
        <ChartFrame title="Dataset size" unit="rows per immutable snapshot" loading={datasets.loading} error={datasets.error} empty={datasets.data && !dsList.length ? "No dataset snapshots yet." : null} testId="chart-data-datasets">
          <EChart option={dsOpt} identity={`ds|${datasets.dataKey}`} height={220} summary="dataset row counts" testId="data-datasets" />
        </ChartFrame>
        <ChartFrame title="Quality issues" unit="count by check, stacked by severity" loading={issues.loading} error={issues.error} empty={issues.data && !iss.length ? "No quality issues recorded." : null} testId="chart-data-quality">
          <EChart option={qOpt} identity={`q|${issues.dataKey}`} height={220} summary="quality issue distribution" testId="data-quality" />
        </ChartFrame>
        <ChartFrame title="Collection job durations" unit="seconds, submit → finish (includes queue wait)" loading={jobs.loading} error={jobs.error} empty={jobs.data && !doneJobs.length ? "No finished collection jobs yet." : null} notes="Rows per second is not shown: collection jobs do not report a row count." testId="chart-data-throughput">
          <EChart option={durOpt} identity={`dur|${jobs.dataKey}`} height={220} summary="collection job durations" testId="data-throughput" />
        </ChartFrame>
      </div>

      <DatasetsTable datasets={dsList} error={datasets.error} />

      <Diagnostics title={`Coverage rows (${covAll.length})`}>
        <DataTable rows={covAll} columns={covColumns} rowKey={(c) => `${c.instrument_id}-${c.interval}-${c.provider}-${c.dataset_id}`} searchPlaceholder="Search instrument / dataset…" maxHeight={380} emptyText="No coverage rows." />
      </Diagnostics>
      <Diagnostics title={`Quality issues (${iss.length})`}>
        <DataTable rows={iss} columns={issueColumns} rowKey={(q) => String(q.issue_id ?? `${q.target}-${q.check_code}-${q.created_at}`)} searchPlaceholder="Search target / check…" maxHeight={340} emptyText="No issues." />
      </Diagnostics>
      <Diagnostics title="Providers (raw)">
        <JsonView value={provs} maxHeight={300} />
      </Diagnostics>

      {drawer && (
        <DetailDrawer title={`Collect / maintain · ${activeProvider}`} onClose={() => setDrawer(false)}>
          <CollectionActions provider={activeProvider} onDone={() => (coverage.reload(), datasets.reload(), issues.reload(), jobs.reload(), counts.reload())} />
        </DetailDrawer>
      )}
    </div>
  );
}

function DatasetsTable({ datasets, error }: { datasets: any[]; error: string }) {
  const [verify, setVerify] = useState<Record<string, string>>({});
  const doVerify = async (id: string) => {
    setVerify((v) => ({ ...v, [id]: "verifying…" }));
    try {
      const r = await api.verifyDataset(id);
      setVerify((v) => ({ ...v, [id]: r.sha256_ok ? "✓ SHA-256 OK" : "✗ SHA-256 MISMATCH" }));
    } catch (e) {
      setVerify((v) => ({ ...v, [id]: `error: ${errText(e)}` }));
    }
  };
  const cols: Column<any>[] = [
    { key: "dataset_id", label: "Dataset", value: (d) => d.dataset_id, render: (d) => shortId(d.dataset_id, 30), title: (d) => d.dataset_id },
    { key: "kind", label: "Kind", value: (d) => d.kind ?? "—" },
    { key: "row_count", label: "Rows", num: true, value: (d) => d.row_count, render: (d) => fmtInt(d.row_count) },
    { key: "sha", label: "SHA-256", value: (d) => d.sha256, render: (d) => (d.sha256 ? `${String(d.sha256).slice(0, 12)}…` : "—"), title: (d) => d.sha256 ?? "" },
    { key: "created_at", label: "Created", value: (d) => d.created_at, render: (d) => fmtDate(d.created_at) },
    {
      key: "verify",
      label: "",
      sortable: false,
      value: () => "",
      render: (d) => (
        <span>
          <button onClick={() => void doVerify(d.dataset_id)}>Verify</button> <span className="muted">{verify[d.dataset_id] ?? ""}</span>
        </span>
      ),
    },
  ];
  return (
    <ChartFrame title="Datasets" unit="immutable snapshots with SHA-256" error={error} testId="data-datasets-table">
      <DataTable rows={datasets} columns={cols} rowKey={(d) => d.dataset_id} hideSearch maxHeight={260} emptyText="No dataset snapshots yet." />
    </ChartFrame>
  );
}

/** The collection actions (unchanged job contracts). */
function CollectionActions({ provider, onDone }: { provider: string; onDone: () => void }) {
  const [day, setDay] = useState(todayKst());
  const [start, setStart] = useState("2026-09-01");
  const [end, setEnd] = useState(todayKst());
  const [intervals, setIntervals] = useState<string[]>(["1d"]);
  const [snapshotId, setSnapshotId] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [busy, setBusy] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [jobResult, setJobResult] = useState<any>(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const submit = async (label: string, fn: () => Promise<Job>) => {
    setBusy(label);
    setErr("");
    setMsg("");
    setJobResult(null);
    try {
      const done = await runJob(fn, setJob, 600000);
      setJobResult(done.result);
      setMsg(`${label} done.`);
      onDone();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy("");
    }
  };
  return (
    <div className="stack">
      <div className="row">
        {INTERVALS.map((iv) => (
          <label key={iv}>
            <input type="checkbox" checked={intervals.includes(iv)} onChange={(e) => setIntervals((s) => (e.target.checked ? [...s, iv] : s.filter((x) => x !== iv)))} />
            {iv}
          </label>
        ))}
      </div>
      <div className="row">
        <input type="date" value={day} onChange={(e) => setDay(e.target.value)} aria-label="collection day" />
        <button className="primary" disabled={busy !== ""} onClick={() => void submit("Collect day", () => api.collect(day, provider))}>
          {busy === "Collect day" ? "Collecting…" : "Collect day"}
        </button>
        <button disabled={busy !== "" || !intervals.length} onClick={() => void submit("Incremental", () => api.incremental({ provider, intervals }))}>
          Incremental
        </button>
        <button disabled={busy !== ""} onClick={() => void submit("Collect master", () => api.collectMaster(provider))}>
          Collect master
        </button>
      </div>
      <div className="row">
        <input type="date" value={start} onChange={(e) => setStart(e.target.value)} aria-label="backfill start" />
        <span>→</span>
        <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} aria-label="backfill end" />
        <button disabled={busy !== "" || !intervals.length} onClick={() => void submit("Backfill", () => api.backfill({ provider, start, end, intervals }))}>
          Backfill
        </button>
        <button disabled={busy !== ""} onClick={() => void submit("Collect aux", () => api.collectAux({ provider, start, end }))}>
          Collect aux (flow/financials/disclosures)
        </button>
      </div>
      <div className="row">
        <input placeholder="dataset_id for snapshot" value={snapshotId} onChange={(e) => setSnapshotId(e.target.value)} style={{ width: 210 }} aria-label="snapshot dataset id" />
        <button disabled={busy !== "" || !snapshotId} onClick={() => void submit("Snapshot", () => api.snapshot(snapshotId, provider))}>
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
      <p className="muted">Every action submits a real job; progress streams via SSE and the Job Manager.</p>
      <JobStatus job={job} />
      {msg && <div className="ok-box">{msg}</div>}
      <ErrorBox error={err} />
      {jobResult !== null && (
        <Diagnostics title="Job result">
          <JsonView value={jobResult} maxHeight={220} />
        </Diagnostics>
      )}
    </div>
  );
}
