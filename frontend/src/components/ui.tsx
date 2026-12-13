import type { ReactNode } from "react";
import type { Job } from "../api";

export function Card({
  title,
  sub,
  right,
  children,
  style,
}: {
  title?: string;
  sub?: string;
  right?: ReactNode;
  children: ReactNode;
  style?: React.CSSProperties;
}) {
  return (
    <div className="card" style={style}>
      {(title || right) && (
        <div className="row card-head">
          {title && (
            <h3>
              {title}
              {sub && <span className="sub">{sub}</span>}
            </h3>
          )}
          <span className="spacer" />
          {right}
        </div>
      )}
      {children}
    </div>
  );
}

export function Loading({ text = "Loading…" }: { text?: string }) {
  return <p className="muted empty">{text}</p>;
}

export function Empty({ text }: { text: string }) {
  return <p className="muted empty">{text}</p>;
}

export function ErrorBox({
  error,
  onRetry,
}: {
  error: string;
  onRetry?: () => void;
}) {
  if (!error) return null;
  return (
    <div className="error-box">
      <span className="err">{error}</span>
      {onRetry && (
        <button onClick={onRetry} style={{ marginLeft: 8 }}>
          Retry
        </button>
      )}
    </div>
  );
}

/** Mock = amber, Live = green. Always paired with the provider name. */
export function KindBadge({ kind, provider }: { kind?: string | null; provider?: string }) {
  if (!kind) return <span className="badge gray">—</span>;
  return (
    <span className={`badge ${kind === "live" ? "live" : "mock"}`}>
      {kind === "live" ? "Live" : "Mock"}
      {provider ? ` · ${provider}` : ""}
    </span>
  );
}

export function StateBadge({ state }: { state?: string | null }) {
  const s = String(state ?? "—");
  const cls =
    s === "done" || s === "ok" || s === "active" || s === "filled"
      ? "ok"
      : s === "failed" || s === "error" || s === "down" || s === "rejected"
        ? "bad"
        : s === "running" || s === "queued" || s === "pending"
          ? "warn"
          : "gray";
  return <span className={`badge ${cls}`}>{s}</span>;
}

export function ProgressBar({ value, state }: { value: number; state?: string }) {
  const pct = Math.max(0, Math.min(100, value || 0));
  return (
    <span className="progress-cell">
      <span className="progress">
        <span
          className={state === "failed" ? "fill bad" : state === "done" ? "fill ok" : "fill"}
          style={{ width: `${pct}%` }}
        />
      </span>
      <span className="muted">{pct}%</span>
    </span>
  );
}

/** Live job progress line used by every job-submitting screen. */
export function JobStatus({ job }: { job: Job | null }) {
  if (!job) return null;
  return (
    <div className="row job-status">
      <StateBadge state={job.state} />
      <span>
        {job.job_type} · {job.target}
        {job.window ? ` · ${job.window}` : ""}
      </span>
      <ProgressBar value={job.progress} state={job.state} />
      {job.error && <span className="err">{job.error}</span>}
    </div>
  );
}

export function JsonView({ value, maxHeight = 260 }: { value: unknown; maxHeight?: number }) {
  if (value === null || value === undefined) return <Empty text="—" />;
  let text: string;
  try {
    text = JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  if (text.length > 20000) text = `${text.slice(0, 20000)}\n… (truncated)`;
  return (
    <pre className="json" style={{ maxHeight }}>
      {text}
    </pre>
  );
}

/** Definition list from [label, value] pairs. */
export function Kv({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {items.map(([k, v], i) => (
        <div key={`${k}-${i}`} style={{ display: "contents" }}>
          <dt>{k}</dt>
          <dd>{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}
