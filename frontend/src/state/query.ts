// Request-state layer (UI07): latest-request-wins, AbortController,
// provider/dataset cache identity, in-flight dedupe, SSE invalidation.
import { useCallback, useEffect, useRef, useState } from "react";
import { isAbort } from "../api";
import { errText } from "../format";

type Entry = { data: unknown; at: number };

const cache = new Map<string, Entry>();
const inflight = new Map<string, { promise: Promise<unknown>; ctrl: AbortController; refs: number }>();
let scope = "";
const listeners = new Set<() => void>();

/** Provider/dataset identity prefix for every cache key. When the active
 * provider changes, every key changes, so no result from the previous
 * provider can ever be shown as current. */
export function setQueryScope(next: string) {
  if (next === scope) return;
  scope = next;
  cache.clear();
  for (const f of inflight.values()) f.ctrl.abort();
  inflight.clear();
  listeners.forEach((l) => l());
}

export function getQueryScope() {
  return scope;
}

/** Drop cached entries whose key matches (all when omitted). */
export function invalidate(match?: (key: string) => boolean) {
  for (const k of [...cache.keys()]) if (!match || match(k)) cache.delete(k);
}

function shared<T>(key: string, fetcher: (s: AbortSignal) => Promise<T>) {
  let f = inflight.get(key);
  if (!f) {
    const ctrl = new AbortController();
    const promise = fetcher(ctrl.signal).finally(() => {
      if (inflight.get(key)?.promise === promise) inflight.delete(key);
    });
    f = { promise, ctrl, refs: 0 };
    inflight.set(key, f);
  }
  f.refs += 1;
  const entry = f;
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    entry.refs -= 1;
    if (entry.refs <= 0 && inflight.get(key) === entry) {
      entry.ctrl.abort();
      inflight.delete(key);
    }
  };
  return { promise: entry.promise as Promise<T>, release };
}

export interface QueryState<T> {
  data: T | null;
  loading: boolean;
  error: string;
  /** Full cache key the data belongs to (provider scope included). */
  dataKey: string | null;
  updatedAt: number | null;
  reload: () => void;
}

export interface QueryOptions {
  /** SSE event types that refresh this query (throttled). */
  refreshOn?: string[];
  throttleMs?: number;
}

/**
 * Fetch data for `key` (null = disabled). Guarantees:
 *  - on key change, data of the old key is cleared immediately (never
 *    shown for the new instrument / period / provider);
 *  - only the latest request may set state (sequence check), and the
 *    superseded request is aborted;
 *  - identical keys share one in-flight request;
 *  - SSE events in refreshOn refetch in place (viewport kept).
 */
export function useQuery<T>(
  key: string | null,
  fetcher: (signal: AbortSignal) => Promise<T>,
  opts: QueryOptions = {},
): QueryState<T> {
  const fullKey = key === null ? null : `${scope}|${key}`;
  const cached = fullKey ? (cache.get(fullKey) as Entry | undefined) : undefined;
  const [state, setState] = useState<{ key: string | null; data: T | null; error: string; loading: boolean; at: number | null }>(
    () => ({ key: fullKey, data: (cached?.data as T) ?? null, error: "", loading: !!fullKey && !cached, at: cached?.at ?? null }),
  );
  const seq = useRef(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const [, force] = useState(0);
  const [nonce, setNonce] = useState(0);
  const forced = useRef(false);

  useEffect(() => {
    const l = () => force((n) => n + 1);
    listeners.add(l);
    return () => {
      listeners.delete(l);
    };
  }, []);

  useEffect(() => {
    const my = ++seq.current;
    if (!fullKey) {
      setState({ key: null, data: null, error: "", loading: false, at: null });
      return;
    }
    const hit = cache.get(fullKey);
    // Same key refresh keeps current data; a new key never shows old data.
    setState((s) =>
      s.key === fullKey
        ? { ...s, loading: true, error: "" }
        : { key: fullKey, data: (hit?.data as T) ?? null, error: "", loading: true, at: hit?.at ?? null },
    );
    const force = forced.current;
    forced.current = false;
    if (hit && !force) {
      setState({ key: fullKey, data: hit.data as T, error: "", loading: false, at: hit.at });
      return;
    }
    const { promise, release } = shared(fullKey, (s) => fetcherRef.current(s));
    promise.then(
      (data) => {
        if (seq.current !== my) return; // stale response rejected
        const at = Date.now();
        cache.set(fullKey, { data, at });
        setState({ key: fullKey, data, error: "", loading: false, at });
      },
      (e) => {
        if (seq.current !== my || isAbort(e)) return;
        setState((s) => ({ ...s, key: fullKey, error: errText(e), loading: false }));
      },
    );
    return release;
  }, [fullKey, nonce]);

  const reload = useCallback(() => {
    if (fullKey) cache.delete(fullKey);
    forced.current = true;
    setNonce((n) => n + 1);
  }, [fullKey]);

  const refreshOn = opts.refreshOn?.join(",") ?? "";
  const throttleMs = opts.throttleMs ?? 2000;
  useEffect(() => {
    if (!refreshOn) return;
    const types = new Set(refreshOn.split(","));
    let timer: number | null = null;
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ type: string }>).detail;
      if (!types.has(d.type) || timer !== null) return;
      timer = window.setTimeout(() => {
        timer = null;
        reload();
      }, throttleMs);
    };
    window.addEventListener("msp:sse", on);
    return () => {
      window.removeEventListener("msp:sse", on);
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [refreshOn, throttleMs, reload]);

  // Never expose data that belongs to another key.
  const own = state.key === fullKey;
  return {
    data: own ? state.data : null,
    loading: own ? state.loading : !!fullKey,
    error: own ? state.error : "",
    dataKey: own ? state.key : null,
    updatedAt: own ? state.at : null,
    reload,
  };
}
