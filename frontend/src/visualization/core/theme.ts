// HD²LAB chart theme. Up/down colors follow the user's convention
// (Korean market default: up = red, down = blue; international: up = green,
// down = red). Stored locally (display preference only).

export type Convention = "kr" | "intl";
const KEY = "msp.colorConvention";

export function getConvention(): Convention {
  try {
    return localStorage.getItem(KEY) === "intl" ? "intl" : "kr";
  } catch {
    return "kr";
  }
}

export function setConvention(c: Convention) {
  try {
    localStorage.setItem(KEY, c);
  } catch {
    /* storage unavailable */
  }
  window.dispatchEvent(new CustomEvent("msp:convention", { detail: c }));
}

export function upDown(c: Convention = getConvention()) {
  return c === "intl" ? { up: "#15803d", down: "#dc2626" } : { up: "#c81e1e", down: "#1e6fd9" };
}

/** Categorical series palette (validated for adjacent contrast on white). */
export const PALETTE = ["#2563eb", "#ea580c", "#0d9488", "#9333ea", "#ca8a04", "#db2777", "#475569", "#65a30d"];

export const C = {
  text: "#1a1d21",
  muted: "#6b7480",
  grid: "#e8eaed",
  axis: "#c9ced4",
  accent: "#0b5fff",
  neutral: "#94a3b8",
  warn: "#d97706",
  bench: "#64748b",
  cash: "#94a3b8",
  invested: "#2563eb",
  drawdown: "#9f1239",
};

export const REGIME_COLORS: Record<string, string> = {
  bull: "#16a34a",
  bear: "#dc2626",
  sideways: "#64748b",
  high_volatility: "#d97706",
  low_volatility: "#0891b2",
  unknown: "#e2e8f0",
};

export const baseTextStyle = { fontFamily: '-apple-system, "Segoe UI", Roboto, "Noto Sans KR", sans-serif', fontSize: 11, color: C.text };

export function axisCommon() {
  return {
    axisLine: { lineStyle: { color: C.axis } },
    axisLabel: { color: C.muted, fontSize: 10 },
    splitLine: { lineStyle: { color: C.grid } },
  };
}
