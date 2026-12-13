import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useApp } from "../context";
import { useLoad } from "../hooks";
import { fmtDate, fmtInt, fmtNum, fmtPctPoints, fmtTs } from "../format";
import { CandleChart } from "../components/CandleChart";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, KindBadge, Loading } from "../components/ui";

const INTERVALS = ["1m", "5m", "1d", "1w"];

export function Market() {
  const { navigate } = useApp();
  const [interval, setInterval] = useState("1d");
  const [selected, setSelected] = useState<string>("");
  const summary = useLoad(() => api.marketSummary(interval), [interval]);

  const rows = summary.data?.rows ?? [];
  useEffect(() => {
    if (!selected && rows.length > 0) {
      setSelected(rows.find((r) => r.instrument_id === "005930")?.instrument_id ?? rows[0].instrument_id);
    }
  }, [rows, selected]);

  const bars = useLoad(
    () => (selected ? api.bars(selected, interval, 500) : Promise.resolve(null)),
    [selected, interval],
  );
  const indicators = useLoad(
    () => (selected ? api.indicators(selected, interval) : Promise.resolve(null)),
    [selected, interval],
  );

  const sel = rows.find((r) => r.instrument_id === selected);
  const barList = bars.data?.bars ?? [];

  const columns: Column<any>[] = useMemo(
    () => [
      { key: "instrument_id", label: "Code", value: (r) => r.instrument_id },
      { key: "name", label: "Name", value: (r) => r.name },
      { key: "market", label: "Market", value: (r) => r.market },
      { key: "sector", label: "Sector", value: (r) => r.sector },
      { key: "close", label: "Close", num: true, value: (r) => r.close, render: (r) => fmtInt(r.close) },
      {
        key: "change_pct", label: "Change", num: true, value: (r) => r.change_pct,
        render: (r) => fmtPctPoints(r.change_pct),
        cellClass: (r) => (r.change_pct === null || r.change_pct === undefined ? "" : r.change_pct >= 0 ? "up" : "down"),
      },
      { key: "volume", label: "Volume", num: true, value: (r) => r.volume, render: (r) => fmtInt(r.volume) },
      { key: "bars", label: "Bars", num: true, value: (r) => r.bars, render: (r) => fmtInt(r.bars) },
      { key: "bar_start", label: "Last bar", value: (r) => r.bar_start, render: (r) => fmtTs(r.bar_start) },
    ],
    [],
  );

  const ind = indicators.data;
  const indEntries: [string, any][] = ind?.indicators ? Object.entries(ind.indicators) : [];

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Market</strong>
        <KindBadge kind={summary.data?.data_kind} provider={summary.data?.provider} />
        {INTERVALS.map((iv) => (
          <button key={iv} className={interval === iv ? "primary" : ""} onClick={() => setInterval(iv)}>
            {iv}
          </button>
        ))}
        <span className="spacer" />
        <button onClick={() => { void summary.reload(); void bars.reload(); void indicators.reload(); }}>
          Refresh
        </button>
      </div>
      <ErrorBox error={summary.error} onRetry={() => void summary.reload()} />

      <Card title="Summary" sub={`${interval} · click a row to chart it`}>
        {summary.loading && !summary.data ? (
          <Loading />
        ) : rows.length === 0 && !summary.error ? (
          <div className="row">
            <Empty text="No market data yet — collect bars first." />
            <button onClick={() => navigate("data")}>Data Manager →</button>
          </div>
        ) : (
          <DataTable
            rows={rows}
            columns={columns}
            rowKey={(r) => r.instrument_id}
            searchPlaceholder="Search code / name / sector…"
            initialSort={{ key: "instrument_id", dir: 1 }}
            onRowClick={(r) => setSelected(r.instrument_id)}
            selectedKey={selected}
            maxHeight={300}
            emptyText="No instruments match the search."
          />
        )}
      </Card>

      <div className="grid chart-main" style={{ marginTop: 10 }}>
        <Card
          title={sel ? `${sel.instrument_id} ${sel.name}` : selected || "Chart"}
          sub={sel ? `${sel.market} · ${sel.sector} · ${interval}` : interval}
          right={
            sel ? (
              <span>
                <strong>{fmtInt(sel.close)}</strong>{" "}
                <span className={(sel.change_pct ?? 0) >= 0 ? "up" : "down"}>
                  {fmtPctPoints(sel.change_pct)}
                </span>
                <span className="muted"> · {fmtDate(sel.bar_start)}</span>
              </span>
            ) : undefined
          }
        >
          <ErrorBox error={bars.error} onRetry={() => void bars.reload()} />
          {bars.loading && barList.length === 0 ? (
            <Loading />
          ) : barList.length === 0 ? (
            <div className="row">
              <Empty text={`No ${interval} bars for ${selected || "—"} yet.`} />
              <button onClick={() => navigate("data")}>Collect data →</button>
            </div>
          ) : (
            <>
              <CandleChart bars={barList} height={360} />
              <p className="muted" style={{ margin: "4px 0 0" }}>
                Candles + volume · MA20 (amber) / MA60 (purple) · {barList.length} bars ·{" "}
                {barList[0].provider} ({barList[0].data_kind}) · dataset {barList[0].dataset_id}
              </p>
            </>
          )}
        </Card>

        <Card title="Indicators" sub={ind ? `${ind.bars_used} bars · ${ind.provider}` : "latest values"}>
          <ErrorBox error={indicators.error} onRetry={() => void indicators.reload()} />
          {indicators.loading && !ind ? (
            <Loading />
          ) : indEntries.length === 0 ? (
            <Empty text="No indicator values (insufficient bars / warm-up)." />
          ) : (
            <div className="table-wrap" style={{ maxHeight: 400 }}>
              <table>
                <thead>
                  <tr><th>Indicator</th><th className="num">Value</th><th className="num">Warmup</th></tr>
                </thead>
                <tbody>
                  {indEntries.map(([name, v]) => (
                    <tr key={name} title={ind.specs?.[name]?.definition ?? ""}>
                      <td>{name}</td>
                      <td className="num">
                        {typeof v === "number" ? fmtNum(v, 4) : v === null || v === undefined ? "— (warm-up)" : JSON.stringify(v)}
                      </td>
                      <td className="num">{ind.specs?.[name]?.warmup ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="muted">Server-computed (Feature Engine). Definitions in Research.</p>
        </Card>
      </div>

      <Card title="Recent bars" style={{ marginTop: 10 }}>
        {barList.length === 0 ? (
          <Empty text="No bars loaded." />
        ) : (
          <div className="table-wrap" style={{ maxHeight: 300 }}>
            <table>
              <thead>
                <tr>
                  <th>Bar start</th><th className="num">Open</th><th className="num">High</th>
                  <th className="num">Low</th><th className="num">Close</th>
                  <th className="num">Volume</th><th>Provider</th><th>Dataset</th>
                </tr>
              </thead>
              <tbody>
                {barList.slice(-20).reverse().map((b) => (
                  <tr key={`${b.bar_start}-${b.dataset_id}`}>
                    <td>{fmtTs(b.bar_start)}</td>
                    <td className="num">{fmtInt(b.open)}</td>
                    <td className="num">{fmtInt(b.high)}</td>
                    <td className="num">{fmtInt(b.low)}</td>
                    <td className="num">{fmtInt(b.close)}</td>
                    <td className="num">{fmtInt(b.volume)}</td>
                    <td>{b.provider} ({b.data_kind})</td>
                    <td>{b.dataset_id}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
