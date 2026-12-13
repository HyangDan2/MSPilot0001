import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useApp } from "../context";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { ErrorBox, KindBadge, StateBadge } from "../components/ui";
import { DetailDrawer, Diagnostics, Kpi, useConvention, useInstruments } from "../components/viz";
import { useQuery } from "../state/query";
import { ChartFrame } from "../visualization/core/ChartFrame";
import { EChart } from "../visualization/core/EChart";
import { C } from "../visualization/core/theme";
import { equityDrawdownOption, exposureOption } from "../visualization/performance/performance";
import { allocationOption, eventTimelineOption, pnlContributionOption, positionTreemapOption } from "../visualization/portfolio/portfolio";

const PAPER_EVENTS = ["paper.filled", "paper.orders_created"];

/** Paper Trading: virtual accounts only. There is no real order API in
 *  this system and this page adds none. Every chart is drawn from the
 *  account's stored valuations / fills / orders. */
export function PaperPage() {
  const { settings } = useApp();
  const conv = useConvention();
  const inst = useInstruments();
  const accounts = useQuery("paper-accounts", () => api.paperAccounts(), { refreshOn: PAPER_EVENTS });
  const [selected, setSelected] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [drawer, setDrawer] = useState<"" | "account" | "order">("");
  const [name, setName] = useState("paper-1");
  const [capital, setCapital] = useState("10000000");
  const [provider, setProvider] = useState("");
  const [instrument, setInstrument] = useState("005930");
  const [side, setSide] = useState("BUY");
  const [qty, setQty] = useState("10");

  const list: any[] = accounts.data ?? [];
  useEffect(() => {
    if ((!selected || !list.some((a) => a.account_id === selected)) && list.length) setSelected(list[0].account_id);
  }, [list, selected]);
  useEffect(() => {
    if (!provider && settings) setProvider(settings.active_provider);
  }, [settings, provider]);

  const k = selected || null;
  const account = useQuery(k && `paper-acct:${k}`, () => api.paperAccount(selected), { refreshOn: PAPER_EVENTS });
  const orders = useQuery(k && `paper-orders:${k}`, () => api.paperOrders(selected), { refreshOn: PAPER_EVENTS });
  const fills = useQuery(k && `paper-fills:${k}`, () => api.paperFills(selected), { refreshOn: PAPER_EVENTS });
  const an = useQuery(k && `paper-analytics:${k}`, (s) => api.paperAnalytics(selected, s), { refreshOn: PAPER_EVENTS });
  const acct: any = account.data;
  const a: any = an.data;

  const refreshAll = () => {
    accounts.reload();
    account.reload();
    orders.reload();
    fills.reload();
    an.reload();
  };
  const act = async (fn: () => Promise<any>, ok: string) => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const out = await fn();
      setMsg(ok);
      if (out?.account_id !== undefined && out.account_id !== selected) setSelected(out.account_id);
      refreshAll();
      return out;
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const ts: string[] = a?.timestamps ?? [];
  const equityOpt = useMemo(
    () => (ts.length ? equityDrawdownOption([{ name: "equity", timestamps: ts, values: a.equity, color: C.text }], [{ name: "drawdown", timestamps: ts, values: a.drawdown }], { convention: conv }) : null),
    [a, conv, ts],
  );
  const allocOpt = useMemo(() => (ts.length ? allocationOption(ts, a.cash, a.positions_value) : null), [a, ts]);
  const expOpt = useMemo(() => (ts.length ? exposureOption(ts, a.exposure) : null), [a, ts]);
  const positions: any[] = acct?.positions ?? [];
  const treeOpt = useMemo(
    () =>
      positions.length
        ? positionTreemapOption(
            positions.map((p) => ({ instrument_id: p.instrument_id, name: inst.data?.find((i) => i.instrument_id === p.instrument_id)?.name, market_value: p.market_value, unrealized_pnl: p.unrealized_pnl })),
            conv,
          )
        : null,
    [positions, inst.data, conv],
  );
  const pnlOpt = useMemo(() => (a?.pnl_by_instrument?.length ? pnlContributionOption(a.pnl_by_instrument) : null), [a]);
  const eventsOpt = useMemo(() => (a?.events?.length ? eventTimelineOption(a.events, conv) : null), [a, conv]);
  const lastDd = a?.drawdown?.length ? Math.min(...a.drawdown.filter((x: number | null) => x !== null)) : null;

  const orderColumns: Column<any>[] = useMemo(
    () => [
      { key: "instrument_id", label: "Instrument", value: (o) => o.instrument_id },
      { key: "side", label: "Side", value: (o) => o.side },
      { key: "quantity", label: "Qty", num: true, value: (o) => o.quantity, render: (o) => fmtInt(o.quantity) },
      { key: "filled_quantity", label: "Filled", num: true, value: (o) => o.filled_quantity, render: (o) => fmtInt(o.filled_quantity) },
      { key: "status", label: "Status", value: (o) => o.status, render: (o) => <StateBadge state={o.status} /> },
      { key: "source", label: "Source", value: (o) => o.source },
      { key: "created_at", label: "Created", value: (o) => o.created_at, render: (o) => fmtTs(o.created_at) },
      {
        key: "actions",
        label: "",
        sortable: false,
        value: () => "",
        render: (o) =>
          ["pending", "open", "partially_filled"].includes(String(o.status)) ? (
            <button
              disabled={busy}
              onClick={(e) => {
                e.stopPropagation();
                void act(() => api.cancelPaperOrder(selected, o.order_id), "order cancelled");
              }}
            >
              Cancel
            </button>
          ) : null,
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [selected, busy],
  );
  const fillColumns: Column<any>[] = useMemo(
    () => [
      { key: "ts", label: "Time", value: (f) => f.ts, render: (f) => fmtTs(f.ts) },
      { key: "instrument_id", label: "Instrument", value: (f) => f.instrument_id },
      { key: "side", label: "Side", value: (f) => f.side },
      { key: "price", label: "Price", num: true, value: (f) => f.price, render: (f) => fmtInt(f.price) },
      { key: "quantity", label: "Qty", num: true, value: (f) => f.quantity, render: (f) => fmtInt(f.quantity) },
      { key: "fees", label: "Fee+Tax", num: true, value: (f) => (f.commission ?? 0) + (f.tax ?? 0), render: (f) => fmtInt(Math.round((f.commission ?? 0) + (f.tax ?? 0))) },
      { key: "realized_pnl", label: "Realized", num: true, value: (f) => f.realized_pnl, render: (f) => (f.realized_pnl === null || f.realized_pnl === undefined ? "—" : fmtInt(Math.round(f.realized_pnl))) },
    ],
    [],
  );
  const posColumns: Column<any>[] = [
    { key: "instrument_id", label: "Instrument", value: (p) => p.instrument_id },
    { key: "quantity", label: "Qty", num: true, value: (p) => p.quantity, render: (p) => fmtInt(p.quantity) },
    { key: "avg", label: "Avg entry", num: true, value: (p) => p.avg_entry_price, render: (p) => fmtNum(p.avg_entry_price, 0) },
    { key: "last", label: "Last", num: true, value: (p) => p.last_price, render: (p) => fmtInt(p.last_price) },
    { key: "mv", label: "Value", num: true, value: (p) => p.market_value, render: (p) => fmtInt(p.market_value) },
    { key: "u", label: "Unrealized", num: true, value: (p) => p.unrealized_pnl, render: (p) => fmtInt(p.unrealized_pnl) },
  ];
  const providerOptions = settings?.providers.map((p) => p.provider) ?? ["mock"];
  const noValuations = a && !ts.length ? "No valuations yet. Place an order, then Process latest bars." : null;

  return (
    <div className="page stack" data-testid="page-paper">
      <div className="wsbar" data-testid="workspace-bar">
        <strong style={{ fontSize: 15 }}>Paper Trading</strong>
        <KindBadge kind={acct?.data_kind ?? settings?.data_kind} provider={acct?.provider} />
        <span className="badge warn" data-testid="paper-virtual">VIRTUAL ACCOUNT · no real orders</span>
        <span className="lbl">Account</span>
        <select value={selected} onChange={(e) => setSelected(e.target.value)} data-testid="paper-account" aria-label="paper account">
          {!list.length && <option value="">—</option>}
          {list.map((x) => (
            <option key={x.account_id} value={x.account_id}>
              {x.name} ({x.data_kind}, {x.status})
            </option>
          ))}
        </select>
        <span className="spacer" />
        <button onClick={() => setDrawer("account")}>Accounts</button>
        <button className="primary" disabled={!selected} onClick={() => setDrawer("order")} data-testid="paper-order-open">
          New order
        </button>
        <button disabled={busy || !selected} onClick={() => void act(() => api.paperProcess(selected), "processed latest bars")}>
          Process latest bars
        </button>
        {acct &&
          (acct.status === "active" ? (
            <button className="danger" disabled={busy} onClick={() => void act(() => api.paperEmergencyStop(selected), "emergency stop engaged")}>
              Emergency stop
            </button>
          ) : (
            <button disabled={busy} onClick={() => void act(() => api.paperResume(selected), "resumed")}>
              Resume
            </button>
          ))}
        {acct && (
          <button disabled={busy} onClick={() => void act(() => api.paperAutoTrade(selected, !acct.auto_trade_enabled), "auto-trade toggled")}>
            Auto-trade {acct.auto_trade_enabled ? "ON → off" : "OFF → on"}
          </button>
        )}
      </div>
      <ErrorBox error={accounts.error} onRetry={() => accounts.reload()} />
      <ErrorBox error={err} />
      {msg && <div className="ok-box">{msg}</div>}
      {accounts.data && !list.length && (
        <div className="empty">
          No paper accounts yet. <button onClick={() => setDrawer("account")}>Create one</button>
        </div>
      )}

      {selected && (
        <>
          <div className="kpis" data-testid="paper-kpis">
            <Kpi label="Equity" value={acct ? fmtInt(acct.equity) : "—"} sub={acct ? `initial ${fmtInt(acct.initial_cash)} KRW` : ""} />
            <Kpi label="Return" value={fmtPct(acct?.total_return)} tone={acct?.total_return == null ? "" : acct.total_return >= 0 ? "up" : "down"} sub="virtual" />
            <Kpi label="Cash · invested" value={acct ? `${fmtInt(acct.cash)} · ${fmtInt(acct.positions_value)}` : "—"} sub="KRW" />
            <Kpi label="Realized · unrealized" value={a ? `${a.realized_total === null ? "—" : fmtInt(Math.round(a.realized_total))} · ${a.unrealized_total === null ? "—" : fmtInt(Math.round(a.unrealized_total))}` : "—"} sub="KRW" />
            <Kpi label="Max drawdown" value={lastDd === null ? "—" : fmtPct(lastDd)} sub={`${ts.length} valuations`} />
            <Kpi label="Status" value={acct?.status ?? "—"} sub={acct ? `auto-trade ${acct.auto_trade_enabled ? "ON" : "OFF"} · caps ${fmtPct(acct.max_position_pct, 0)}/${fmtPct(acct.max_exposure_pct, 0)}` : ""} />
          </div>

          <ChartFrame title="Equity & drawdown" unit="KRW · fraction below peak · KST" kind={a?.data_kind} source={a?.source} loading={an.loading} error={an.error} empty={noValuations} testId="chart-paper-equity">
            <EChart option={equityOpt} identity={`peq|${an.dataKey}`} height={300} summary="paper account equity and drawdown" testId="paper-equity" group="paper" />
          </ChartFrame>
          <div className="grid c2">
            <ChartFrame title="Cash vs invested" unit="KRW, stacked" loading={an.loading} empty={noValuations} testId="chart-paper-alloc">
              <EChart option={allocOpt} identity={`pal|${an.dataKey}`} height={240} summary="cash and invested value" testId="paper-alloc" group="paper" />
            </ChartFrame>
            <ChartFrame title="Exposure" unit="positions value / equity" loading={an.loading} empty={noValuations} testId="chart-paper-exposure">
              <EChart option={expOpt} identity={`pex|${an.dataKey}`} height={240} summary="exposure history" testId="paper-exposure" group="paper" />
            </ChartFrame>
            <ChartFrame title="Positions" unit="area = market value KRW, colour = unrealised P/L sign" loading={account.loading} empty={acct && !positions.length ? "No open positions." : null} testId="chart-paper-positions">
              <EChart option={treeOpt} identity={`ptm|${account.dataKey}`} height={260} summary="position treemap" testId="paper-positions" />
            </ChartFrame>
            <ChartFrame title="P/L contribution" unit="KRW · realised from fills, unrealised from positions" loading={an.loading} empty={a && !a.pnl_by_instrument?.length ? "No P/L yet." : null} testId="chart-paper-pnl">
              <EChart option={pnlOpt} identity={`ppl|${an.dataKey}`} height={260} summary="realised and unrealised P/L by instrument" testId="paper-pnl" />
            </ChartFrame>
          </div>
          <ChartFrame title="Orders & fills timeline" unit="order created_at · fill ts · KST" loading={an.loading} empty={a && !a.events?.length ? "No orders or fills yet." : null} testId="chart-paper-events">
            <EChart option={eventsOpt} identity={`pev|${an.dataKey}`} height={220} summary="order and fill timeline" testId="paper-events" />
          </ChartFrame>

          <div className="grid c2">
            <ChartFrame title="Orders" unit={`${(orders.data ?? []).length}`} loading={orders.loading} error={orders.error} testId="paper-orders">
              <DataTable rows={orders.data ?? []} columns={orderColumns} rowKey={(o) => o.order_id} hideSearch maxHeight={240} emptyText="No orders." />
            </ChartFrame>
            <ChartFrame title="Fills" unit={`${(fills.data ?? []).length}`} loading={fills.loading} error={fills.error} testId="paper-fills">
              <DataTable rows={fills.data ?? []} columns={fillColumns} rowKey={(f) => f.fill_id} searchPlaceholder="Search fills…" maxHeight={240} emptyText="No fills yet." />
            </ChartFrame>
          </div>
          <Diagnostics title={`Positions table (${positions.length})`}>
            <DataTable rows={positions} columns={posColumns} rowKey={(p) => p.instrument_id} hideSearch maxHeight={260} emptyText="No positions." />
          </Diagnostics>
        </>
      )}

      {drawer === "account" && (
        <DetailDrawer title="Paper accounts" onClose={() => setDrawer("")}>
          <div className="row">
            <input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 120 }} placeholder="account name" aria-label="account name" />
            <label>
              Capital <input value={capital} onChange={(e) => setCapital(e.target.value)} inputMode="numeric" style={{ width: 110 }} />
            </label>
            <label>
              Provider{" "}
              <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                {providerOptions.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </label>
            <button
              className="primary"
              disabled={busy || !name}
              onClick={() =>
                void act(() => api.createPaperAccount({ name, provider: provider || undefined, initial_cash: Number(capital) || 10000000, max_position_pct: 0.4, max_exposure_pct: 1.0 }), "account created")
              }
            >
              Create account
            </button>
          </div>
          {selected && (
            <p>
              <button
                className="danger"
                disabled={busy}
                onClick={() => {
                  if (window.confirm("Delete this paper account and its history?")) {
                    void act(async () => {
                      await api.deletePaperAccount(selected);
                      return { account_id: "" };
                    }, "account deleted");
                  }
                }}
              >
                Delete selected account
              </button>
            </p>
          )}
          <p className="muted">Virtual accounts only. Fills use commission + sell tax + slippage on stored bars. Auto-trade is explicit opt-in and always respects alpha abstention.</p>
        </DetailDrawer>
      )}
      {drawer === "order" && (
        <DetailDrawer title="New paper order (virtual)" onClose={() => setDrawer("")}>
          <div className="row">
            <select value={instrument} onChange={(e) => setInstrument(e.target.value)} aria-label="instrument">
              {(inst.data ?? []).map((i) => (
                <option key={i.instrument_id} value={i.instrument_id}>
                  {i.instrument_id} {i.name}
                </option>
              ))}
              {!inst.data && <option value="005930">005930</option>}
            </select>
            <select value={side} onChange={(e) => setSide(e.target.value)} aria-label="side">
              <option>BUY</option>
              <option>SELL</option>
            </select>
            <input value={qty} onChange={(e) => setQty(e.target.value)} inputMode="numeric" style={{ width: 70 }} aria-label="quantity" />
            <button
              className="primary"
              data-testid="paper-place"
              disabled={busy || !(Number(qty) > 0)}
              onClick={() => void act(() => api.paperOrder(selected, { instrument_id: instrument, side, quantity: Number(qty) }), "order placed (fills on next processed bar)")}
            >
              Place
            </button>
          </div>
          <p className="muted">Risk caps enforced server-side: cash incl. fees, position/exposure caps, no short selling. This places a virtual order only.</p>
        </DetailDrawer>
      )}
    </div>
  );
}
