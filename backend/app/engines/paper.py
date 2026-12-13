"""Paper Trading Engine (WO-MSP-0002 Stage 05, B0.5) — internal only.

Virtual accounts, cash, positions, orders, fill simulation, valuation,
risk limits, trade history, session recovery, and emergency stop.
State lives in SQLite (WAL) so a process restart recovers accounts,
pending orders, and positions exactly.

Hard boundaries:

- **No real order API exists anywhere in this system.** This engine
  writes only to local ``paper_*`` tables; provider adapters expose
  market-data capabilities only (verified by a code-audit test). There
  is no code path from a paper order to a broker.
- **Same contract for Mock/Live data**: accounts carry provider +
  data-kind identity; fills use the shared
  :mod:`app.engines.execution` model against stored bars. A
  mock-scoped account never fills on live bars and vice versa.
- **Signal wiring is opt-in**: paper orders are created from strategy
  signals / alpha ranking candidates only when the account's
  ``auto_trade_enabled`` flag is explicitly set. Alpha abstention is
  always respected — an abstained candidate never becomes an order.
- **Risk limits** are enforced at order placement (cash incl. fees,
  per-position cap, gross exposure cap, no short selling, emergency
  stop blocks new orders and cancels pending ones).

Fills happen when bars are processed (session-closed hook or explicit
API call) against the latest stored bar per instrument — a market
order placed after bar ``t`` fills on the next processed bar's open,
never retroactively on the bar that produced the decision.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime

from .execution import CostModel, affordable_quantity, simulate_fill

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(UTC).isoformat()


class PaperTradingEngine:
    def __init__(self, store) -> None:
        self.store = store

    # -- accounts -------------------------------------------------------------
    def create_account(
        self,
        name: str,
        *,
        provider: str = "mock",
        initial_cash: float = 10_000_000.0,
        max_position_pct: float = 0.4,
        max_exposure_pct: float = 1.0,
        cost: CostModel | None = None,
    ) -> dict:
        if initial_cash <= 0:
            raise ValueError("initial_cash must be positive")
        if not (0 < max_position_pct <= 1) or not (0 < max_exposure_pct <= 1):
            raise ValueError("risk caps must be in (0, 1]")
        account_id = f"paper-{uuid.uuid4().hex[:12]}"
        cost = cost or CostModel()
        self.store.meta_execute(
            """INSERT INTO paper_accounts
               (account_id, name, provider, data_kind, initial_cash, cash,
                status, auto_trade_enabled, max_position_pct, max_exposure_pct,
                cost_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, ?, ?, ?)""",
            (
                account_id,
                name,
                provider,
                "mock" if provider == "mock" else "live",
                initial_cash,
                initial_cash,
                max_position_pct,
                max_exposure_pct,
                json.dumps(cost.to_dict()),
                _now(),
                _now(),
            ),
        )
        return self.get_account(account_id)

    def list_accounts(self) -> list[dict]:
        rows = self.store.meta_query("SELECT account_id FROM paper_accounts ORDER BY created_at")
        return [self.get_account(r["account_id"]) for r in rows]

    def get_account(self, account_id: str) -> dict | None:
        rows = self.store.meta_query(
            "SELECT * FROM paper_accounts WHERE account_id = ?", (account_id,)
        )
        if not rows:
            return None
        acct = dict(rows[0])
        positions = self._positions(account_id)
        prices = self._latest_prices(acct["provider"], [p["instrument_id"] for p in positions])
        positions_value = 0.0
        for p in positions:
            price = prices.get(p["instrument_id"])
            p["last_price"] = price
            p["market_value"] = round(p["quantity"] * price, 2) if price else None
            p["unrealized_pnl"] = (
                round(p["quantity"] * price - p["cost_basis"], 2) if price else None
            )
            if price:
                positions_value += p["quantity"] * price
        equity = acct["cash"] + positions_value
        return {
            "account_id": acct["account_id"],
            "name": acct["name"],
            "provider": acct["provider"],
            "data_kind": acct["data_kind"],
            "initial_cash": acct["initial_cash"],
            "cash": round(acct["cash"], 2),
            "positions_value": round(positions_value, 2),
            "equity": round(equity, 2),
            "total_return": round((equity - acct["initial_cash"]) / acct["initial_cash"], 6),
            "status": acct["status"],
            "auto_trade_enabled": bool(acct["auto_trade_enabled"]),
            "max_position_pct": acct["max_position_pct"],
            "max_exposure_pct": acct["max_exposure_pct"],
            "cost": json.loads(acct["cost_json"]),
            "positions": positions,
            "created_at": acct["created_at"],
            "note": "paper trading only — no real orders; "
            + (
                "mock data, not real performance"
                if acct["data_kind"] == "mock"
                else "live data, virtual fills"
            ),
        }

    def delete_account(self, account_id: str) -> bool:
        if self.get_account(account_id) is None:
            return False
        for table in (
            "paper_fills",
            "paper_orders",
            "paper_positions",
            "paper_valuations",
            "paper_accounts",
        ):
            self.store.meta_execute(f"DELETE FROM {table} WHERE account_id = ?", (account_id,))
        return True

    def set_auto_trade(self, account_id: str, enabled: bool) -> dict:
        self._require(account_id)
        self.store.meta_execute(
            "UPDATE paper_accounts SET auto_trade_enabled = ?, updated_at = ? WHERE account_id = ?",
            (1 if enabled else 0, _now(), account_id),
        )
        return self.get_account(account_id)

    def emergency_stop(self, account_id: str) -> dict:
        """Block new orders and cancel all pending orders immediately."""
        self._require(account_id)
        self.store.meta_execute(
            "UPDATE paper_accounts SET status = 'stopped', auto_trade_enabled = 0, "
            "updated_at = ? WHERE account_id = ?",
            (_now(), account_id),
        )
        cur = self.store.meta_execute(
            "UPDATE paper_orders SET status = 'cancelled', updated_at = ? "
            "WHERE account_id = ? AND status IN ('pending', 'partial')",
            (_now(), account_id),
        )
        account = self.get_account(account_id)
        account["cancelled_orders"] = cur.rowcount
        return account

    def resume(self, account_id: str) -> dict:
        self._require(account_id)
        self.store.meta_execute(
            "UPDATE paper_accounts SET status = 'active', updated_at = ? WHERE account_id = ?",
            (_now(), account_id),
        )
        return self.get_account(account_id)

    # -- orders -----------------------------------------------------------------
    def place_order(
        self,
        account_id: str,
        instrument_id: str,
        side: str,
        quantity: int,
        *,
        source: str = "manual",
        strategy_id: str | None = None,
        identity: dict | None = None,
    ) -> dict:
        acct = self._require(account_id)
        if side not in ("BUY", "SELL"):
            raise ValueError("side must be BUY or SELL")
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        if acct["status"] != "active":
            raise ValueError("account is stopped (emergency stop); resume before ordering")
        cost = CostModel.from_dict(json.loads(acct["cost_json"]))
        state = self.get_account(account_id)
        if side == "BUY":
            price = self._latest_prices(acct["provider"], [instrument_id]).get(instrument_id)
            if price is None:
                raise ValueError(f"no stored bars for {instrument_id} ({acct['provider']})")
            if affordable_quantity(state["cash"], price, cost) < quantity:
                raise ValueError("insufficient cash including fees/slippage estimate")
            equity = state["equity"]
            current = next(
                (
                    p["market_value"] or 0.0
                    for p in state["positions"]
                    if p["instrument_id"] == instrument_id
                ),
                0.0,
            )
            if current + quantity * price > acct["max_position_pct"] * equity:
                raise ValueError("per-position cap exceeded")
            if state["positions_value"] + quantity * price > acct["max_exposure_pct"] * equity:
                raise ValueError("gross exposure cap exceeded")
        else:
            held = next(
                (p["quantity"] for p in state["positions"] if p["instrument_id"] == instrument_id),
                0,
            )
            if quantity > held:
                raise ValueError("sell quantity exceeds position (no short selling)")
        order_id = f"ord-{uuid.uuid4().hex[:12]}"
        self.store.meta_execute(
            """INSERT INTO paper_orders
               (order_id, account_id, instrument_id, side, quantity, filled_quantity,
                status, source, strategy_id, identity_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 0, 'pending', ?, ?, ?, ?, ?)""",
            (
                order_id,
                account_id,
                instrument_id,
                side,
                quantity,
                source,
                strategy_id,
                json.dumps(identity or {}),
                _now(),
                _now(),
            ),
        )
        return self.get_order(order_id)

    def get_order(self, order_id: str) -> dict | None:
        rows = self.store.meta_query("SELECT * FROM paper_orders WHERE order_id = ?", (order_id,))
        if not rows:
            return None
        order = dict(rows[0])
        order["identity"] = json.loads(order.pop("identity_json") or "{}")
        return order

    def list_orders(self, account_id: str, limit: int = 100) -> list[dict]:
        rows = self.store.meta_query(
            "SELECT order_id FROM paper_orders WHERE account_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (account_id, limit),
        )
        return [self.get_order(r["order_id"]) for r in rows]

    def cancel_order(self, account_id: str, order_id: str) -> dict:
        order = self.get_order(order_id)
        if order is None or order["account_id"] != account_id:
            raise ValueError("order not found for account")
        if order["status"] not in ("pending", "partial"):
            raise ValueError(f"order is {order['status']}, cannot cancel")
        self.store.meta_execute(
            "UPDATE paper_orders SET status = 'cancelled', updated_at = ? WHERE order_id = ?",
            (_now(), order_id),
        )
        return self.get_order(order_id)

    def list_fills(self, account_id: str, limit: int = 200) -> list[dict]:
        rows = self.store.meta_query(
            "SELECT * FROM paper_fills WHERE account_id = ? ORDER BY ts DESC, fill_id DESC LIMIT ?",
            (account_id, limit),
        )
        return [dict(r) for r in rows]

    # -- fill processing ----------------------------------------------------------
    def process_bar(
        self,
        account_id: str,
        instrument_id: str,
        *,
        ts: str,
        open_price: float,
        high: float,
        low: float,
        close: float,
        volume: float,
        halted: bool = False,
    ) -> list[dict]:
        """Match pending orders for one instrument against one bar.

        Shared execution model: fill at bar open ± slippage (capped
        in-bar), participation partial fills, halt = no fill. Returns
        the fills created. This is the deterministic core used by both
        the session hook and tests.
        """
        acct = self._require(account_id)
        cost = CostModel.from_dict(json.loads(acct["cost_json"]))
        rows = self.store.meta_query(
            "SELECT * FROM paper_orders WHERE account_id = ? AND instrument_id = ? "
            "AND status IN ('pending', 'partial') ORDER BY created_at",
            (account_id, instrument_id),
        )
        created = []
        for row in rows:
            order = dict(row)
            remaining = order["quantity"] - order["filled_quantity"]
            if remaining <= 0:
                continue
            qty = remaining
            if order["side"] == "BUY":
                cash = self._cash(account_id)
                qty = min(qty, affordable_quantity(cash, open_price, cost))
                if qty <= 0:
                    continue
            else:
                held = self._position_qty(account_id, instrument_id)
                qty = min(qty, held)
                if qty <= 0:
                    continue
            fill = simulate_fill(
                order["side"],
                qty,
                open_price=open_price,
                high=high,
                low=low,
                volume=volume,
                cost=cost,
                halted=halted,
            )
            if fill.quantity <= 0:
                continue
            self._apply_fill(acct, order, fill, ts)
            created.append(
                {
                    "order_id": order["order_id"],
                    "instrument_id": instrument_id,
                    "side": fill.side,
                    "ts": ts,
                    "price": round(fill.price, 2),
                    "quantity": fill.quantity,
                    "commission": round(fill.commission, 2),
                    "tax": round(fill.tax, 2),
                    "slippage_cost": round(fill.slippage_cost, 2),
                }
            )
        return created

    def process_latest_bars(self, account_id: str, interval: str = "1d") -> dict:
        """Fill pending orders against each instrument's latest stored
        bar (provider-scoped), then record a valuation snapshot."""
        acct = self._require(account_id)
        pending = self.store.meta_query(
            "SELECT DISTINCT instrument_id FROM paper_orders WHERE account_id = ? "
            "AND status IN ('pending', 'partial')",
            (account_id,),
        )
        all_fills = []
        for row in pending:
            iid = row["instrument_id"]
            bars = self.store.query_bars(
                """SELECT bar_start, open, high, low, close, volume FROM price_bars
                   WHERE instrument_id = ? AND interval = ? AND provider = ?
                   ORDER BY bar_start DESC, revision DESC LIMIT 1""",
                [iid, interval, acct["provider"]],
            )
            if not bars:
                continue
            ts, o, h, lo, c, v = bars[0]
            all_fills.extend(
                self.process_bar(
                    account_id,
                    iid,
                    ts=str(ts),
                    open_price=float(o),
                    high=float(h),
                    low=float(lo),
                    close=float(c),
                    volume=float(v),
                )
            )
        valuation = self.record_valuation(account_id)
        return {"fills": all_fills, "valuation": valuation}

    def record_valuation(self, account_id: str) -> dict:
        state = self.get_account(account_id)
        ts = _now()
        self.store.meta_execute(
            """INSERT INTO paper_valuations
               (account_id, ts, cash, positions_value, equity) VALUES (?, ?, ?, ?, ?)""",
            (account_id, ts, state["cash"], state["positions_value"], state["equity"]),
        )
        return {
            "account_id": account_id,
            "ts": ts,
            "cash": state["cash"],
            "positions_value": state["positions_value"],
            "equity": state["equity"],
            "data_kind": state["data_kind"],
        }

    def valuations(self, account_id: str, limit: int = 200) -> list[dict]:
        rows = self.store.meta_query(
            "SELECT * FROM paper_valuations WHERE account_id = ? ORDER BY ts DESC LIMIT ?",
            (account_id, limit),
        )
        return [dict(r) for r in reversed(rows)]

    # -- signal wiring (opt-in only) ---------------------------------------------
    def apply_alpha_candidates(
        self, account_id: str, candidates: list[dict], *, interval: str = "1d"
    ) -> dict:
        """Create paper orders from alpha ranking candidates.

        Only when auto-trade is explicitly enabled; abstained
        candidates are always skipped (abstention respected). Buy
        sizing: equal target notional across active candidates within
        the account's exposure/position caps. Returns created/skipped
        with reasons — never silently trades.
        """
        acct = self._require(account_id)
        if not acct["auto_trade_enabled"]:
            return {
                "created": [],
                "skipped": [{"reason": "auto_trade_not_enabled", "candidates": len(candidates)}],
            }
        if acct["status"] != "active":
            return {"created": [], "skipped": [{"reason": "account_stopped"}]}
        active = [c for c in candidates if not c.get("abstain")]
        skipped = [
            {
                "instrument_id": c.get("instrument_id"),
                "reason": c.get("abstain_reason") or "abstain",
            }
            for c in candidates
            if c.get("abstain")
        ]
        created = []
        if not active:
            return {"created": created, "skipped": skipped}
        state = self.get_account(account_id)
        cost = CostModel.from_dict(json.loads(acct["cost_json"]))
        target = min(
            acct["max_exposure_pct"] * state["equity"] / len(active),
            acct["max_position_pct"] * state["equity"],
        )
        held = {p["instrument_id"] for p in state["positions"]}
        for cand in active:
            iid = cand["instrument_id"]
            if iid in held:
                skipped.append({"instrument_id": iid, "reason": "already_held"})
                continue
            price = self._latest_prices(acct["provider"], [iid]).get(iid)
            if price is None:
                skipped.append({"instrument_id": iid, "reason": "no_bars"})
                continue
            qty = affordable_quantity(min(target, state["cash"]), price, cost)
            if qty <= 0:
                skipped.append({"instrument_id": iid, "reason": "insufficient_cash_or_cap"})
                continue
            try:
                order = self.place_order(
                    account_id,
                    iid,
                    "BUY",
                    qty,
                    source="alpha",
                    strategy_id=cand.get("strategy_id"),
                    identity={
                        "model_id": cand.get("model_id"),
                        "rank": cand.get("rank"),
                        "net_expected_return": cand.get("net_expected_return"),
                        "data_kind": acct["data_kind"],
                        "provider": acct["provider"],
                    },
                )
                created.append(order)
                state = self.get_account(account_id)
            except ValueError as exc:
                skipped.append({"instrument_id": iid, "reason": str(exc)})
        return {"created": created, "skipped": skipped}

    # -- internals ------------------------------------------------------------------
    def _require(self, account_id: str) -> dict:
        rows = self.store.meta_query(
            "SELECT * FROM paper_accounts WHERE account_id = ?", (account_id,)
        )
        if not rows:
            raise ValueError(f"unknown paper account: {account_id}")
        return dict(rows[0])

    def _cash(self, account_id: str) -> float:
        rows = self.store.meta_query(
            "SELECT cash FROM paper_accounts WHERE account_id = ?", (account_id,)
        )
        return float(rows[0]["cash"])

    def _positions(self, account_id: str) -> list[dict]:
        rows = self.store.meta_query(
            "SELECT * FROM paper_positions WHERE account_id = ? AND quantity > 0 "
            "ORDER BY instrument_id",
            (account_id,),
        )
        out = []
        for r in rows:
            p = dict(r)
            p["avg_entry_price"] = (
                round(p["entry_notional"] / p["quantity"], 2) if p["quantity"] else None
            )
            out.append(p)
        return out

    def _position_qty(self, account_id: str, instrument_id: str) -> int:
        rows = self.store.meta_query(
            "SELECT quantity FROM paper_positions WHERE account_id = ? AND instrument_id = ?",
            (account_id, instrument_id),
        )
        return int(rows[0]["quantity"]) if rows else 0

    def _latest_prices(self, provider: str, instrument_ids: list[str]) -> dict[str, float]:
        prices: dict[str, float] = {}
        for iid in instrument_ids:
            rows = self.store.query_bars(
                """SELECT close FROM price_bars
                   WHERE instrument_id = ? AND provider = ?
                   ORDER BY bar_start DESC, revision DESC LIMIT 1""",
                [iid, provider],
            )
            if rows:
                prices[iid] = float(rows[0][0])
        return prices

    def _apply_fill(self, acct: dict, order: dict, fill, ts: str) -> None:
        account_id = acct["account_id"]
        iid = order["instrument_id"]
        self.store.meta_execute(
            """INSERT INTO paper_fills
               (order_id, account_id, instrument_id, side, ts, price,
                reference_price, quantity, commission, tax, slippage_cost)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                order["order_id"],
                account_id,
                iid,
                fill.side,
                ts,
                fill.price,
                fill.reference_price,
                fill.quantity,
                fill.commission,
                fill.tax,
                fill.slippage_cost,
            ),
        )
        self.store.meta_execute(
            "UPDATE paper_accounts SET cash = cash + ?, updated_at = ? WHERE account_id = ?",
            (fill.cash_delta(), _now(), account_id),
        )
        rows = self.store.meta_query(
            "SELECT * FROM paper_positions WHERE account_id = ? AND instrument_id = ?",
            (account_id, iid),
        )
        if fill.side == "BUY":
            if rows:
                p = dict(rows[0])
                self.store.meta_execute(
                    """UPDATE paper_positions SET quantity = quantity + ?,
                       cost_basis = cost_basis + ?, entry_notional = entry_notional + ?
                       WHERE account_id = ? AND instrument_id = ?""",
                    (
                        fill.quantity,
                        fill.notional + fill.commission,
                        fill.notional,
                        account_id,
                        iid,
                    ),
                )
            else:
                self.store.meta_execute(
                    """INSERT INTO paper_positions
                       (account_id, instrument_id, quantity, cost_basis,
                        entry_notional, opened_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        account_id,
                        iid,
                        fill.quantity,
                        fill.notional + fill.commission,
                        fill.notional,
                        ts,
                    ),
                )
        else:
            p = dict(rows[0])
            # Realised PnL vs proportional cost basis (fees/tax inside).
            share = fill.quantity / p["quantity"] if p["quantity"] else 0.0
            realised = fill.cash_delta() - p["cost_basis"] * share
            remaining_qty = p["quantity"] - fill.quantity
            if remaining_qty <= 0:
                self.store.meta_execute(
                    "DELETE FROM paper_positions WHERE account_id = ? AND instrument_id = ?",
                    (account_id, iid),
                )
            else:
                self.store.meta_execute(
                    """UPDATE paper_positions SET quantity = ?,
                       cost_basis = cost_basis * ?, entry_notional = entry_notional * ?
                       WHERE account_id = ? AND instrument_id = ?""",
                    (remaining_qty, 1 - share, 1 - share, account_id, iid),
                )
            self.store.meta_execute(
                "UPDATE paper_fills SET realized_pnl = ? WHERE fill_id = "
                "(SELECT MAX(fill_id) FROM paper_fills WHERE order_id = ?)",
                (realised, order["order_id"]),
            )
        filled_total = order["filled_quantity"] + fill.quantity
        status = "filled" if filled_total >= order["quantity"] else "partial"
        self.store.meta_execute(
            "UPDATE paper_orders SET filled_quantity = ?, status = ?, updated_at = ? "
            "WHERE order_id = ?",
            (filled_total, status, _now(), order["order_id"]),
        )
