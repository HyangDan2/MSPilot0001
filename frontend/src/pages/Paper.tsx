import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useApp } from "../context";
import { useLoad, useSseEvent } from "../hooks";
import { errText, fmtInt, fmtNum, fmtPct, fmtTs } from "../format";
import { DataTable, type Column } from "../components/DataTable";
import { Card, Empty, ErrorBox, KindBadge, Loading, StateBadge } from "../components/ui";

/** Paper Trading: virtual accounts only — no real order API exists.
 *  Fills use commission + sell tax + slippage on stored bars. */
export function PaperPage() {
  const { settings } = useApp();
  const accounts = useLoad(() => api.paperAccounts());
  const instruments = useLoad(() => api.instruments());
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("paper-1");
  const [capital, setCapital] = useState("10000000");
  const [provider, setProvider] = useState("");
  const [instrument, setInstrument] = useState("005930");
  const [side, setSide] = useState("BUY");
  const [qty, setQty] = useState("10");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!selected && accounts.data && accounts.data.length > 0) {
      setSelected(accounts.data[0].account_id);
    }
  }, [accounts.data, selected]);
  useEffect(() => {
    if (!provider && settings) setProvider(settings.active_provider);
  }, [settings, provider]);

  const account = useLoad(
    () => (selected ? api.paperAccount(selected) : Promise.resolve(null)),
    [selected],
  );
  const orders = useLoad(
    () => (selected ? api.paperOrders(selected) : Promise.resolve([])),
    [selected],
  );
  const fills = useLoad(
    () => (selected ? api.paperFills(selected) : Promise.resolve([])),
    [selected],
  );
  const valuations = useLoad(
    () => (selected ? api.paperValuations(selected) : Promise.resolve([])),
    [selected],
  );

  const refreshAll = async () => {
    await Promise.all([
      accounts.reload(), account.reload(), orders.reload(),
      fills.reload(), valuations.reload(),
    ]);
  };

  // Live refresh when the server reports a paper fill/order.
  useSseEvent((type) => {
    if (type.startsWith("paper.")) void refreshAll();
  });

  const act = async (fn: () => Promise<any>, ok: string) => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const out = await fn();
      setMsg(ok);
      await accounts.reload();
      if (out?.account_id && out.account_id !== selected) setSelected(out.account_id);
      else await refreshAll();
      return out;
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const acct = account.data;
  const providerOptions = settings?.providers.map((p) => p.provider) ?? ["mock", "kis", "kiwoom", "krx", "dart"];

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
        key: "actions", label: "", sortable: false, value: () => "",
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
      {
        key: "fees", label: "Fee+Tax", num: true,
        value: (f) => (f.commission ?? 0) + (f.tax ?? 0),
        render: (f) => fmtInt(Math.round((f.commission ?? 0) + (f.tax ?? 0))),
      },
      { key: "realized_pnl", label: "Realized", num: true, value: (f) => f.realized_pnl, render: (f) => (f.realized_pnl === null || f.realized_pnl === undefined ? "—" : fmtInt(Math.round(f.realized_pnl))) },
    ],
    [],
  );

  return (
    <div className="page">
      <div className="row" style={{ marginBottom: 10 }}>
        <strong style={{ fontSize: 15 }}>Paper Trading</strong>
        <KindBadge kind={acct?.data_kind ?? settings?.data_kind} provider={acct?.provider} />
        <span className="badge gray">UNVERIFIED · virtual only</span>
        <span className="muted">
          No real order API exists in this system. Auto-trade is explicit
          opt-in and always respects alpha abstention.
        </span>
        <span className="spacer" />
        <button onClick={() => void refreshAll()}>Refresh</button>
      </div>
      <ErrorBox error={accounts.error} onRetry={() => void accounts.reload()} />
      <ErrorBox error={err} />
      {msg && <div className="ok-box">{msg}</div>}

      <Card title="Accounts">
        <div className="row">
          <input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 120 }} placeholder="account name" />
          <label>
            Capital{" "}
            <input value={capital} onChange={(e) => setCapital(e.target.value)} inputMode="numeric" style={{ width: 110 }} />
          </label>
          <label>
            Provider{" "}
            <select value={provider} onChange={(e) => setProvider(e.target.value)}>
              {providerOptions.map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
          </label>
          <button
            className="primary"
            disabled={busy || !name}
            onClick={() =>
              void act(
                () =>
                  api.createPaperAccount({
                    name,
                    provider: provider || undefined,
                    initial_cash: Number(capital) || 10000000,
                    max_position_pct: 0.4,
                    max_exposure_pct: 1.0,
                  }),
                "account created",
              )
            }
          >
            Create account
          </button>
          <select value={selected} onChange={(e) => setSelected(e.target.value)}>
            {(accounts.data ?? []).map((a) => (
              <option key={a.account_id} value={a.account_id}>
                {a.name} ({a.data_kind}, {a.status})
              </option>
            ))}
          </select>
          {selected && (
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
              Delete account
            </button>
          )}
        </div>
        {accounts.loading && !accounts.data && <Loading />}
        {accounts.data && accounts.data.length === 0 && (
          <Empty text="No paper accounts yet — create one above." />
        )}
      </Card>

      {selected && (
        <>
          <ErrorBox error={account.error} onRetry={() => void account.reload()} />
          {account.loading && !acct ? (
            <Loading />
          ) : acct ? (
            <>
              <div className="grid c3" style={{ marginTop: 10 }}>
                <Card title="Equity">
                  <div className="big">{fmtInt(acct.equity)} KRW</div>
                  <p className="muted">
                    cash {fmtInt(acct.cash)} · positions {fmtInt(acct.positions_value)} ·
                    return {fmtPct(acct.total_return)} · initial {fmtInt(acct.initial_cash)}
                  </p>
                </Card>
                <Card title="Status">
                  <div className="big">{acct.status}</div>
                  <p className="muted">
                    provider {acct.provider} · {acct.data_kind} · auto-trade{" "}
                    {acct.auto_trade_enabled ? "ON" : "OFF"} · caps position{" "}
                    {fmtPct(acct.max_position_pct, 0)} / exposure {fmtPct(acct.max_exposure_pct, 0)}
                  </p>
                  <div className="row">
                    <button disabled={busy} onClick={() => void act(() => api.paperProcess(selected), "processed latest bars")}>
                      Process latest bars
                    </button>
                    <button
                      disabled={busy}
                      onClick={() => void act(() => api.paperAutoTrade(selected, !acct.auto_trade_enabled), "auto-trade toggled")}
                    >
                      Auto-trade {acct.auto_trade_enabled ? "off" : "on"}
                    </button>
                    {acct.status === "active" ? (
                      <button className="danger" disabled={busy} onClick={() => void act(() => api.paperEmergencyStop(selected), "emergency stop engaged")}>
                        Emergency stop
                      </button>
                    ) : (
                      <button disabled={busy} onClick={() => void act(() => api.paperResume(selected), "resumed")}>
                        Resume
                      </button>
                    )}
                  </div>
                </Card>
                <Card title="New paper order">
                  <div className="row">
                    <select value={instrument} onChange={(e) => setInstrument(e.target.value)}>
                      {(instruments.data ?? []).map((i) => (
                        <option key={i.instrument_id} value={i.instrument_id}>
                          {i.instrument_id} {i.name}
                        </option>
                      ))}
                      {!instruments.data && <option value="005930">005930</option>}
                    </select>
                    <select value={side} onChange={(e) => setSide(e.target.value)}>
                      <option>BUY</option>
                      <option>SELL</option>
                    </select>
                    <input value={qty} onChange={(e) => setQty(e.target.value)} inputMode="numeric" style={{ width: 70 }} />
                    <button
                      className="primary"
                      disabled={busy || !(Number(qty) > 0)}
                      onClick={() =>
                        void act(
                          () => api.paperOrder(selected, { instrument_id: instrument, side, quantity: Number(qty) }),
                          "order placed (fills on next processed bar)",
                        )
                      }
                    >
                      Place
                    </button>
                  </div>
                  <p className="muted">
                    Risk caps enforced server-side: cash incl. fees,
                    position/exposure caps, no short selling.
                  </p>
                </Card>
              </div>

              <div className="grid c2" style={{ marginTop: 10 }}>
                <Card title="Positions">
                  {(acct.positions ?? []).length === 0 ? (
                    <Empty text="No positions." />
                  ) : (
                    <div className="table-wrap" style={{ maxHeight: 300 }}>
                      <table>
                        <thead>
                          <tr><th>Instrument</th><th className="num">Qty</th><th className="num">Avg entry</th><th className="num">Last</th><th className="num">Value</th><th className="num">Unrealized</th></tr>
                        </thead>
                        <tbody>
                          {acct.positions.map((p: any) => (
                            <tr key={p.instrument_id}>
                              <td>{p.instrument_id}</td>
                              <td className="num">{fmtInt(p.quantity)}</td>
                              <td className="num">{fmtNum(p.avg_entry_price, 0)}</td>
                              <td className="num">{fmtInt(p.last_price)}</td>
                              <td className="num">{fmtInt(p.market_value)}</td>
                              <td className="num">{fmtInt(p.unrealized_pnl)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  <h3 style={{ marginTop: 12 }}>Valuations</h3>
                  <ErrorBox error={valuations.error} onRetry={() => void valuations.reload()} />
                  {(valuations.data ?? []).length === 0 ? (
                    <Empty text="No valuations yet — process latest bars." />
                  ) : (
                    <div className="table-wrap" style={{ maxHeight: 220 }}>
                      <table>
                        <thead>
                          <tr><th>Time</th><th className="num">Cash</th><th className="num">Positions</th><th className="num">Equity</th></tr>
                        </thead>
                        <tbody>
                          {(valuations.data ?? []).slice(-15).reverse().map((v: any, i: number) => (
                            <tr key={`${v.ts}-${i}`}>
                              <td>{fmtTs(v.ts)}</td>
                              <td className="num">{fmtInt(v.cash)}</td>
                              <td className="num">{fmtInt(v.positions_value)}</td>
                              <td className="num">{fmtInt(v.equity)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </Card>
                <Card title="Orders · Fills">
                  <ErrorBox error={orders.error} onRetry={() => void orders.reload()} />
                  {(orders.data ?? []).length === 0 ? (
                    <Empty text="No orders." />
                  ) : (
                    <DataTable
                      rows={orders.data ?? []}
                      columns={orderColumns}
                      rowKey={(o) => o.order_id}
                      hideSearch
                      maxHeight={240}
                      emptyText="No orders."
                    />
                  )}
                  <h3 style={{ marginTop: 12 }}>Fills</h3>
                  <ErrorBox error={fills.error} onRetry={() => void fills.reload()} />
                  {(fills.data ?? []).length === 0 ? (
                    <Empty text="No fills yet. Place an order, then process latest bars." />
                  ) : (
                    <DataTable
                      rows={fills.data ?? []}
                      columns={fillColumns}
                      rowKey={(f) => f.fill_id}
                      searchPlaceholder="Search fills…"
                      maxHeight={240}
                      emptyText="No fills match."
                    />
                  )}
                </Card>
              </div>
            </>
          ) : null}
        </>
      )}
    </div>
  );
}
