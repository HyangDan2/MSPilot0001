import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useLoad } from "../hooks";
import { errText, fmtInt, fmtNum } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, KindBadge, Kv, Loading } from "../components/ui";

/** Research: every number is server-computed (regime / indicators /
 *  descriptive statistics / correlation). The frontend only renders. */
export function Research() {
  const instruments = useLoad(() => api.instruments());
  const [instrument, setInstrument] = useState("005930");
  const [interval, setInterval] = useState("1d");

  const regime = useLoad(() => api.regime(instrument, interval), [instrument, interval]);
  const indicators = useLoad(() => api.indicators(instrument, interval), [instrument, interval]);
  const descriptive = useLoad(() => api.descriptive(instrument, interval), [instrument, interval]);

  // Correlation selection (default: first five instruments).
  const [corrSel, setCorrSel] = useState<string[]>([]);
  const [corrInterval, setCorrInterval] = useState("1d");
  const [corrLimit, setCorrLimit] = useState("250");
  const [corrBusy, setCorrBusy] = useState(false);
  const [corrErr, setCorrErr] = useState("");
  const [corr, setCorr] = useState<any>(null);
  useEffect(() => {
    if (corrSel.length === 0 && instruments.data && instruments.data.length > 0) {
      setCorrSel(instruments.data.slice(0, 5).map((i) => i.instrument_id));
    }
  }, [instruments.data, corrSel.length]);

  const runCorrelation = async () => {
    setCorrBusy(true);
    setCorrErr("");
    try {
      setCorr(await api.correlation(corrSel, corrInterval, Number(corrLimit) || 250));
    } catch (e) {
      setCorrErr(errText(e));
      setCorr(null);
    } finally {
      setCorrBusy(false);
    }
  };

  const ind = indicators.data;
  const indRows = useMemo(
    () =>
      ind?.indicators
        ? Object.entries(ind.indicators).map(([name, value]) => ({
            name,
            value: typeof value === "number" ? value : null,
            raw: value,
            definition: ind.specs?.[name]?.definition ?? "",
            warmup: ind.specs?.[name]?.warmup ?? null,
          }))
        : [],
    [ind],
  );
  const indColumns: Column<any>[] = useMemo(
    () => [
      { key: "name", label: "Indicator", value: (r) => r.name },
      {
        key: "value", label: "Value", num: true, value: (r) => r.value,
        render: (r) => (r.value !== null ? fmtNum(r.value, 4) : r.raw == null ? "— (warm-up)" : JSON.stringify(r.raw)),
      },
      { key: "warmup", label: "Warmup", num: true, value: (r) => r.warmup },
      {
        key: "definition", label: "Definition", value: (r) => r.definition,
        render: (r) => <span className="wrap">{r.definition || "—"}</span>,
      },
    ],
    [],
  );

  const desc = descriptive.data;
  const descEntries: [string, any][] = desc?.returns ? Object.entries(desc.returns) : [];
  const distEntries: [string, any][] = desc?.distribution
    ? Object.entries(desc.distribution)
    : [];
  const rg = regime.data;

  const heatBg = (v: number | null) => {
    if (v === null || v === undefined) return undefined;
    const a = Math.min(1, Math.abs(v)) * 0.75;
    return v >= 0 ? `rgba(200,30,30,${a})` : `rgba(30,111,217,${a})`;
  };

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Research</strong>
        <select value={instrument} onChange={(e) => setInstrument(e.target.value)}>
          {(instruments.data ?? []).map((i) => (
            <option key={i.instrument_id} value={i.instrument_id}>
              {i.instrument_id} {i.name}
            </option>
          ))}
          {!instruments.data && <option value="005930">005930</option>}
        </select>
        {["1m", "5m", "1d"].map((iv) => (
          <button key={iv} className={interval === iv ? "primary" : ""} onClick={() => setInterval(iv)}>
            {iv}
          </button>
        ))}
        <span className="muted">All statistics are computed on the server.</span>
        <span className="spacer" />
        <button onClick={() => { void regime.reload(); void indicators.reload(); void descriptive.reload(); }}>
          Refresh
        </button>
      </div>
      <ErrorBox error={instruments.error} onRetry={() => void instruments.reload()} />

      <div className="grid c2">
        <Card
          title="Market regime"
          sub={rg ? `${rg.instrument_id} · ${rg.interval} · ${rg.provider}` : ""}
          right={rg ? <KindBadge kind={rg.data_kind} /> : undefined}
        >
          <ErrorBox error={regime.error} onRetry={() => void regime.reload()} />
          {regime.loading && !rg ? (
            <Loading />
          ) : rg ? (
            <>
              <div className="big">{rg.regime ?? "—"}</div>
              <p className="muted" style={{ margin: "4px 0 8px" }}>
                {rg.rationale ?? ""}
                {rg.config_version ? ` · config ${rg.config_version}` : ""}
              </p>
              {rg.inputs && Object.keys(rg.inputs).length > 0 ? (
                <Kv
                  items={Object.entries(rg.inputs).map(([k, v]) => [
                    k,
                    typeof v === "number" ? fmtNum(v, 4) : v === null ? "— (warm-up)" : String(v),
                  ])}
                />
              ) : (
                <Empty text="No regime inputs (insufficient bars)." />
              )}
            </>
          ) : (
            !regime.error && <Empty text="No regime data." />
          )}
        </Card>

        <Card
          title="Descriptive statistics"
          sub={desc ? `${desc.instrument_id} · ${desc.interval} · ${fmtInt(desc.bars)} bars` : "log returns"}
          right={desc ? <KindBadge kind={desc.data_kind} provider={desc.provider} /> : undefined}
        >
          <ErrorBox error={descriptive.error} onRetry={() => void descriptive.reload()} />
          {descriptive.loading && !desc ? (
            <Loading />
          ) : desc ? (
            <>
              {descEntries.length === 0 ? (
                <Empty text="No return statistics (insufficient bars)." />
              ) : (
                <div className="table-wrap" style={{ maxHeight: 300 }}>
                  <table>
                    <thead>
                      <tr><th>Statistic</th><th className="num">Value</th></tr>
                    </thead>
                    <tbody>
                      {descEntries.map(([k, v]) => (
                        <tr key={k}>
                          <td>{k}</td>
                          <td className="num">
                            {typeof v === "number" ? fmtNum(v, 6) : v === null ? "—" : JSON.stringify(v)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {distEntries.length > 0 && (
                <div className="table-wrap" style={{ maxHeight: 220, marginTop: 8 }}>
                  <table>
                    <thead>
                      <tr><th>Distribution</th><th className="num">Value</th></tr>
                    </thead>
                    <tbody>
                      {distEntries.map(([k, v]) => (
                        <tr key={k}>
                          <td>{k}</td>
                          <td className="num">
                            {typeof v === "number" ? fmtNum(v, 6) : v === null ? "—" : JSON.stringify(v)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {desc.note && <p className="muted">{desc.note}</p>}
            </>
          ) : (
            !descriptive.error && <Empty text="No descriptive statistics." />
          )}
        </Card>
      </div>

      <Card
        title="Indicators"
        sub={ind ? `${ind.instrument_id} · ${ind.interval} · ${ind.bars_used} bars · ${ind.provider}` : ""}
        right={ind ? <KindBadge kind={ind.data_kind} /> : undefined}
        style={{ marginTop: 10 }}
      >
        <ErrorBox error={indicators.error} onRetry={() => void indicators.reload()} />
        {indicators.loading && !ind ? (
          <Loading />
        ) : indRows.length === 0 ? (
          !indicators.error && <Empty text="No indicators (insufficient bars)." />
        ) : (
          <DataTable
            rows={indRows}
            columns={indColumns}
            rowKey={(r) => r.name}
            searchPlaceholder="Search indicator / definition…"
            maxHeight={420}
            emptyText="No indicators match."
          />
        )}
      </Card>

      <Card title="Correlation matrix" sub="server-computed on aligned returns" style={{ marginTop: 10 }}>
        <div className="row">
          {(instruments.data ?? []).map((i) => (
            <label key={i.instrument_id}>
              <input
                type="checkbox"
                checked={corrSel.includes(i.instrument_id)}
                onChange={(e) =>
                  setCorrSel((s) =>
                    e.target.checked ? [...s, i.instrument_id] : s.filter((x) => x !== i.instrument_id),
                  )
                }
              />
              {i.instrument_id}
            </label>
          ))}
        </div>
        <div className="row" style={{ marginTop: 8 }}>
          <select value={corrInterval} onChange={(e) => setCorrInterval(e.target.value)}>
            {["1m", "5m", "1d"].map((iv) => (
              <option key={iv} value={iv}>{iv}</option>
            ))}
          </select>
          <label>
            Limit{" "}
            <input
              value={corrLimit}
              onChange={(e) => setCorrLimit(e.target.value)}
              inputMode="numeric"
              style={{ width: 70 }}
            />
          </label>
          <button className="primary" onClick={runCorrelation} disabled={corrBusy || corrSel.length < 2}>
            {corrBusy ? "Computing…" : "Compute correlation"}
          </button>
          {corrSel.length < 2 && <span className="muted">Select at least 2 instruments.</span>}
          {corr && (
            <span className="muted">
              {corr.observations} observations · {corr.interval} ·{" "}
              <KindBadge kind={corr.data_kind} provider={corr.provider} />
            </span>
          )}
        </div>
        <ErrorBox error={corrErr} />
        {corr ? (
          <div className="table-wrap" style={{ marginTop: 8 }}>
            <table className="heat">
              <thead>
                <tr>
                  <th></th>
                  {corr.instrument_ids.map((id: string) => (
                    <th key={id}>{id}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {corr.instrument_ids.map((id: string, i: number) => (
                  <tr key={id}>
                    <th>{id}</th>
                    {corr.instrument_ids.map((_: string, j: number) => {
                      const v = corr.matrix?.[i]?.[j] ?? null;
                      return (
                        <td
                          key={j}
                          style={{
                            background: heatBg(v),
                            color: v !== null && Math.abs(v) > 0.55 ? "#fff" : undefined,
                          }}
                        >
                          {v === null ? "—" : v.toFixed(2)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          !corrErr && <Empty text="Pick instruments and compute — the matrix is calculated on the server." />
        )}
      </Card>
    </div>
  );
}
