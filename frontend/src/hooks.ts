import { useCallback, useEffect, useRef, useState } from "react";
import { errText } from "./format";

export interface LoadState<T> {
  data: T | null;
  loading: boolean;
  error: string;
  reload: () => Promise<void>;
  setData: (v: T | null) => void;
}

/**
 * Load async data with explicit loading / error state; reload() refetches.
 * RC.2 (UI07): latest request wins — a response that arrives after a newer
 * request started is discarded; when deps change, the previous data is
 * cleared so a slow old response can never be shown for the new input.
 * Prefer state/query.ts useQuery for read views (abort + cache identity).
 */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[] = []): LoadState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const alive = useRef(true);
  const seq = useRef(0);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const reload = useCallback(async () => {
    const my = ++seq.current;
    setLoading(true);
    try {
      const v = await fnRef.current();
      if (!alive.current || seq.current !== my) return;
      setData(v);
      setError("");
    } catch (e) {
      if (!alive.current || seq.current !== my) return;
      setError(errText(e));
    } finally {
      if (alive.current && seq.current === my) setLoading(false);
    }
  }, []);

  const first = useRef(true);
  useEffect(() => {
    if (!first.current) setData(null);
    first.current = false;
    void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return { data, loading, error, reload, setData };
}

/** Subscribe to SSE events rebroadcast by the app shell ("msp:sse"). */
export function useSseEvent(handler: (type: string, data: string) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ type: string; data: string }>).detail;
      ref.current(d.type, d.data);
    };
    window.addEventListener("msp:sse", on);
    return () => window.removeEventListener("msp:sse", on);
  }, []);
}
