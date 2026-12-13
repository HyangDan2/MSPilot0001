import { useMemo, useState } from "react";
import { api } from "../api";
import { fmtNum, fmtTs } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Kpi, useInstruments } from "../components/viz";
import { useQuery } from "../state/query";
import { useWorkspace } from "../state/workspace";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { binValues } from "../visualization/statistical/bins";
import { barRankOption, categoryBarOption, histogramOption, scatterOption } from "../visualization/statistical/stats";

const pct = (v: number) => `${(v * 100).toFixed(1)}%`;

export function Screener() {
  const { sel, set, go } = useWorkspace();
  const inst = useInstruments();
  const strategies = useQuery("strategies", () => api.strategies());
  const strategy = sel.strategy;
  const ranking = useQuery(`ranking:${strategy}`, () => api.ranking(strategy), { refreshOn: ["backtest.completed", "strategy.evaluated"] });
  const rr = useQuery(`risk-return:1d`, (s) => api.riskReturn("1d", 250, s), { refreshOn: ["collection.completed"] });
  const [signal, setSignal] = useState("ALL");
  const [minScore, setMinScore] = useState("");
  const [market, setMarket] = useState("ALL");

  const all: any[] = ranking.data ?? [];
  // Rankings are stored per dataset; two datasets are never mixed in one view.
  const datasets = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of all) {
      const prev = m.get(r.dataset_id);
      if (!prev || String(r.decision_at) > prev) m.set(r.dataset_id, String(r.decision_at));
    }
    return [...m.entries()].sort((a, b) => (a[1] < b[1] ? 1 : -1)).map(([d]) => d);
  }, [all]);
  const dataset = sel.dataset && datasets.includes(sel.dataset) ? sel.dataset : (datasets[0] ?? "");
  const meta = useMemo(() => new Map((inst.data ?? []).map((i) => [i.instrument_id, i])), [inst.data]);
  const rows = useMemo(
    () =>
      all
        .filter((r) => r.dataset_id === dataset)
        .map((r) => ({
          ...r,
          name: meta.get(r.instrument_id)?.name ?? r.instrument_id,
          market: meta.get(r.instrument_id)?.market ?? "—",
          sector: meta.get(r.instrument_id)?.sector ?? "—",
        })),
    [all, dataset, meta],
  );
  const signals = useMemo(() => [...new Set(rows.map((r) => r.signal).filter(Boolean))].sort() as string[], [rows]);
  const markets = useMemo(() => [...new Set(rows.map((r) => r.market))].sort(), [rows]);
  const filtered = useMemo(
    () =>
      rows.filter(
        (r) =>
          (signal === "ALL" || r.signal === signal) &&
          (market === "ALL" || r.market === market) &&
          (minScore === "" || (typeof r.score === "number" && r.score >= Number(minScore))),
      ),
    [rows, signal, market, minScore],
  );
  const highlight = useMemo(() => new Set(filtered.map((r) => r.instrument_id)), [filtered]);

  // Risk/return comes from the Statistical Engine, never from the score.
  const rrPoints = useMemo(() => {
    const inRanking = new Set(rows.map((r) => r.instrument_id));
    return ((rr.data?.rows as any[]) ?? [])
      .filter((r) => !rows.length || inRanking.has(r.instrument_id))
      .map((r) => ({ id: r.instrument_id, name: r.name ?? r.instrument_id, x: r.ann_volatility, y: r.ann_return, group: r.market }));
  }, [rr.data, rows]);
  const rrMissing = rrPoints.filter((p) => p.x === null || p.y === null).length;
  const scatter = useMemo(
    () =>
      rrPoints.length
        ? scatterOption(rrPoints, { xName: "annualised volatility", yName: "annualised mean log return", xFmt: pct, yFmt: pct, selected: sel.instrument, highlight, zeroLines: true })
        : null,
    [rrPoints, sel.instrument, highlight],
  );

  const scoreBins = useMemo(() => binValues(rows.map((r) => r.score), 10), [rows]);
  const scoreHist = useMemo(() => (scoreBins.n ? histogramOption(scoreBins, { unit: "raw", name: "score" }) : null), [scoreBins]);

  const topBottom = useMemo(() => {
    const sorted = filtered.filter((r) => typeof r.score === "number").sort((a, b) => b.score - a.score);
    return sorted.length > 16 ? [...sorted.slice(0, 8), ...sorted.slice(-8)] : sorted;
  }, [filtered]);
  const rankOpt = useMemo(
    () =>
      topBottom.length
        ? barRankOption(
            topBottom.map((r) => ({ name: `${r.instrument_id} ${r.name}`.slice(0, 14), value: r.score, id: r.instrument_id })),
            { unit: "score", fmt: (v) => v.toFixed(1), selected: sel.instrument },
          )
        : null,
    [topBottom, sel.instrument],
  );

  const sectors = useMemo(() => [...new Set(filtered.map((r) => r.sector))].sort(), [filtered]);
  const sectorOpt = useMemo(
    () =>
      sectors.length
        ? categoryBarOption(
            sectors,
            (signals.length ? signals : ["—"]).map((s) => ({
              name: s,
              stack: "sig",
              data: sectors.map((sec) => filtered.filter((r) => r.sector === sec && (r.signal ?? "—") === s).length),
            })),
            { unit: "instruments", rotate: sectors.length > 6 ? 30 : 0 },
          )
        : null,
    [sectors, signals, filtered],
  );

  const pick = (id?: string) => {
    if (id) set({ instrument: id, dataset });
  };
  const clickPoint = useMemo(() => ({ click: (p: any) => pick(p?.value?.[3] ?? p?.data?.id) }), [dataset]); // eslint-disable-line react-hooks/exhaustive-deps

  const columns: Column<any>[] = useMemo(
    () => [
      { key: "rank", label: "#", num: true, value: (r) => r.rank },
      { key: "instrument_id", label: "Code", value: (r) => r.instrument_id },
      { key: "name", label: "Name", value: (r) => r.name },
      { key: "market", label: "Market", value: (r) => r.market },
      { key: "sector", label: "Sector", value: (r) => r.sector },
      { key: "signal", label: "Signal", value: (r) => r.signal },
      { key: "score", label: "Score", num: true, value: (r) => r.score, render: (r) => fmtNum(r.score) },
      {
        key: "rationale",
        label: "Rationale",
        value: (r) => r.rationale,
        render: (r) => (
          <span className="wrap" title={r.rationale ?? ""}>
            {String(r.rationale ?? "—").slice(0, 60)}
          </span>
        ),
      },
      { key: "decision_at", label: "Evaluated", value: (r) => r.decision_at, render: (r) => fmtTs(r.decision_at) },
    ],
    [],
  );

  const strat = (strategies.data ?? []).find((s) => s.strategy_id === strategy);
  const counts = signals.map((s) => `${s} ${rows.filter((r) => r.signal === s).length}`).join(" · ");

  return (
    <div className="page stack" data-testid="page-screener">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Screener</strong>
        <span className="lbl">Strategy</span>
        <select
          data-testid="screener-strategy"
          value={strategy}
          onChange={(e) => {
            set({ strategy: e.target.value, dataset: "" });
            setSignal("ALL");
          }}
        >
          {!strategies.data?.some((s) => s.strategy_id === strategy) && <option value={strategy}>{strategy}</option>}
          {(strategies.data ?? []).map((s) => (
            <option key={s.strategy_id} value={s.strategy_id}>
              {s.name} ({s.strategy_id}
              {s.policy ? ` · ${s.policy}` : ""})
            </option>
          ))}
        </select>
        <span className="lbl">Dataset</span>
        <select data-testid="screener-dataset" value={dataset} onChange={(e) => set({ dataset: e.target.value })}>
          {datasets.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
          {!datasets.length && <option value="">—</option>}
        </select>
        <span className="lbl">Market</span>
        <select value={market} onChange={(e) => setMarket(e.target.value)} aria-label="market filter">
          <option value="ALL">all</option>
          {markets.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
        <span className="lbl">Signal</span>
        <select value={signal} onChange={(e) => setSignal(e.target.value)} aria-label="signal filter" data-testid="screener-signal">
          <option value="ALL">all</option>
          {signals.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <input placeholder="min score" aria-label="minimum score" inputMode="decimal" value={minScore} onChange={(e) => setMinScore(e.target.value)} style={{ width: 84 }} />
        <span className="spacer" />
        <button onClick={() => go("market")}>Market →</button>
        <button onClick={() => go("research")}>Research →</button>
        <button onClick={() => ranking.reload()}>Refresh</button>
      </div>

      <div className="kpis" data-testid="screener-kpis">
        <Kpi label="Ranked" value={rows.length} sub={dataset || "no dataset"} />
        <Kpi label="Matching filters" value={filtered.length} sub="highlighted in charts" />
        <Kpi label="Signals" value={signals.length} sub={counts || "—"} />
        <Kpi label="Selected" value={sel.instrument} sub={meta.get(sel.instrument)?.name ?? ""} />
        <Kpi label="Policy" value={strat?.policy ?? "—"} sub={strat?.version ? `v${strat.version}` : ""} />
      </div>

      {!ranking.loading && !ranking.error && ranking.data && rows.length === 0 && (
        <div className="row">
          <span className="muted">No ranking for {strategy} yet. Evaluate it in Strategy or run a backtest.</span>
          <button onClick={() => go("strategy")}>Strategy →</button>
        </div>
      )}

      <div className="grid c2">
        <ChartFrame
          title="Risk / return"
          unit="annualised, 1d log returns, last ≤250 bars"
          kind={rr.data?.data_kind}
          source={rr.data ? `Statistical Engine · ${rrPoints.length - rrMissing} plotted${rrMissing ? ` · ${rrMissing} with <10 returns not plotted` : ""}` : ""}
          loading={rr.loading}
          error={rr.error}
          empty={rr.data && rrPoints.length === 0 ? "No instruments with enough daily bars." : null}
          notes="x = stdev of daily log returns × √252, y = mean daily log return × 252. The score is never used for either axis. Faded points do not match the current filters; click a point to select it."
          testId="chart-screener-scatter"
        >
          <EChart option={scatter} identity={`rr|${rr.dataKey}|${dataset}`} height={320} summary="risk versus return scatter of ranked instruments" testId="screener-scatter" onEvents={clickPoint} />
        </ChartFrame>
        <ChartFrame
          title="Top / bottom by score"
          unit="score (ranking signal, not a probability)"
          loading={ranking.loading}
          error={ranking.error}
          empty={ranking.data && !topBottom.length ? "No scored rows for these filters." : null}
          testId="chart-screener-rank"
        >
          <EChart option={rankOpt} identity={`rank|${ranking.dataKey}|${dataset}`} height={320} summary="top and bottom instruments by score" testId="screener-rank" onEvents={clickPoint} />
        </ChartFrame>
        <ChartFrame
          title="Score distribution"
          unit="instruments per score bin"
          source={scoreBins.n ? `n=${scoreBins.n}${scoreBins.missing ? ` · ${scoreBins.missing} without score excluded` : ""}` : ""}
          loading={ranking.loading}
          empty={ranking.data && !scoreBins.n ? "No scores." : null}
          testId="chart-screener-hist"
        >
          <EChart option={scoreHist} identity={`hist|${ranking.dataKey}|${dataset}`} height={240} summary="histogram of ranking scores" testId="screener-hist" />
        </ChartFrame>
        <ChartFrame title="Sector × signal" unit="instruments matching filters" loading={ranking.loading} empty={ranking.data && !sectors.length ? "No rows." : null} testId="chart-screener-sector">
          <EChart option={sectorOpt} identity={`sector|${ranking.dataKey}|${dataset}|${signal}|${market}`} height={240} summary="sector distribution split by signal" testId="screener-sector" />
        </ChartFrame>
      </div>

      <ChartFrame title="Ranking" unit={dataset} testId="screener-table">
        <DataTable
          rows={filtered}
          columns={columns}
          rowKey={(r) => r.instrument_id}
          searchPlaceholder="Search code / name / rationale…"
          initialSort={{ key: "rank", dir: 1 }}
          onRowClick={(r) => pick(r.instrument_id)}
          selectedKey={sel.instrument}
          maxHeight={420}
          emptyText="No rows match the filters."
        />
      </ChartFrame>
    </div>
  );
}
