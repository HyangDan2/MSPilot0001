"""Portfolio Backtest Engine (WO-MSP-0002 Stage 05, B0.5).

Multi-instrument portfolio simulation on a fixed dataset, built on the
Stage 01 corrected single-instrument engine's rules (which it does not
replace or regress):

- **Point-in-time only**: a decision at bar ``t`` uses bars ``<= t`` of
  that instrument; execution is at the open of bar
  ``t + 1 + latency_bars`` — never the signal bar. Proven by
  truncation/mutation tests.
- **Shared economics**: every fill goes through
  :mod:`app.engines.execution` (commission, sell tax, slippage capped
  in-bar, participation partial fills, halt = no fill, gap borne at
  the next open) — identical to paper trading.
- **Capital allocation**: equal-weight or score-weighted target
  notionals, ``max_positions``, gross ``max_exposure_pct`` and
  per-position ``max_position_pct`` caps enforced at decision time
  and re-checked at fill time.
- **Intraday/swing separation** via the Stage 01 execution policies
  (intraday force-exits at session end; swing may hold overnight).
- **Target/stop barriers** (optional): checked intrabar on bars after
  entry. Same-bar target+stop defaults to **conservative stop-first**;
  an optimistic target-first rerun is reported as sensitivity, never
  as the headline result.
- **Corporate actions**: splits adjust quantity/entry price, cash
  dividends credit cash (attributed to the trade), applied at the
  start of the effective date to positions held from before.
- **Identity**: equity curve, trades, and fills persist with dataset /
  provider / data-kind / revision / experiment / strategy-version
  identity. Mock results are labelled ``data_kind: mock`` and are
  never presented as real investment performance. Undefined metrics
  are ``None``.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pandas as pd

from ..jsonutil import dumps as safe_dumps
from .execution import CostModel, affordable_quantity, compute_metrics, simulate_fill
from .strategies import STRATEGIES, ExecutionPolicy, evaluate_strategy, get_policy
from .strategy_library import LIBRARY

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PortfolioConfig:
    initial_capital: float = 10_000_000.0
    allocation: str = "equal"  # equal | score_weighted
    max_positions: int = 5
    max_exposure_pct: float = 1.0  # gross exposure cap, fraction of equity
    max_position_pct: float = 0.4  # per-position cap, fraction of equity
    cost: CostModel = field(default_factory=CostModel)
    target_pct: float | None = None  # e.g. 0.05 = +5% take-profit barrier
    stop_pct: float | None = None  # e.g. 0.03 = -3% stop barrier
    order_ttl_bars: int = 1  # execution attempts before an order expires
    seed: int = 42
    params: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.allocation not in ("equal", "score_weighted"):
            raise ValueError("allocation must be equal or score_weighted")
        if self.max_positions < 1:
            raise ValueError("max_positions must be >= 1")
        if not (0 < self.max_exposure_pct <= 1):
            raise ValueError("max_exposure_pct must be in (0, 1]")
        if not (0 < self.max_position_pct <= 1):
            raise ValueError("max_position_pct must be in (0, 1]")
        if self.order_ttl_bars < 1:
            raise ValueError("order_ttl_bars must be >= 1")
        for name in ("target_pct", "stop_pct"):
            v = getattr(self, name)
            if v is not None and v <= 0:
                raise ValueError(f"{name} must be positive when set")

    def to_dict(self) -> dict:
        return {
            "initial_capital": self.initial_capital,
            "allocation": self.allocation,
            "max_positions": self.max_positions,
            "max_exposure_pct": self.max_exposure_pct,
            "max_position_pct": self.max_position_pct,
            "cost": self.cost.to_dict(),
            "target_pct": self.target_pct,
            "stop_pct": self.stop_pct,
            "order_ttl_bars": self.order_ttl_bars,
            "seed": self.seed,
            "params": self.params,
        }


class _Position:
    __slots__ = (
        "_closed_quantity",
        "_proceeds",
        "buy_fees",
        "cost_basis",
        "dividends",
        "entry_bar_idx",
        "entry_notional",
        "entry_ts",
        "instrument_id",
        "quantity",
        "sell_fees",
        "slippage",
        "tax",
    )

    def __init__(self, instrument_id: str, entry_ts, entry_bar_idx: int) -> None:
        self.instrument_id = instrument_id
        self.quantity = 0
        self.cost_basis = 0.0  # Σ buy notional + buy commission
        self.entry_ts = entry_ts
        self.entry_notional = 0.0
        self.buy_fees = 0.0
        self.sell_fees = 0.0
        self.tax = 0.0
        self.slippage = 0.0
        self.dividends = 0.0
        self.entry_bar_idx = entry_bar_idx
        self._closed_quantity = 0
        self._proceeds = 0.0

    @property
    def avg_entry_price(self) -> float:
        return self.entry_notional / self.quantity if self.quantity else 0.0


class PortfolioBacktestEngine:
    def __init__(self, store=None) -> None:
        self.store = store

    # -- public API ---------------------------------------------------------
    def run(
        self,
        strategy_id: str,
        bars_by_instrument: dict[str, pd.DataFrame],
        dataset_id: str,
        *,
        provider: str = "mock",
        policy: str | ExecutionPolicy = "swing",
        config: PortfolioConfig | None = None,
        corporate_actions: dict[str, list[dict]] | None = None,
        cancel_flag=None,
    ) -> dict:
        strategy = STRATEGIES.get(strategy_id) or LIBRARY.get(strategy_id)
        if strategy is None:
            raise ValueError(f"unknown strategy: {strategy_id}")
        policy = get_policy(policy) if isinstance(policy, str) else policy
        config = config or PortfolioConfig()
        frames = {
            iid: df.sort_values("bar_start").reset_index(drop=True)
            for iid, df in bars_by_instrument.items()
            if df is not None and len(df)
        }
        if not frames:
            raise ValueError("portfolio backtest needs bars for at least one instrument")
        data_hash = self._data_hash(frames)
        revision = 0
        for df in frames.values():
            if "revision" in df.columns:
                revision = max(revision, int(pd.to_numeric(df["revision"]).max()))
        run_id = hashlib.sha256(
            json.dumps(
                {
                    "kind": "portfolio",
                    "strategy": strategy_id,
                    "version": strategy.version,
                    "instruments": sorted(frames),
                    "dataset": dataset_id,
                    "provider": provider,
                    "data_hash": data_hash,
                    "policy": policy.name,
                    "interval": policy.interval,
                    "config": config.to_dict(),
                    "corporate_actions": corporate_actions or {},
                },
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()[:16]

        sim = self._simulate(
            strategy_id,
            frames,
            dataset_id,
            provider,
            policy,
            config,
            corporate_actions or {},
            barrier_mode="conservative",
            cancel_flag=cancel_flag,
        )
        if sim.get("cancelled"):
            return {"cancelled": True, "run_id": run_id}

        sensitivity = None
        if config.target_pct is not None and config.stop_pct is not None:
            optimistic = self._simulate(
                strategy_id,
                frames,
                dataset_id,
                provider,
                policy,
                config,
                corporate_actions or {},
                barrier_mode="optimistic",
                cancel_flag=cancel_flag,
            )
            if not optimistic.get("cancelled"):
                sensitivity = {
                    "same_bar_barrier_default": "conservative_stop_first",
                    "optimistic_target_first": {
                        "final_equity": round(optimistic["final_equity"], 2),
                        "total_return": optimistic["metrics"]["total_return"],
                        "trade_count": optimistic["metrics"]["trade_count"],
                        "final_equity_delta_vs_conservative": round(
                            optimistic["final_equity"] - sim["final_equity"], 2
                        ),
                    },
                    "note": "Headline result is the conservative stop-first "
                    "simulation; optimistic rerun is sensitivity only.",
                }

        result = {
            "run_id": run_id,
            "experiment_id": run_id,
            "kind": "portfolio",
            "strategy_id": strategy_id,
            "strategy_version": strategy.version,
            "instruments": sorted(frames),
            "dataset_id": dataset_id,
            "provider": provider,
            "data_kind": "mock" if provider == "mock" else "live",
            "revision": revision,
            "policy": policy.name,
            "interval": policy.interval,
            "seed": config.seed,
            "initial_capital": config.initial_capital,
            "final_equity": round(sim["final_equity"], 2),
            "final_cash": round(sim["final_cash"], 2),
            "metrics": sim["metrics"],
            # Flat mirrors of headline metrics (Stage 01 result shape).
            "cumulative_return": sim["metrics"]["total_return"],
            "win_rate": sim["metrics"]["win_rate"],
            "profit_factor": sim["metrics"]["profit_factor"],
            "max_drawdown": sim["metrics"]["max_drawdown"],
            "trade_count": sim["metrics"]["trade_count"],
            "trading_costs": sim["metrics"]["trading_costs"],
            "equity_curve": sim["equity_curve"],
            "trades": sim["trades"],
            "fills": sim["fills"],
            "orders": sim["orders"],
            "corporate_action_events": sim["corporate_action_events"],
            "sensitivity": sensitivity,
            "data_hash": data_hash,
            "config": {**config.to_dict(), "policy": policy.name, "interval": policy.interval},
            "profitability_status": "UNVERIFIED (mock data only)"
            if provider == "mock"
            else "UNVERIFIED",
        }
        if self.store is not None:
            self._persist(result)
        return result

    def compare(
        self,
        strategy_ids: list[str],
        bars_by_instrument: dict[str, pd.DataFrame],
        dataset_id: str,
        *,
        provider: str = "mock",
        policy: str | ExecutionPolicy = "swing",
        config: PortfolioConfig | None = None,
        corporate_actions: dict[str, list[dict]] | None = None,
        cancel_flag=None,
    ) -> dict:
        """Same fixed dataset + same config, one run per strategy."""
        rows = []
        for strategy_id in strategy_ids:
            result = self.run(
                strategy_id,
                bars_by_instrument,
                dataset_id,
                provider=provider,
                policy=policy,
                config=config,
                corporate_actions=corporate_actions,
                cancel_flag=cancel_flag,
            )
            if result.get("cancelled"):
                return {"cancelled": True, "comparison": rows}
            rows.append(
                {
                    "strategy_id": strategy_id,
                    "strategy_version": result["strategy_version"],
                    "run_id": result["run_id"],
                    "final_equity": result["final_equity"],
                    "metrics": result["metrics"],
                }
            )
        return {
            "dataset_id": dataset_id,
            "provider": provider,
            "data_kind": "mock" if provider == "mock" else "live",
            "policy": get_policy(policy).name if isinstance(policy, str) else policy.name,
            "instruments": sorted(bars_by_instrument),
            "comparison": rows,
            "note": "Identical fixed dataset and config per strategy; "
            "mock comparison is not real performance.",
        }

    # -- simulation -----------------------------------------------------------
    def _simulate(
        self,
        strategy_id,
        frames,
        dataset_id,
        provider,
        policy,
        config,
        corporate_actions,
        *,
        barrier_mode,
        cancel_flag,
    ) -> dict:
        cost = config.cost
        # Per-instrument bar arrays + timeline index.
        series: dict[str, dict] = {}
        timeline_set = set()
        for iid, df in frames.items():
            starts = df["bar_start"].tolist()
            series[iid] = {
                "df": df,
                "starts": starts,
                "index": {ts: i for i, ts in enumerate(starts)},
                "open": pd.to_numeric(df["open"]).astype(float).tolist(),
                "high": pd.to_numeric(df["high"]).astype(float).tolist(),
                "low": pd.to_numeric(df["low"]).astype(float).tolist(),
                "close": pd.to_numeric(df["close"]).astype(float).tolist(),
                "volume": pd.to_numeric(df["volume"]).astype(float).tolist(),
            }
            timeline_set.update(starts)
        timeline = sorted(timeline_set)
        periods_per_year = 252 if policy.interval == "1d" else 252 * 78

        cash = config.initial_capital
        positions: dict[str, _Position] = {}
        pending: list[dict] = []  # orders awaiting execution
        trades: list[dict] = []
        fills: list[dict] = []
        orders_log: list[dict] = []
        ca_events: list[dict] = []
        equity_curve: list[dict] = []
        exposures: list[float] = []
        last_close: dict[str, float] = {}
        ordered_qty = 0
        filled_qty = 0
        traded_notional = 0.0
        total_costs = 0.0
        applied_ca: set[tuple] = set()

        def equity_now() -> float:
            return cash + sum(p.quantity * last_close.get(iid, 0.0) for iid, p in positions.items())

        def gross_now() -> float:
            return sum(p.quantity * last_close.get(iid, 0.0) for iid, p in positions.items())

        def record_fill(order, fill, ts, reason):
            nonlocal traded_notional, total_costs, filled_qty
            fills.append(
                {
                    "instrument_id": order["instrument_id"],
                    "side": fill.side,
                    "ts": str(ts),
                    "price": round(fill.price, 2),
                    "reference_price": round(fill.reference_price, 2),
                    "quantity": fill.quantity,
                    "requested_quantity": fill.requested_quantity,
                    "commission": round(fill.commission, 2),
                    "tax": round(fill.tax, 2),
                    "slippage_cost": round(fill.slippage_cost, 2),
                    "reason": reason,
                }
            )
            traded_notional += fill.notional
            total_costs += fill.total_cost
            filled_qty += fill.quantity

        def close_trade(pos: _Position, exit_ts, exit_price, reason, proceeds):
            pnl = proceeds + pos.dividends - pos.cost_basis
            trades.append(
                {
                    "instrument_id": pos.instrument_id,
                    "side": "LONG",
                    "entry_ts": str(pos.entry_ts),
                    "entry_price": round(pos.entry_notional / pos._closed_quantity, 2)
                    if pos._closed_quantity
                    else None,
                    "exit_ts": str(exit_ts),
                    "exit_price": round(exit_price, 2),
                    "quantity": pos._closed_quantity,
                    "buy_fee": round(pos.buy_fees, 2),
                    "sell_fee": round(pos.sell_fees, 2),
                    "fee": round(pos.buy_fees + pos.sell_fees, 2),
                    "tax": round(pos.tax, 2),
                    "slippage": round(pos.slippage, 2),
                    "dividend_income": round(pos.dividends, 2),
                    "pnl": round(pnl, 2),
                    "return_pct": round(pnl / pos.cost_basis, 6) if pos.cost_basis else None,
                    "exit_reason": reason,
                }
            )

        def apply_sell_fill(pos, fill, ts, reason):
            """Apply a sell fill to a position; close trade when flat."""
            nonlocal cash
            qty_before = pos.quantity
            pos._closed_quantity += fill.quantity
            pos._proceeds += fill.cash_delta()
            pos.sell_fees += fill.commission
            pos.tax += fill.tax
            pos.slippage += fill.slippage_cost
            pos.quantity -= fill.quantity
            cash += fill.cash_delta()
            if pos.quantity == 0:
                close_trade(pos, ts, fill.price, reason, pos._proceeds)
                del positions[pos.instrument_id]
            return qty_before

        for ti, ts in enumerate(timeline):
            if cancel_flag is not None and cancel_flag.is_set():
                return {"cancelled": True}
            present = {iid: s["index"][ts] for iid, s in series.items() if ts in s["index"]}
            for iid, idx in present.items():
                last_close[iid] = series[iid]["close"][idx]

            # 1) Corporate actions effective today, before trading.
            day = str(ts)[:10]
            for iid, actions in corporate_actions.items():
                for action in actions:
                    key = (iid, action.get("action_type"), str(action.get("effective_date")))
                    if key in applied_ca or str(action.get("effective_date"))[:10] != day:
                        continue
                    applied_ca.add(key)
                    pos = positions.get(iid)
                    if pos is None or pos.quantity == 0:
                        ca_events.append(
                            {
                                **action,
                                "instrument_id": iid,
                                "applied": False,
                                "reason": "no position held",
                            }
                        )
                        continue
                    if action.get("action_type") == "split" and action.get("ratio"):
                        ratio = float(action["ratio"])
                        pos.quantity = int(pos.quantity * ratio)
                        pos.entry_notional = pos.entry_notional  # notional unchanged
                        ca_events.append(
                            {
                                **action,
                                "instrument_id": iid,
                                "applied": True,
                                "new_quantity": pos.quantity,
                            }
                        )
                    elif action.get("action_type") == "dividend" and action.get("cash_amount"):
                        amount = pos.quantity * float(action["cash_amount"])
                        pos.dividends += amount
                        cash += amount
                        ca_events.append(
                            {
                                **action,
                                "instrument_id": iid,
                                "applied": True,
                                "cash_credited": round(amount, 2),
                            }
                        )
                    else:
                        ca_events.append(
                            {
                                **action,
                                "instrument_id": iid,
                                "applied": False,
                                "reason": "unsupported action type",
                            }
                        )

            # 2) Execute pending orders due at or before this step.
            still_pending = []
            for order in pending:
                iid = order["instrument_id"]
                if order["execute_at_step"] > ti or iid not in present:
                    still_pending.append(order)
                    continue
                idx = present[iid]
                s = series[iid]
                qty = order["remaining"]
                if order["side"] == "BUY":
                    # Re-check caps/affordability at the execution bar.
                    eq = equity_now()
                    headroom = config.max_exposure_pct * eq - gross_now()
                    pos_cap = config.max_position_pct * eq
                    current = (
                        positions[iid].quantity * last_close.get(iid, 0.0)
                        if iid in positions
                        else 0.0
                    )
                    budget = min(cash, headroom, pos_cap - current)
                    qty = min(qty, affordable_quantity(budget, s["open"][idx], cost))
                    if qty <= 0:
                        orders_log.append(
                            {
                                **order,
                                "status": "rejected_at_fill",
                                "reason": "cash/exposure/position cap",
                            }
                        )
                        continue
                else:
                    pos = positions.get(iid)
                    if pos is None or pos.quantity == 0:
                        orders_log.append(
                            {**order, "status": "expired", "reason": "no position at execution"}
                        )
                        continue
                    qty = min(qty, pos.quantity)
                fill = simulate_fill(
                    order["side"],
                    qty,
                    open_price=s["open"][idx],
                    high=s["high"][idx],
                    low=s["low"][idx],
                    volume=s["volume"][idx],
                    cost=cost,
                )
                order["attempts"] += 1
                if fill.quantity > 0:
                    record_fill(order, fill, ts, order["reason"])
                    if order["side"] == "BUY":
                        cash += fill.cash_delta()
                        pos = positions.get(iid)
                        if pos is None:
                            pos = _Position(iid, ts, idx)
                            positions[iid] = pos
                        pos.quantity += fill.quantity
                        pos.cost_basis += fill.notional + fill.commission
                        pos.entry_notional += fill.notional
                        pos.buy_fees += fill.commission
                        pos.slippage += fill.slippage_cost
                    else:
                        apply_sell_fill(positions[iid], fill, ts, order["reason"])
                    order["remaining"] -= fill.quantity
                    order["filled"] += fill.quantity
                if order["remaining"] > 0:
                    if order["attempts"] < config.order_ttl_bars:
                        order["execute_at_step"] = ti + 1
                        still_pending.append(order)
                    else:
                        orders_log.append(
                            {
                                **order,
                                "status": "partial_expired" if order["filled"] else "unfilled",
                                "reason": "halted" if fill.halted else "ttl/participation",
                            }
                        )
                else:
                    orders_log.append({**order, "status": "filled"})
            pending = still_pending

            # 3) Target/stop barriers on bars after entry.
            if config.target_pct is not None or config.stop_pct is not None:
                for iid in list(positions):
                    if iid not in present:
                        continue
                    pos = positions[iid]
                    idx = present[iid]
                    if idx <= pos.entry_bar_idx:
                        continue
                    s = series[iid]
                    entry = pos.avg_entry_price
                    hit_target = config.target_pct is not None and s["high"][idx] >= entry * (
                        1 + config.target_pct
                    )
                    hit_stop = config.stop_pct is not None and s["low"][idx] <= entry * (
                        1 - config.stop_pct
                    )
                    if not (hit_target or hit_stop):
                        continue
                    if hit_target and hit_stop:
                        reason = "stop" if barrier_mode == "conservative" else "target"
                    else:
                        reason = "target" if hit_target else "stop"
                    barrier = (
                        entry * (1 + config.target_pct)
                        if reason == "target"
                        else entry * (1 - config.stop_pct)
                    )
                    # Exit at the barrier price with adverse slippage,
                    # capped inside the bar; halt (zero volume) = no fill.
                    if s["volume"][idx] <= 0:
                        continue
                    slip = cost.slippage_bp / 10_000.0
                    price = max(barrier * (1 - slip), s["low"][idx])
                    qty = pos.quantity
                    if cost.participation_rate is not None:
                        qty = min(qty, int(s["volume"][idx] * cost.participation_rate))
                    if qty <= 0:
                        continue
                    notional = price * qty
                    commission = notional * cost.commission_rate
                    tax = notional * cost.sell_tax_rate
                    from .execution import Fill

                    fill = Fill(
                        side="SELL",
                        quantity=qty,
                        requested_quantity=pos.quantity,
                        price=price,
                        reference_price=barrier,
                        commission=commission,
                        tax=tax,
                        slippage_cost=abs(price - barrier) * qty,
                    )
                    record_fill({"instrument_id": iid}, fill, ts, reason)
                    ordered_qty += qty
                    apply_sell_fill(pos, fill, ts, reason)

            # 4) Decisions at bar close (PIT window per instrument).
            is_last_step = ti == len(timeline) - 1
            buy_candidates: list[tuple[str, float, int]] = []
            for iid, idx in present.items():
                s = series[iid]
                next_idx = idx + 1
                session_end = policy.force_exit_session_end and (
                    next_idx >= len(s["starts"]) or str(s["starts"][next_idx])[:10] != day
                )
                if session_end and iid in positions:
                    # Force-exit at session's last close (Stage 01 rule).
                    pos = positions[iid]
                    if s["volume"][idx] > 0 and pos.quantity > 0:
                        slip = cost.slippage_bp / 10_000.0
                        price = s["close"][idx] * (1 - slip)
                        qty = pos.quantity
                        notional = price * qty
                        from .execution import Fill

                        fill = Fill(
                            side="SELL",
                            quantity=qty,
                            requested_quantity=qty,
                            price=price,
                            reference_price=s["close"][idx],
                            commission=notional * cost.commission_rate,
                            tax=notional * cost.sell_tax_rate,
                            slippage_cost=abs(price - s["close"][idx]) * qty,
                        )
                        record_fill({"instrument_id": iid}, fill, ts, "session_end")
                        ordered_qty += qty
                        apply_sell_fill(pos, fill, ts, "session_end")
                    continue
                if is_last_step:
                    continue  # no future bar to execute on
                window = s["df"].iloc[: idx + 1]
                try:
                    result = evaluate_strategy(
                        strategy_id,
                        window,
                        ts,
                        dataset_id,
                        iid,
                        params=config.params or None,
                        policy=policy,
                        provider=provider,
                        capabilities=frozenset({"historical_bars", "intraday_bars"}),
                    )
                except Exception:  # one bad bar must not abort the run
                    logger.exception("strategy evaluation failed %s @ %s", iid, ts)
                    continue
                if (
                    result.signal == "BUY"
                    and iid not in positions
                    and not any(o["instrument_id"] == iid and o["side"] == "BUY" for o in pending)
                ):
                    buy_candidates.append((iid, max(result.score, 0.0), idx))
                elif (
                    result.signal == "SELL"
                    and iid in positions
                    and not any(o["instrument_id"] == iid and o["side"] == "SELL" for o in pending)
                ):
                    qty = positions[iid].quantity
                    pending.append(
                        {
                            "instrument_id": iid,
                            "side": "SELL",
                            "remaining": qty,
                            "filled": 0,
                            "attempts": 0,
                            "execute_at_step": ti + 1 + cost.latency_bars,
                            "decision_ts": str(ts),
                            "reason": "strategy_sell",
                        }
                    )
                    ordered_qty += qty

            if buy_candidates:
                eq = equity_now()
                slots = (
                    config.max_positions
                    - len(positions)
                    - sum(1 for o in pending if o["side"] == "BUY")
                )
                headroom = config.max_exposure_pct * eq - gross_now()
                # Rank by score so scarce slots go to the strongest signals.
                buy_candidates.sort(key=lambda c: c[1], reverse=True)
                score_sum = sum(c[1] for c in buy_candidates[:slots]) if slots > 0 else 0.0
                for iid, score, idx in buy_candidates:
                    if slots <= 0 or headroom <= 0:
                        break
                    if config.allocation == "score_weighted" and score_sum > 0:
                        target = config.max_exposure_pct * eq * (score / score_sum)
                    else:
                        target = config.max_exposure_pct * eq / config.max_positions
                    target = min(target, config.max_position_pct * eq, headroom, cash)
                    qty = affordable_quantity(target, series[iid]["close"][idx], cost)
                    if qty <= 0:
                        continue
                    pending.append(
                        {
                            "instrument_id": iid,
                            "side": "BUY",
                            "remaining": qty,
                            "filled": 0,
                            "attempts": 0,
                            "execute_at_step": ti + 1 + cost.latency_bars,
                            "decision_ts": str(ts),
                            "reason": "strategy_buy",
                        }
                    )
                    ordered_qty += qty
                    slots -= 1
                    headroom -= qty * series[iid]["close"][idx]

            # 5) Mark to market.
            eq = equity_now()
            exposure = gross_now() / eq if eq > 0 else 0.0
            exposures.append(exposure)
            equity_curve.append(
                {
                    "ts": str(ts),
                    "equity": round(eq, 2),
                    "cash": round(cash, 2),
                    "exposure": round(exposure, 6),
                }
            )

        # End of data: pending orders expire; open positions force-close
        # at each instrument's last close (recorded, costs applied).
        for order in pending:
            orders_log.append({**order, "status": "expired_end_of_data"})
        for iid in list(positions):
            pos = positions[iid]
            s = series[iid]
            idx = len(s["starts"]) - 1
            slip = cost.slippage_bp / 10_000.0
            price = s["close"][idx] * (1 - slip)
            qty = pos.quantity
            notional = price * qty
            from .execution import Fill

            fill = Fill(
                side="SELL",
                quantity=qty,
                requested_quantity=qty,
                price=price,
                reference_price=s["close"][idx],
                commission=notional * cost.commission_rate,
                tax=notional * cost.sell_tax_rate,
                slippage_cost=abs(price - s["close"][idx]) * qty,
            )
            record_fill({"instrument_id": iid}, fill, s["starts"][idx], "end_of_data")
            ordered_qty += qty
            apply_sell_fill(pos, fill, s["starts"][idx], "end_of_data")
        if equity_curve:
            equity_curve.append(
                {
                    "ts": equity_curve[-1]["ts"],
                    "equity": round(cash, 2),
                    "cash": round(cash, 2),
                    "exposure": 0.0,
                }
            )

        metrics = compute_metrics(
            initial_capital=config.initial_capital,
            final_equity=cash,
            equity_curve=[e["equity"] for e in equity_curve],
            trade_pnls=[t["pnl"] for t in trades],
            trade_returns=[t["return_pct"] for t in trades if t["return_pct"] is not None],
            periods_per_year=periods_per_year,
            total_costs=total_costs,
            traded_notional=traded_notional,
            avg_exposure=sum(exposures) / len(exposures) if exposures else None,
            ordered_quantity=ordered_qty,
            filled_quantity=filled_qty,
        )
        return {
            "final_equity": cash,
            "final_cash": cash,
            "metrics": metrics,
            "equity_curve": equity_curve,
            "trades": trades,
            "fills": fills,
            "orders": orders_log,
            "corporate_action_events": ca_events,
        }

    @staticmethod
    def _data_hash(frames: dict[str, pd.DataFrame]) -> str:
        h = hashlib.sha256()
        for iid in sorted(frames):
            df = frames[iid]
            h.update(iid.encode())
            h.update(
                pd.util.hash_pandas_object(
                    df[["bar_start", "open", "high", "low", "close", "volume"]], index=False
                ).values.tobytes()
            )
        return h.hexdigest()

    def _persist(self, result: dict) -> None:
        run_id = result["run_id"]
        rows = [
            [
                run_id,
                i + 1,
                t["instrument_id"],
                t["side"],
                t["entry_ts"],
                t["entry_price"],
                t["exit_ts"],
                t["exit_price"],
                t["quantity"],
                t["fee"],
                t["slippage"],
                t["pnl"],
                t["return_pct"],
                t["tax"],
                t["exit_reason"],
                t["dividend_income"],
            ]
            for i, t in enumerate(result["trades"])
        ]
        if rows:
            self.store.executemany_duck(
                """INSERT OR REPLACE INTO backtest_trades
                   (run_id, trade_id, instrument_id, side, entry_ts, entry_price,
                    exit_ts, exit_price, quantity, fee, slippage, pnl, return_pct,
                    tax, exit_reason, dividend_income)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
        eq_rows = [
            [run_id, e["ts"], e["equity"], e["cash"], e["exposure"]] for e in result["equity_curve"]
        ]
        # Same-ts final point replaces the marked point (PK run_id+ts).
        self.store.executemany_duck(
            """INSERT OR REPLACE INTO backtest_equity
               (run_id, ts, equity, cash, exposure) VALUES (?, ?, ?, ?, ?)""",
            eq_rows,
        )
        fill_rows = [
            [
                run_id,
                i + 1,
                f["instrument_id"],
                f["side"],
                f["ts"],
                f["price"],
                f["reference_price"],
                f["quantity"],
                f["requested_quantity"],
                f["commission"],
                f["tax"],
                f["slippage_cost"],
                f["reason"],
                result["dataset_id"],
                result["provider"],
                result["data_kind"],
                result["revision"],
                result["experiment_id"],
                result["strategy_version"],
            ]
            for i, f in enumerate(result["fills"])
        ]
        if fill_rows:
            self.store.executemany_duck(
                """INSERT OR REPLACE INTO backtest_fills VALUES
                   (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                fill_rows,
            )
        self.store.meta_execute(
            """INSERT OR REPLACE INTO experiment_runs
               (run_id, strategy_id, strategy_version, config_json, dataset_id,
                seed, result_json, created_at, provider, data_kind, revision,
                experiment_id, policy, kind)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                result["strategy_id"],
                result["strategy_version"],
                safe_dumps(result["config"]),
                result["dataset_id"],
                result["seed"],
                safe_dumps(
                    {
                        k: v
                        for k, v in result.items()
                        if k not in ("equity_curve", "trades", "fills")
                    }
                ),
                datetime.now(UTC).isoformat(),
                result["provider"],
                result["data_kind"],
                result["revision"],
                result["experiment_id"],
                result["policy"],
                result["kind"],
            ),
        )
