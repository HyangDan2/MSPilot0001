// Job operations charts. Only recorded timestamps are drawn: a bar spans
// created_at (submission) → updated_at of a job in a terminal state (its
// last write = completion). Queued/running jobs have no known end, so they
// are drawn as a submission marker only; nothing is extrapolated.
import { C, PALETTE, axisCommon } from "../core/theme";
import { kstAxisLabel, kstDateTime } from "../core/time";

export interface JobLike {
  job_id: string;
  job_type: string;
  state: string;
  created_at?: string | null;
  updated_at?: string | null;
  progress?: number;
}

export const STATE_COLORS: Record<string, string> = {
  done: "#16a34a",
  failed: "#dc2626",
  cancelled: "#64748b",
  running: "#2563eb",
  queued: "#d97706",
};
const TERMINAL = new Set(["done", "failed", "cancelled"]);

export function jobTimelineOption(jobs: JobLike[]) {
  const types = [...new Set(jobs.map((j) => j.job_type))].sort();
  const bars: any[] = [];
  const marks: any[] = [];
  for (const j of jobs) {
    const s = Date.parse(j.created_at ?? "");
    if (!Number.isFinite(s)) continue;
    const y = types.indexOf(j.job_type);
    const e = Date.parse(j.updated_at ?? "");
    if (TERMINAL.has(j.state) && Number.isFinite(e) && e >= s) bars.push({ value: [y, s, e, j.job_id], j, itemStyle: { color: STATE_COLORS[j.state] ?? C.neutral } });
    else marks.push({ value: [s, y], j, itemStyle: { color: STATE_COLORS[j.state] ?? C.neutral } });
  }
  const tip = (p: any) => {
    const j: JobLike = p.data.j;
    const end = TERMINAL.has(j.state) ? `<br/>finished ${kstDateTime(j.updated_at ?? "")} (${((Date.parse(j.updated_at ?? "") - Date.parse(j.created_at ?? "")) / 1000).toFixed(1)} s incl. queue)` : `<br/>${j.state} · ${j.progress ?? 0}% · end not known yet`;
    return `${j.job_type} · ${j.state}<br/>submitted ${kstDateTime(j.created_at ?? "")}${end}`;
  };
  return {
    tooltip: { formatter: tip },
    grid: { left: 120, right: 16, top: 10, bottom: 44 },
    dataZoom: [{ type: "inside", xAxisIndex: 0, filterMode: "weakFilter" }, { type: "slider", xAxisIndex: 0, height: 14, bottom: 6, filterMode: "weakFilter" }],
    xAxis: { type: "time", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => kstAxisLabel(v) } },
    yAxis: { type: "category", data: types, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10 } },
    series: [
      {
        name: "finished",
        type: "custom",
        encode: { x: [1, 2], y: 0 },
        renderItem: (_params: any, api: any) => {
          const y = api.value(0);
          const a = api.coord([api.value(1), y]);
          const b = api.coord([api.value(2), y]);
          const h = api.size([0, 1])[1] * 0.5;
          return { type: "rect", shape: { x: a[0], y: a[1] - h / 2, width: Math.max(3, b[0] - a[0]), height: h }, style: api.style() };
        },
        data: bars,
      },
      { name: "queued / running (submitted)", type: "scatter", symbol: "diamond", symbolSize: 10, data: marks },
    ],
  };
}

export function stateDistributionOption(counts: Record<string, number>) {
  const states = ["queued", "running", "done", "failed", "cancelled"];
  return {
    tooltip: { trigger: "item" },
    legend: { bottom: 0, textStyle: { fontSize: 10 } },
    series: [
      {
        type: "pie",
        radius: ["45%", "72%"],
        center: ["50%", "45%"],
        label: { fontSize: 10, formatter: "{b}: {c}" },
        data: states.filter((s) => counts[s]).map((s) => ({ name: s, value: counts[s], itemStyle: { color: STATE_COLORS[s] } })),
      },
    ],
  };
}

/** Recent durations (seconds, submit→finish) per job type as a scatter. */
export function durationOption(jobs: JobLike[]) {
  const types = [...new Set(jobs.map((j) => j.job_type))].sort();
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "item", formatter: (p: any) => `${p.seriesName}<br/>${kstDateTime(new Date(p.value[0]).toISOString())}<br/>${p.value[1].toFixed(1)} s` },
    grid: { left: 52, right: 16, top: 28, bottom: 28 },
    xAxis: { type: "time", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => kstAxisLabel(v) } },
    yAxis: { type: "value", name: "s", ...axisCommon(), nameTextStyle: { fontSize: 10, color: C.muted } },
    series: types.map((t, i) => ({
      name: t,
      type: "scatter",
      symbolSize: 8,
      itemStyle: { color: PALETTE[i % PALETTE.length] },
      data: jobs
        .filter((j) => j.job_type === t && TERMINAL.has(j.state))
        .map((j) => [Date.parse(j.updated_at ?? ""), (Date.parse(j.updated_at ?? "") - Date.parse(j.created_at ?? "")) / 1000])
        .filter((v) => Number.isFinite(v[0]) && Number.isFinite(v[1])),
    })),
  };
}

/** Schedules on a time axis: the server's last_run_at and next_run_at
 *  only (no cron expansion beyond what the scheduler reports). */
export function scheduleOption(schedules: { schedule_id: string; enabled: boolean; last_run_at?: string | null; next_run_at?: string | null; cron_expr: string }[]) {
  const ids = schedules.map((s) => s.schedule_id);
  const pts = (k: "last_run_at" | "next_run_at") =>
    schedules
      .map((s, y) => ({ value: [Date.parse(s[k] ?? ""), y], s }))
      .filter((p) => Number.isFinite(p.value[0]));
  return {
    legend: { top: 0, textStyle: { fontSize: 10 } },
    tooltip: { trigger: "item", formatter: (p: any) => `${p.data.s.schedule_id} (${p.data.s.enabled ? "enabled" : "disabled"})<br/>${p.seriesName}: ${kstDateTime(new Date(p.value[0]).toISOString())}<br/>cron ${p.data.s.cron_expr}` },
    grid: { left: 150, right: 24, top: 28, bottom: 28 },
    xAxis: { type: "time", ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10, formatter: (v: number) => kstAxisLabel(v) } },
    yAxis: { type: "category", data: ids, ...axisCommon(), axisLabel: { color: C.muted, fontSize: 10 } },
    series: [
      { name: "last run", type: "scatter", symbolSize: 10, itemStyle: { color: C.neutral }, data: pts("last_run_at") },
      { name: "next run", type: "scatter", symbol: "diamond", symbolSize: 12, itemStyle: { color: C.accent }, data: pts("next_run_at") },
    ],
  };
}
