// Equal-width binning of values that came from the API. It counts values
// only; it never creates, interpolates or rescales them. Nulls are excluded
// and reported back so the caller can show the missing count.
export interface Bins {
  edges: number[];
  counts: number[];
  n: number;
  missing: number;
}

export function binValues(values: (number | null | undefined)[], bins = 12): Bins {
  const xs = values.filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  const missing = values.length - xs.length;
  if (!xs.length) return { edges: [], counts: [], n: 0, missing };
  let lo = Math.min(...xs);
  let hi = Math.max(...xs);
  if (lo === hi) {
    lo -= 0.5;
    hi += 0.5;
  }
  const k = Math.max(1, Math.min(bins, xs.length));
  const w = (hi - lo) / k;
  const edges = Array.from({ length: k + 1 }, (_, i) => lo + i * w);
  const counts = new Array(k).fill(0);
  for (const x of xs) counts[Math.min(k - 1, Math.floor((x - lo) / w))] += 1;
  return { edges, counts, n: xs.length, missing };
}
