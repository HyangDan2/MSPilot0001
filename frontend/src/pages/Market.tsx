import { useMemo, useState } from "react";
import { api } from "../api";
import { useApp } from "../context";
import { fmtInt, fmtNum, fmtPctPoints } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { ErrorBox, KindBadge } from "../components/ui";
import { Diagnostics, Kpi, useConvention, WorkspaceBar } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { candleOption, investorFlowOption, type MarketMarker, type Overlay, type Panel } from "../visualization/financial/market";
import { kstBarLabel } from "../visualization/core/time";

const OVERLAYS: { value: Overlay; label: string }[] = [
  { value: "sma_5", label: "SMA5" },
  { value: "sma_20", label: "SMA20" },
  { value: "sma_60", label: "SMA60" },
  { value: "ema_12", label: "EMA12" },
  { value: "ema_26", label: "EMA26" },
  { value: "bb", label: "Bollinger" },
];
const PANELS: { value: Panel; label: string }[] = [
  { value: "volume", label: "Volume" },
  { value: "rsi", label: "RSI" },
  { value: "macd", label: "MACD" },
  { value: "atr", label: "ATR" },
];
const WATCH_KEY = "msp.watchlist";
const BAR_LIMIT: Record<string, number> = { "1m": 1500, "5m": 800, "1d": 500, "1w": 300 };

function loadWatch(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(WATCH_KEY) ?? "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

function toggle<T>(list: T[], v: T) {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

/** Rows whose available_ts is in the future are not shown (point-in-time). */
function availableNow(r: any) {
  return !r?.available_ts || Date.parse(String(r.available_ts).replace(" ", "T")) <= Date.now();
}

export function Market() {
  const { navigate } = useApp();
  const { sel, set, go } = useWorkspace();
  const conv = useConvention();
  const [overlays, setOverlays] = useState<Overlay[]>(["sma_20", "sma_60"]);
  const [panels, setPanels] = useState<Panel[]>(["volume", "rsi", "macd"]);
  const [watch, setWatch] = useState<string[]>(loadWatch);
  const [onlyWatch, setOnlyWatch] = useState(false);
  const iv = sel.interval;
  const id = sel.instrument;
  const refresh = { refreshOn: ["collection.completed", "market.data.received"] };

  const summary = useQuery(`summary:${iv}`, (s) => api.marketSummary(iv, s), refresh);
  const series = useQuery(`ind-series:${id}:${iv}`, (s) => api.indicatorSeries(id, iv, BAR_LIMIT[iv] ?? 500, s), refresh);
  const flow = useQuery(`flow:${id}`, (s) => api.investorFlow(id, s), refresh);
  const disc = useQuery(`disc:${id}`, (s) => api.disclosures(id, s));
  const actions = useQuery(`ca:${id}`, (s) => api.corporateActions(id, s));
  const regime = useQuery(`regime:${id}:${iv}`, (s) => api.regime(id, iv, s), refresh);

  const rows: any[] = summary.data?.rows ?? [];
  const row = rows.find((r) => r.instrument_id === id);
  const data = series.data;
  const n = data?.timestamps.length ?? 0;

  const markers = useMemo<MarketMarker[]>(() => {
    if (iv !== "1d" && iv !== "1w") return [];
    const out: MarketMarker[] = [];
    for (const d of ((disc.data as any[]) ?? []).filter(availableNow)) {
      out.push({ date: String(d.receipt_date).slice(0, 10), label: `Disclosure: ${d.report_name}`, kind: "disclosure" });
    }
    for (const a of ((actions.data as any[]) ?? []).filter(availableNow)) {
      out.push({ date: String(a.effective_date).slice(0, 10), label: `Corporate action: ${a.action_type}`, kind: "corporate_action" });
    }
    return out;
  }, [disc.data, actions.data, iv]);

  const candleOpt = useMemo(
    () => (data && n ? candleOption({ data, overlays, panels, markers, convention: conv }) : null),
    [data, n, overlays, panels, markers, conv],
  );
  const flowRows = useMemo(() => ((flow.data as any[]) ?? []).filter(availableNow), [flow.data]);
  const flowOpt = useMemo(() => (flowRows.length ? investorFlowOption(flowRows, conv) : null), [flowRows, conv]);

  const columns: Column<any>[] = useMemo(
    () => [
      {
        key: "w",
        label: "★",
        sortable: false,
        value: (r) => (watch.includes(r.instrument_id) ? 1 : 0),
        render: (r) => (
          <button
            className="link"
            aria-label={`watch ${r.instrument_id}`}
            onClick={(e) => {
              e.stopPropagation();
              const next = toggle(watch, r.instrument_id);
              setWatch(next);
              localStorage.setItem(WATCH_KEY, JSON.stringify(next));
            }}
          >
            {watch.includes(r.instrument_id) ? "★" : "☆"}
          </button>
        ),
      },
      { key: "instrument_id", label: "Code", value: (r) => r.instrument_id },
      { key: "name", label: "Name", value: (r) => r.name },
      { key: "close", label: "Close", num: true, value: (r) => r.close, render: (r) => fmtInt(r.close) },
      {
        key: "change_pct",
        label: "Chg",
        num: true,
        value: (r) => r.change_pct,
        render: (r) => fmtPctPoints(r.change_pct),
        cellClass: (r) => (r.change_pct === null || r.change_pct === undefined ? "" : r.change_pct >= 0 ? "up" : "down"),
      },
      { key: "volume", label: "Volume", num: true, value: (r) => r.volume, render: (r) => fmtInt(r.volume) },
    ],
    [watch],
  );
  const listRows = onlyWatch ? rows.filter((r) => watch.includes(r.instrument_id)) : rows;

  const last = n - 1;
  const lastClose = n ? data!.ohlcv.close[last] : null;
  const prevClose = n > 1 ? data!.ohlcv.close[last - 1] : null;
  const latestInd = data && n ? Object.entries(data.series).map(([k, v]) => [k, v[last] ?? null] as [string, number | null]) : [];
  const chg = lastClose !== null && prevClose ? (lastClose / prevClose - 1) * 100 : null;

  return (
    <div className="page stack" data-testid="page-market">
      <div className="row">
        <strong style={{ fontSize: 15 }}>Market</strong>
        <KindBadge kind={data?.data_kind ?? summary.data?.data_kind} provider={data?.provider ?? summary.data?.provider} />
        <span className="spacer" />
        <button onClick={() => go("research")}>Research →</button>
        <button onClick={() => go("backtest")}>Backtest →</button>
        <button
          onClick={() => {
            summary.reload();
            series.reload();
            flow.reload();
          }}
        >
          Refresh
        </button>
      </div>
      <WorkspaceBar>
        <span className="lbl">Overlays</span>
        <span className="seg" role="group" aria-label="overlays">
          {OVERLAYS.map((o) => (
            <button key={o.value} className={overlays.includes(o.value) ? "on" : ""} aria-pressed={overlays.includes(o.value)} onClick={() => setOverlays((l) => toggle(l, o.value))}>
              {o.label}
            </button>
          ))}
        </span>
        <span className="lbl">Panels</span>
        <span className="seg" role="group" aria-label="panels">
          {PANELS.map((o) => (
            <button key={o.value} className={panels.includes(o.value) ? "on" : ""} aria-pressed={panels.includes(o.value)} onClick={() => setPanels((l) => toggle(l, o.value))}>
              {o.label}
            </button>
          ))}
        </span>
      </WorkspaceBar>

      <div className="kpis" data-testid="market-kpis">
        <Kpi label={`${id} ${row?.name ?? ""}`} value={fmtInt(lastClose)} sub={n ? `close · ${kstBarLabel(data!.timestamps[last], iv)} KST` : "—"} />
        <Kpi label="Change vs prev bar" value={chg === null ? "—" : fmtPctPoints(chg)} tone={chg === null ? "" : chg >= 0 ? "up" : "down"} sub="close / previous close" />
        <Kpi label="Volume" value={n ? fmtInt(data!.ohlcv.volume[last]) : "—"} sub="shares, last bar" />
        <Kpi label="RSI(14)" value={n ? fmtNum(data!.series.rsi_14?.[last]) : "—"} sub="0-100, — during warm-up" />
        <Kpi label="Regime" value={regime.data?.regime ?? "—"} sub={regime.data?.regime === "unknown" ? "insufficient history" : regime.data?.config_version ?? ""} />
        <Kpi label="Bars" value={fmtInt(n)} sub={data?.dataset_ids?.length ? `${data.dataset_ids.length} dataset(s), available ≤ now` : "available ≤ now"} />
      </div>

      <div className="grid c2-1">
        <ChartFrame
          title={`${id} ${row?.name ?? ""} · ${iv}`}
          unit="price KRW · volume shares · time KST"
          kind={data?.data_kind}
          source={data ? `${n} bars · indicators computed by the backend Feature Engine` : ""}
          loading={series.loading}
          error={series.error}
          empty={data && n === 0 ? `No ${iv} bars for ${id} yet. Collect data in Data Manager.` : null}
          notes={
            data ? (
              <div>
                {Object.entries(data.specs ?? {}).map(([k, v]: [string, any]) => (
                  <div key={k}>
                    <b>{k}</b>: {v?.definition ?? ""}
                  </div>
                ))}
                <div>Pins: D = disclosure receipt date, C = corporate action effective date (1d/1w only; items not yet available are hidden).</div>
              </div>
            ) : null
          }
          testId="chart-market"
          table={
            data && n ? (
              <div className="table-wrap" style={{ maxHeight: 260 }}>
                <table>
                  <thead>
                    <tr>
                      <th>Bar (KST)</th>
                      <th className="num">Open</th>
                      <th className="num">High</th>
                      <th className="num">Low</th>
                      <th className="num">Close</th>
                      <th className="num">Volume</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.timestamps
                      .map((t, i) => ({ t, i }))
                      .slice(-30)
                      .reverse()
                      .map(({ t, i }) => (
                        <tr key={t}>
                          <td>{kstBarLabel(t, iv)}</td>
                          <td className="num">{fmtInt(data.ohlcv.open[i])}</td>
                          <td className="num">{fmtInt(data.ohlcv.high[i])}</td>
                          <td className="num">{fmtInt(data.ohlcv.low[i])}</td>
                          <td className="num">{fmtInt(data.ohlcv.close[i])}</td>
                          <td className="num">{fmtInt(data.ohlcv.volume[i])}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            ) : null
          }
        >
          <EChart
            option={candleOpt}
            identity={`candle|${series.dataKey}|${overlays.join()}|${panels.join()}`}
            height={panels.length >= 3 ? 560 : 480}
            summary={`${id} ${iv} candlestick with ${overlays.join(", ") || "no overlays"} and panels ${panels.join(", ") || "none"}`}
            testId="market-candle"
          />
        </ChartFrame>
        <ChartFrame
          title="Instruments"
          unit={`last ${iv} bar`}
          kind={summary.data?.data_kind}
          loading={summary.loading}
          error={summary.error}
          empty={!summary.loading && !summary.error && rows.length === 0 ? "No market data yet." : null}
          actions={
            <label className="muted">
              <input type="checkbox" checked={onlyWatch} onChange={(e) => setOnlyWatch(e.target.checked)} /> watchlist only
            </label>
          }
          testId="market-list"
        >
          <DataTable
            rows={listRows}
            columns={columns}
            rowKey={(r) => r.instrument_id}
            searchPlaceholder="Code / name…"
            initialSort={{ key: "instrument_id", dir: 1 }}
            onRowClick={(r) => set({ instrument: r.instrument_id })}
            selectedKey={id}
            maxHeight={500}
            emptyText={onlyWatch ? "Watchlist is empty (use ☆ to add)." : "No instruments match."}
          />
        </ChartFrame>
      </div>

      <ChartFrame
        title="Investor net buying"
        unit="net buy amount per day, 100M KRW"
        kind={flowRows[0]?.data_kind}
        source={flowRows.length ? `${new Set(flowRows.map((r) => r.day)).size} days · ${flowRows[0]?.dataset_id ?? ""}` : ""}
        loading={flow.loading}
        error={flow.error}
        empty={!flow.loading && !flow.error && !flowRows.length ? "No investor-flow data stored for this instrument." : null}
        testId="chart-flow"
      >
        <EChart option={flowOpt} identity={`flow|${flow.dataKey}`} height={220} summary={`${id} investor net buying by investor class`} testId="market-flow" />
      </ChartFrame>

      <ErrorBox error={disc.error || actions.error} />
      <Diagnostics title="Latest indicator values (server)">
        <div className="table-wrap" style={{ maxHeight: 300 }}>
          <table>
            <tbody>
              {latestInd.map(([k, v]) => (
                <tr key={k}>
                  <td>{k}</td>
                  <td className="num">{v === null ? "— (warm-up / unavailable)" : fmtNum(v, 4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted">
          Same values as GET /instruments/{id}/indicators for the last bar.{" "}
          <button className="link" onClick={() => navigate("data")}>
            Data Manager →
          </button>
        </p>
      </Diagnostics>
    </div>
  );
}
