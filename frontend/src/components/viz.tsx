// Shared building blocks for the chart-first pages.
import { useEffect, useState, type ReactNode } from "react";
import { api, type Instrument } from "../api";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { getConvention, type Convention } from "../visualization/core/theme";

export function Kpi({ label, value, sub, tone, testId }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "up" | "down" | ""; testId?: string }) {
  return (
    <div className="kpi" data-testid={testId}>
      <div className="k" title={label}>{label}</div>
      <div className={`v ${tone ?? ""}`}>{value}</div>
      {sub !== undefined && <div className="s">{sub}</div>}
    </div>
  );
}

export function useConvention(): Convention {
  const [c, setC] = useState<Convention>(getConvention());
  useEffect(() => {
    const on = () => setC(getConvention());
    window.addEventListener("msp:convention", on);
    return () => window.removeEventListener("msp:convention", on);
  }, []);
  return c;
}

export function useInstruments() {
  return useQuery<Instrument[]>("instruments", (s) => api.instruments(s), { refreshOn: ["collection.completed"] });
}

export function instrumentName(list: Instrument[] | null, id: string) {
  return list?.find((i) => i.instrument_id === id)?.name ?? id;
}

export function Seg<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label?: string }) {
  return (
    <span className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} className={o.value === value ? "on" : ""} aria-pressed={o.value === value} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </span>
  );
}

export const INTERVAL_OPTIONS = [
  { value: "1m", label: "1m" },
  { value: "5m", label: "5m" },
  { value: "1d", label: "1d" },
  { value: "1w", label: "1w" },
];

/** Shared selection bar: instrument + interval (+ optional extras). */
export function WorkspaceBar({ intervals = ["1m", "5m", "1d", "1w"], children, showInstrument = true }: { intervals?: string[]; children?: ReactNode; showInstrument?: boolean }) {
  const { sel, set } = useWorkspace();
  const inst = useInstruments();
  return (
    <div className="wsbar" data-testid="workspace-bar">
      {showInstrument && (
        <>
          <span className="lbl">Instrument</span>
          <select data-testid="ws-instrument" value={sel.instrument} onChange={(e) => set({ instrument: e.target.value })}>
            {!inst.data?.some((i) => i.instrument_id === sel.instrument) && <option value={sel.instrument}>{sel.instrument}</option>}
            {(inst.data ?? []).map((i) => (
              <option key={i.instrument_id} value={i.instrument_id}>
                {i.instrument_id} {i.name}
              </option>
            ))}
          </select>
        </>
      )}
      <span className="lbl">Interval</span>
      <Seg label="interval" value={sel.interval} options={INTERVAL_OPTIONS.filter((o) => intervals.includes(o.value))} onChange={(v) => set({ interval: v })} />
      {children}
    </div>
  );
}

export function DetailDrawer({ title, onClose, children }: { title: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const on = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [onClose]);
  return (
    <>
      <div className="drawer-overlay" onClick={onClose} />
      <aside className="drawer-panel" role="dialog" aria-label={typeof title === "string" ? title : "details"}>
        <div className="dp-head">
          <h3>{title}</h3>
          <button onClick={onClose} aria-label="Close">✕</button>
        </div>
        {children}
      </aside>
    </>
  );
}

export function Diagnostics({ title = "Diagnostics", children }: { title?: string; children: ReactNode }) {
  return (
    <details className="diag">
      <summary>{title}</summary>
      {children}
    </details>
  );
}
