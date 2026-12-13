import { useEffect, useRef } from "react";
import { echarts, type EChartsOption } from "./echarts";
import { baseTextStyle } from "./theme";

export interface EChartProps {
  option: EChartsOption | null;
  /** Data identity: when it changes, zoom/viewport resets. When only the
   * data under the same identity refreshes (SSE), the viewport is kept. */
  identity: string;
  height?: number | string;
  /** Short machine-readable description for tests / screen readers. */
  summary: string;
  testId?: string;
  onEvents?: Record<string, (params: any) => void>;
  group?: string;
}

declare global {
  interface Window {
    __mspCharts?: Record<string, echarts.ECharts>;
  }
}

/**
 * Canvas ECharts wrapper: ResizeObserver, dispose on unmount, viewport
 * preservation across same-identity updates, ARIA description, and a
 * test hook (window.__mspCharts[testId]) so browser E2E can read the
 * rendered option and drive tooltips without pixel guessing.
 */
export function EChart({ option, identity, height = 280, summary, testId, onEvents, group }: EChartProps) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const lastIdentity = useRef<string>("");
  const handlers = useRef(onEvents);
  handlers.current = onEvents;

  useEffect(() => {
    if (!el.current) return;
    const c = echarts.init(el.current, undefined, { renderer: "canvas" });
    chart.current = c;
    if (group) {
      c.group = group;
      echarts.connect(group);
    }
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    if (testId) {
      window.__mspCharts = window.__mspCharts ?? {};
      window.__mspCharts[testId] = c;
    }
    return () => {
      ro.disconnect();
      if (testId && window.__mspCharts?.[testId] === c) delete window.__mspCharts[testId];
      c.dispose();
      chart.current = null;
      lastIdentity.current = "";
    };
  }, [testId, group]);

  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    for (const name of Object.keys(handlers.current ?? {})) c.off(name);
    for (const [name, fn] of Object.entries(handlers.current ?? {})) c.on(name, fn);
  }, [onEvents]);

  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    if (!option) {
      c.clear();
      lastIdentity.current = "";
      return;
    }
    const sameData = lastIdentity.current === identity;
    let zoom: any[] | null = null;
    if (sameData) {
      const cur = c.getOption() as any;
      zoom = (cur?.dataZoom ?? []).map((z: any) => ({ start: z.start, end: z.end }));
    }
    const opt: any = { textStyle: baseTextStyle, animation: false, aria: { enabled: true, label: { description: summary } }, ...option };
    if (zoom && Array.isArray(opt.dataZoom)) {
      opt.dataZoom = opt.dataZoom.map((z: any, i: number) => (zoom![i] ? { ...z, ...zoom![i] } : z));
    }
    c.setOption(opt, { notMerge: true, lazyUpdate: true });
    lastIdentity.current = identity;
  }, [option, identity, summary]);

  return (
    <div
      ref={el}
      className="echart"
      role="img"
      aria-label={summary}
      data-testid={testId}
      data-identity={identity}
      style={{ width: "100%", height }}
    />
  );
}
