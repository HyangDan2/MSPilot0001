import { useState, type ReactNode } from "react";
import { KindBadge } from "../../components/ui";

export interface ChartFrameProps {
  title: string;
  /** Unit of the main value axis, always shown (never ambiguous). */
  unit?: string;
  /** Data provenance: provider kind, dataset, sample size, period. */
  kind?: "mock" | "live" | string | null;
  source?: ReactNode;
  loading?: boolean;
  error?: string;
  /** Explicit empty-state message (no data is never shown as zero). */
  empty?: string | null;
  actions?: ReactNode;
  /** Optional numeric table behind the chart (collapsed by default). */
  table?: ReactNode;
  /** Long notes / methodology, collapsed by default. */
  notes?: ReactNode;
  children: ReactNode;
  className?: string;
  testId?: string;
}

/** Common chart chrome: title + unit + provenance + loading/empty/error. */
export function ChartFrame(p: ChartFrameProps) {
  const [showTable, setShowTable] = useState(false);
  const [showNotes, setShowNotes] = useState(false);
  const state = p.error ? "error" : p.loading ? "loading" : p.empty ? "empty" : "ready";
  return (
    <section className={`chart-frame ${p.className ?? ""}`} data-state={state} data-testid={p.testId}>
      <header className="cf-head">
        <h3>
          {p.title}
          {p.unit && <span className="cf-unit">{p.unit}</span>}
        </h3>
        <div className="cf-meta">
          {p.kind && <KindBadge kind={p.kind} />}
          {p.source && <span className="cf-source">{p.source}</span>}
          {p.notes && (
            <button className="link" onClick={() => setShowNotes((v) => !v)} aria-expanded={showNotes}>
              Definition
            </button>
          )}
          {p.table && (
            <button className="link" onClick={() => setShowTable((v) => !v)} aria-expanded={showTable}>
              {showTable ? "Hide table" : "Table"}
            </button>
          )}
          {p.actions}
        </div>
      </header>
      {showNotes && p.notes && <div className="cf-notes">{p.notes}</div>}
      <div className="cf-body">
        {p.error ? (
          <div className="cf-state error">{p.error}</div>
        ) : p.empty && !p.loading ? (
          <div className="cf-state empty">{p.empty}</div>
        ) : (
          <>
            {p.loading && <div className="cf-loading" aria-live="polite">Loading…</div>}
            {p.children}
          </>
        )}
      </div>
      {showTable && p.table && <div className="cf-table">{p.table}</div>}
    </section>
  );
}
