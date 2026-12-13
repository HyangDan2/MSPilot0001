// Time axis convention: every timestamp is displayed in Asia/Seoul (KST).
// API timestamps are ISO strings with an offset (e.g. "2026-12-09 00:00:00+00:00").

const KST = "Asia/Seoul";

function parse(ts: string): Date | null {
  if (!ts) return null;
  const d = new Date(String(ts).replace(" ", "T"));
  return Number.isNaN(d.getTime()) ? null : d;
}

const dateFmt = new Intl.DateTimeFormat("en-CA", { timeZone: KST, year: "numeric", month: "2-digit", day: "2-digit" });
const timeFmt = new Intl.DateTimeFormat("en-GB", { timeZone: KST, hour: "2-digit", minute: "2-digit", hour12: false });

/** "2026-12-09" in KST. */
export function kstDate(ts: string): string {
  const d = parse(ts);
  return d ? dateFmt.format(d) : String(ts ?? "");
}

/** "2026-12-09 09:00" in KST. */
export function kstDateTime(ts: string): string {
  const d = parse(ts);
  return d ? `${dateFmt.format(d)} ${timeFmt.format(d)}` : String(ts ?? "");
}

/** Category label for a bar: date for daily/weekly bars, date+time intraday. */
export function kstBarLabel(ts: string, interval: string): string {
  return interval === "1d" || interval === "1w" ? kstDate(ts) : kstDateTime(ts);
}

/** epoch ms (for time axes). */
export function tsMs(ts: string): number | null {
  const d = parse(ts);
  return d ? d.getTime() : null;
}

/** Axis label formatter for ECharts time axes (value = epoch ms). */
export function kstAxisLabel(value: number): string {
  const d = new Date(value);
  return dateFmt.format(d).slice(5);
}
