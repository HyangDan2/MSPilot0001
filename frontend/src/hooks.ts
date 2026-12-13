import { useCallback, useEffect, useRef, useState } from "react";
import { errText } from "./format";

export interface LoadState<T> {
  data: T | null;
  loading: boolean;
  error: string;
  reload: () => Promise<void>;
  setData: (v: T | null) => void;
}

/** Load async data with explicit loading / error state; reload() refetches. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[] = []): LoadState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const v = await fnRef.current();
      if (!alive.current) return;
      setData(v);
      setError("");
    } catch (e) {
      if (!alive.current) return;
      setError(errText(e));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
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
