import { useEffect, useRef } from "react";
import type { Bar } from "../api";

/** Canvas candlestick chart with volume + MA20/MA60. No chart library. */
export function CandleChart({ bars, height = 320 }: { bars: Bar[]; height?: number }) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || bars.length === 0) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth;
    const h = height;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    const padL = 8, padR = 56, padT = 8, padB = 18;
    const chartH = h * 0.72 - padT;
    const volH = h * 0.28 - padB;
    const volTop = padT + chartH + 4;

    const closes = bars.map((b) => b.close);
    const ma = (n: number) => {
      const out: (number | null)[] = [];
      for (let i = 0; i < closes.length; i++) {
        if (i < n - 1) out.push(null);
        else out.push(closes.slice(i - n + 1, i + 1).reduce((a, b) => a + b, 0) / n);
      }
      return out;
    };
    const ma20 = ma(20);
    const ma60 = ma(60);
    let lo = Math.min(...bars.map((b) => b.low), ...ma60.filter((x): x is number => x !== null));
    let hi = Math.max(...bars.map((b) => b.high), ...ma60.filter((x): x is number => x !== null));
    const pad = (hi - lo) * 0.05 || 1;
    lo -= pad; hi += pad;
    const maxVol = Math.max(...bars.map((b) => b.volume));

    const x = (i: number) => padL + (i / Math.max(1, bars.length - 1)) * (w - padL - padR);
    const y = (p: number) => padT + (1 - (p - lo) / (hi - lo)) * chartH;
    const yv = (v: number) => volTop + volH - (v / maxVol) * volH;

    // Grid + price labels
    ctx.font = "10px sans-serif";
    ctx.fillStyle = "#6b7280";
    ctx.strokeStyle = "#e5e7eb";
    for (let g = 0; g <= 4; g++) {
      const p = lo + ((hi - lo) * g) / 4;
      const yy = y(p);
      ctx.beginPath(); ctx.moveTo(padL, yy); ctx.lineTo(w - padR, yy); ctx.stroke();
      ctx.fillText(p.toLocaleString("ko-KR"), w - padR + 4, yy + 3);
    }

    const bw = Math.max(1, ((w - padL - padR) / bars.length) * 0.7);
    bars.forEach((b, i) => {
      const up = b.close >= b.open;
      const col = up ? "#c81e1e" : "#1e6fd9";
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
    });

    const line = (series: (number | null)[], color: string) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      let started = false;
      series.forEach((v, i) => {
        if (v === null) return;
        if (!started) { ctx.moveTo(x(i), y(v)); started = true; }
        else ctx.lineTo(x(i), y(v));
      });
      ctx.stroke();
      ctx.lineWidth = 1;
    };
    line(ma20, "#f59e0b");
    line(ma60, "#7c3aed");

    ctx.fillStyle = "#6b7280";
    ctx.fillText(bars[0].bar_start.slice(0, 10), padL, h - 4);
    ctx.fillText(bars[bars.length - 1].bar_start.slice(0, 10), w - padR - 70, h - 4);
  }, [bars, height]);

  return <canvas ref={ref} className="chart" style={{ height }} />;
}
