// Formatting only — no computation beyond display (Stage 06 rule).

export const DASH = "—";

export function isNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function fmtInt(v: unknown): string {
  return isNum(v) ? Math.round(v).toLocaleString("ko-KR") : DASH;
}

export function fmtNum(v: unknown, digits = 2): string {
  return isNum(v)
    ? v.toLocaleString("ko-KR", { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : DASH;
}

/** v is a fraction (0.0123 -> "1.23%"). */
export function fmtPct(v: unknown, digits = 2): string {
  return isNum(v) ? `${(v * 100).toFixed(digits)}%` : DASH;
}

/** v is already in percent points (1.23 -> "1.23%"). */
export function fmtPctPoints(v: unknown, digits = 2): string {
  return isNum(v) ? `${v >= 0 ? "+" : ""}${v.toFixed(digits)}%` : DASH;
}

export function fmtTs(v: unknown): string {
  if (!v) return DASH;
  return String(v).slice(0, 19).replace("T", " ");
}

export function fmtDate(v: unknown): string {
  if (!v) return DASH;
  return String(v).slice(0, 10);
}

export function shortId(v: unknown, n = 8): string {
  if (!v) return DASH;
  const s = String(v);
  return s.length > n ? `${s.slice(0, n)}…` : s;
}

/** Today in Asia/Seoul as YYYY-MM-DD (collection day default). */
export function todayKst(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Seoul" }).format(new Date());
}

export function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
