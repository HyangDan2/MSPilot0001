import { useEffect, useMemo, useRef, useState } from "react";
import type { Bar } from "../api";
import { fmtInt, fmtNum, fmtPct } from "../format";

/**
 * Canvas candlestick chart: volume + MA20/MA60 (formatting-level only),
 * mouse-wheel zoom, drag pan, hover crosshair with OHLCV readout,
 * touch drag pan + two-finger pinch zoom. No chart library.
 */
export function CandleChart({ bars, height = 340 }: { bars: Bar[]; height?: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  // Visible window as [start, end] bar indices (end exclusive, floats ok).
  const [view, setView] = useState<[number, number]>([0, Math.max(1, bars.length)]);
  const [hover, setHover] = useState<number | null>(null);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ x: number; view: [number, number]; moved: boolean } | null>(null);
  const pinch = useRef<{ dist: number; view: [number, number]; center: number } | null>(null);

  // Reset the window whenever a new series arrives.
  const seriesKey = bars.length
    ? `${bars.length}|${bars[0].bar_start}|${bars[bars.length - 1].bar_start}|${bars[0].instrument_id}|${bars[0].interval}`
    : "empty";
  const lastKey = useRef("");
  useEffect(() => {
    if (lastKey.current !== seriesKey) {
      lastKey.current = seriesKey;
      setView([0, Math.max(1, bars.length)]);
      setHover(null);
    }
  }, [seriesKey, bars.length]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const ma = useMemo(() => {
    const closes = bars.map((b) => b.close);
    const calc = (n: number) => {
      const out: (number | null)[] = new Array(closes.length).fill(null);
      let sum = 0;
      for (let i = 0; i < closes.length; i++) {
        sum += closes[i];
        if (i >= n) sum -= closes[i - n];
        if (i >= n - 1) out[i] = sum / n;
      }
      return out;
    };
    return { ma20: calc(20), ma60: calc(60) };
  }, [bars]);

  const clampView = (v: [number, number]): [number, number] => {
    const n = bars.length;
    if (n === 0) return [0, 1];
    let [s, e] = v;
    const span = Math.max(5, Math.min(n, e - s));
    if (s < 0) s = 0;
    if (s + span > n) s = n - span;
    e = s + span;
    return [s, e];
  };

  // Geometry shared by draw + pointer math.
  const padL = 8, padR = 58, padT = 8, padB = 18;
  const plotW = Math.max(50, width - padL - padR);
  const idxAtX = (x: number, v: [number, number]) =>
    v[0] + ((x - padL) / plotW) * (v[1] - v[0]);

  // Wheel zoom (non-passive so the page does not scroll).
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (ev: WheelEvent) => {
      ev.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const x = ev.clientX - rect.left;
      setView((v) => {
        const center = idxAtX(x, v);
        const factor = ev.deltaY > 0 ? 1.2 : 1 / 1.2;
        const span = (v[1] - v[0]) * factor;
        const ratio = (center - v[0]) / (v[1] - v[0]);
        return clampView([center - span * ratio, center + span * (1 - ratio)]);
      });
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width, bars.length]);

  const onPointerDown = (ev: React.PointerEvent<HTMLCanvasElement>) => {
    (ev.target as HTMLElement).setPointerCapture(ev.pointerId);
    pointers.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      const rect = canvasRef.current!.getBoundingClientRect();
      pinch.current = {
        dist: Math.hypot(a.x - b.x, a.y - b.y),
        view,
        center: idxAtX((a.x + b.x) / 2 - rect.left, view),
      };
      drag.current = null;
    } else {
      drag.current = { x: ev.clientX, view, moved: false };
    }
  };

  const onPointerMove = (ev: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = canvasRef.current!.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    if (pointers.current.has(ev.pointerId)) {
      pointers.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    }
    if (pinch.current && pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      if (dist > 0 && pinch.current.dist > 0) {
        const span =
          (pinch.current.view[1] - pinch.current.view[0]) * (pinch.current.dist / dist);
        const c = pinch.current.center;
        setView(clampView([c - span / 2, c + span / 2]));
      }
      return;
    }
    if (drag.current && pointers.current.size >= 1 && ev.buttons > 0) {
      const dx = ev.clientX - drag.current.x;
      if (Math.abs(dx) > 2) drag.current.moved = true;
      const span = drag.current.view[1] - drag.current.view[0];
      const shift = -(dx / plotW) * span;
      setView(clampView([drag.current.view[0] + shift, drag.current.view[1] + shift]));
    }
    const idx = Math.floor(idxAtX(x, view));
    setHover(idx >= 0 && idx < bars.length ? idx : null);
  };

  const endPointer = (ev: React.PointerEvent<HTMLCanvasElement>) => {
    pointers.current.delete(ev.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    if (pointers.current.size === 0) drag.current = null;
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || bars.length === 0 || width === 0) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    const w = width;
    const h = height;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const [vs, ve] = clampView(view);
    const i0 = Math.max(0, Math.floor(vs));
    const i1 = Math.min(bars.length, Math.ceil(ve));
    const visible = bars.slice(i0, i1);
    if (visible.length === 0) return;

    const chartH = h * 0.72 - padT;
    const volH = h * 0.28 - padB;
    const volTop = padT + chartH + 4;

    let lo = Math.min(...visible.map((b) => b.low));
    let hi = Math.max(...visible.map((b) => b.high));
    for (let i = i0; i < i1; i++) {
      for (const v of [ma.ma20[i], ma.ma60[i]]) {
        if (v !== null) {
          lo = Math.min(lo, v);
          hi = Math.max(hi, v);
        }
      }
    }
    const pad = (hi - lo) * 0.05 || 1;
    lo -= pad;
    hi += pad;
    const maxVol = Math.max(...visible.map((b) => b.volume), 1);

    const x = (i: number) => padL + ((i + 0.5 - vs) / (ve - vs)) * plotW;
    const y = (p: number) => padT + (1 - (p - lo) / (hi - lo)) * chartH;
    const yv = (v: number) => volTop + volH - (v / maxVol) * volH;

    ctx.font = "10px sans-serif";
    ctx.fillStyle = "#6b7280";
    ctx.strokeStyle = "#e5e7eb";
    for (let g = 0; g <= 4; g++) {
      const p = lo + ((hi - lo) * g) / 4;
      const yy = y(p);
      ctx.beginPath();
      ctx.moveTo(padL, yy);
      ctx.lineTo(w - padR, yy);
      ctx.stroke();
      ctx.fillText(fmtInt(p), w - padR + 4, yy + 3);
    }

    const bw = Math.max(1, (plotW / (ve - vs)) * 0.7);
    for (let i = i0; i < i1; i++) {
      const b = bars[i];
      const col = b.close >= b.open ? "#c81e1e" : "#1e6fd9";
      ctx.strokeStyle = col;
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.moveTo(x(i), y(b.high));
      ctx.lineTo(x(i), y(b.low));
      ctx.stroke();
      const top = y(Math.max(b.open, b.close));
      const bot = y(Math.min(b.open, b.close));
      ctx.fillRect(x(i) - bw / 2, top, bw, Math.max(1, bot - top));
      ctx.globalAlpha = 0.45;
      ctx.fillRect(x(i) - bw / 2, yv(b.volume), bw, volTop + volH - yv(b.volume));
      ctx.globalAlpha = 1;
    }

    const line = (series: (number | null)[], color: string) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      let started = false;
      for (let i = i0; i < i1; i++) {
        const v = series[i];
        if (v === null) {
          started = false;
          continue;
        }
        if (!started) {
          ctx.moveTo(x(i), y(v));
          started = true;
        } else ctx.lineTo(x(i), y(v));
      }
      ctx.stroke();
      ctx.lineWidth = 1;
    };
    line(ma.ma20, "#f59e0b");
    line(ma.ma60, "#7c3aed");

    // Crosshair on the hovered bar.
    if (hover !== null && hover >= i0 && hover < i1) {
      const b = bars[hover];
      ctx.strokeStyle = "#9ca3af";
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(x(hover), padT);
      ctx.lineTo(x(hover), volTop + volH);
      ctx.moveTo(padL, y(b.close));
      ctx.lineTo(w - padR, y(b.close));
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = "#374151";
      ctx.fillText(fmtInt(b.close), w - padR + 4, y(b.close) + 3);
    }

    ctx.fillStyle = "#6b7280";
    ctx.fillText(bars[i0].bar_start.slice(0, 16).replace("T", " "), padL, h - 4);
    const lastLabel = bars[i1 - 1].bar_start.slice(0, 16).replace("T", " ");
    ctx.fillText(lastLabel, Math.max(padL, w - padR - ctx.measureText(lastLabel).width), h - 4);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bars, height, width, view, hover, ma]);

  const shown = hover !== null && bars[hover] ? bars[hover] : bars[bars.length - 1];
  const shownIdx = hover !== null && bars[hover] ? hover : bars.length - 1;
  const prev = shownIdx > 0 ? bars[shownIdx - 1] : null;
  const chg = shown && prev && prev.close ? shown.close / prev.close - 1 : null;
  const zoomed = view[1] - view[0] < bars.length - 0.5;

  return (
    <div ref={wrapRef}>
      <div className="row chart-readout">
        {shown ? (
          <span>
            <strong>{shown.bar_start.slice(0, 16).replace("T", " ")}</strong>
            {"  "}O {fmtInt(shown.open)} · H {fmtInt(shown.high)} · L {fmtInt(shown.low)} · C{" "}
            <strong>{fmtInt(shown.close)}</strong>
            {chg !== null && (
              <span className={chg >= 0 ? "up" : "down"}>
                {" "}
                {chg >= 0 ? "▲" : "▼"} {fmtPct(Math.abs(chg))}
              </span>
            )}
            {"  "}Vol {fmtInt(shown.volume)}
            {ma.ma20[shownIdx] !== null && <> · MA20 {fmtNum(ma.ma20[shownIdx], 0)}</>}
            {ma.ma60[shownIdx] !== null && <> · MA60 {fmtNum(ma.ma60[shownIdx], 0)}</>}
          </span>
        ) : (
          <span className="muted">No bars</span>
        )}
        <span className="spacer" />
        <span className="muted">wheel zoom · drag pan · hover lookup</span>
        {zoomed && (
          <button onClick={() => setView([0, Math.max(1, bars.length)])}>Reset zoom</button>
        )}
      </div>
      <canvas
        ref={canvasRef}
        className="chart"
        style={{ height, touchAction: "none", cursor: "crosshair" }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPointer}
        onPointerCancel={endPointer}
        onPointerLeave={() => setHover(null)}
        onDoubleClick={() => setView([0, Math.max(1, bars.length)])}
      />
    </div>
  );
}
