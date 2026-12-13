// Shared workspace selection (instrument, market, interval, date range,
// strategy, dataset). Persisted in the URL hash query and localStorage so
// a reload, a shared link, or a server restart restores the same view.
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

export interface Selection {
  instrument: string;
  market: string; // "" = all
  interval: string;
  from: string; // YYYY-MM-DD or ""
  to: string;
  strategy: string;
  dataset: string;
}

export const DEFAULT_SELECTION: Selection = {
  instrument: "005930",
  market: "",
  interval: "1d",
  from: "",
  to: "",
  strategy: "momentum",
  dataset: "",
};

const SHORT: Record<keyof Selection, string> = {
  instrument: "i",
  market: "m",
  interval: "iv",
  from: "from",
  to: "to",
  strategy: "s",
  dataset: "ds",
};

const STORE = "msp.workspace";
const INTERVALS = new Set(["1m", "5m", "1d", "1w"]);

export function parseHash(hash: string): { page: string; sel: Partial<Selection> } {
  const raw = hash.replace(/^#/, "");
  const [page, query = ""] = raw.split("?");
  const q = new URLSearchParams(query);
  const sel: Partial<Selection> = {};
  (Object.keys(SHORT) as (keyof Selection)[]).forEach((k) => {
    const v = q.get(SHORT[k]);
    if (v !== null) sel[k] = v;
  });
  if (sel.interval && !INTERVALS.has(sel.interval)) delete sel.interval;
  return { page, sel };
}

export function buildHash(page: string, sel: Selection): string {
  const q = new URLSearchParams();
  (Object.keys(SHORT) as (keyof Selection)[]).forEach((k) => {
    if (sel[k] && sel[k] !== DEFAULT_SELECTION[k]) q.set(SHORT[k], sel[k]);
  });
  const qs = q.toString();
  return `#${page}${qs ? `?${qs}` : ""}`;
}

function loadStored(): Partial<Selection> {
  try {
    return JSON.parse(localStorage.getItem(STORE) ?? "{}") ?? {};
  } catch {
    return {};
  }
}

export interface WorkspaceCtx {
  sel: Selection;
  set: (patch: Partial<Selection>) => void;
  /** Move to another screen carrying the selection (plus a patch). */
  go: (page: string, patch?: Partial<Selection>) => void;
}

export const WorkspaceContext = createContext<WorkspaceCtx>({
  sel: DEFAULT_SELECTION,
  set: () => {},
  go: () => {},
});

/** Selection state owned by the app shell; URL hash + localStorage sync. */
export function useWorkspaceState(page: string, onPage: (page: string) => void): WorkspaceCtx {
  const [sel, setSel] = useState<Selection>(() => ({
    ...DEFAULT_SELECTION,
    ...loadStored(),
    ...parseHash(window.location.hash).sel,
  }));

  useEffect(() => {
    try {
      localStorage.setItem(STORE, JSON.stringify(sel));
    } catch {
      /* storage unavailable */
    }
    const next = buildHash(page, sel);
    if (window.location.hash === next) return;
    // A page change is a history step (Back works); a selection change
    // on the same page only updates the address.
    if (parseHash(window.location.hash).page !== page) window.history.pushState(null, "", next);
    else window.history.replaceState(null, "", next);
  }, [sel, page]);

  useEffect(() => {
    const on = () => {
      const parsed = parseHash(window.location.hash).sel;
      if (Object.keys(parsed).length) setSel((s) => ({ ...s, ...parsed }));
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  const set = useCallback((patch: Partial<Selection>) => setSel((s) => ({ ...s, ...patch })), []);
  const go = useCallback(
    (p: string, patch?: Partial<Selection>) => {
      if (patch) setSel((s) => ({ ...s, ...patch }));
      onPage(p);
    },
    [onPage],
  );
  return { sel, set, go };
}

export function WorkspaceProvider({ value, children }: { value: WorkspaceCtx; children: ReactNode }) {
  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

export function useWorkspace() {
  return useContext(WorkspaceContext);
}
