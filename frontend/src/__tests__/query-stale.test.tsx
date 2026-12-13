// @vitest-environment jsdom
// V14: latest request wins; stale responses are rejected; the previous
// key's data is never shown for a new key; superseded requests are aborted.
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useQuery, setQueryScope, invalidate } from "../state/query";

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

describe("useQuery", () => {
  it("rejects a slower stale response after the key changed", async () => {
    invalidate();
    const slowA = deferred<string>();
    const fastB = deferred<string>();
    let abortedA = false;
    const fetchers: Record<string, (s: AbortSignal) => Promise<string>> = {
      A: (s) => {
        s.addEventListener("abort", () => (abortedA = true));
        return slowA.promise;
      },
      B: () => fastB.promise,
    };
    const { result, rerender } = renderHook(({ k }) => useQuery(`t1:${k}`, fetchers[k]), { initialProps: { k: "A" } });
    expect(result.current.loading).toBe(true);
    rerender({ k: "B" });
    expect(result.current.data).toBeNull();
    await act(async () => fastB.resolve("data-B"));
    await waitFor(() => expect(result.current.data).toBe("data-B"));
    await act(async () => slowA.resolve("data-A"));
    expect(result.current.data).toBe("data-B");
    expect(result.current.dataKey).toContain("t1:B");
    expect(abortedA).toBe(true);
  });

  it("never exposes the old key's data while the new key loads", async () => {
    invalidate();
    const a = deferred<string>();
    const b = deferred<string>();
    const map: Record<string, Promise<string>> = { A: a.promise, B: b.promise };
    const { result, rerender } = renderHook(({ k }) => useQuery(`t2:${k}`, () => map[k]), { initialProps: { k: "A" } });
    await act(async () => a.resolve("A!"));
    await waitFor(() => expect(result.current.data).toBe("A!"));
    rerender({ k: "B" });
    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(true);
    await act(async () => b.resolve("B!"));
    await waitFor(() => expect(result.current.data).toBe("B!"));
  });

  it("a provider/dataset scope change is a new cache identity", async () => {
    invalidate();
    setQueryScope("mock|ds1");
    const { result, rerender } = renderHook(({ n }) => useQuery("t3", () => Promise.resolve(`v${n}`)), { initialProps: { n: 1 } });
    await waitFor(() => expect(result.current.data).toBe("v1"));
    const k1 = result.current.dataKey;
    setQueryScope("kis|ds2");
    rerender({ n: 2 });
    await waitFor(() => expect(result.current.data).toBe("v2"));
    expect(result.current.dataKey).not.toBe(k1);
    setQueryScope("mock");
  });

  it("dedupes identical in-flight keys", async () => {
    invalidate();
    let calls = 0;
    const d = deferred<string>();
    const f = () => {
      calls += 1;
      return d.promise;
    };
    const h1 = renderHook(() => useQuery("t4", f));
    const h2 = renderHook(() => useQuery("t4", f));
    await act(async () => d.resolve("x"));
    await waitFor(() => expect(h1.result.current.data).toBe("x"));
    await waitFor(() => expect(h2.result.current.data).toBe("x"));
    expect(calls).toBe(1);
  });
});
