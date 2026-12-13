"""Backtest Engine (TASK-05) — simulation on a fixed dataset.

Rules (DATA_CONTRACT.md §5):
- Fixed dataset + fixed code version + fixed config + fixed seed
  ⇒ identical result (reproducibility is tested in the test suite).
- No lookahead: signals are computed from bars available at the decision
  time; execution happens at the NEXT bar's open — never on the same bar
  whose close produced the signal.
- Costs are always reflected: fee (default 0.015% per side) + slippage
  (default 5 bp) on every fill.
- Long-only, one position per instrument, full-capital allocation per
  trade in this PoC (position sizing is a later decision, not a hidden
  assumption — it is recorded in the run config).

Metrics: cumulative return, expected return per trade, win rate, profit
factor, maximum drawdown, trade count, trading costs, equity curve.
Mock results are labelled ``data_kind: mock`` and are never presented
as real investment performance.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime

import numpy as np
import pandas as pd

from ..jsonutil import dumps as safe_dumps
from .strategies import STRATEGIES, ExecutionPolicy, evaluate_strategy, get_policy
from .strategy_library import LIBRARY

logger = logging.getLogger(__name__)


class BacktestEngine:
    def __init__(self, store) -> None:
        self.store = store

    def run(
        self,
        strategy_id: str,
        instrument_id: str,
        bars: pd.DataFrame,
        dataset_id: str,
        seed: int = 42,
        fee_rate: float = 0.00015,
        slippage_bp: float = 5.0,
        initial_capital: float = 10_000_000.0,
        params: dict | None = None,
        policy: str | ExecutionPolicy = "swing",
        cancel_flag=None,
    ) -> dict:
        """Run a backtest on a chronological daily-bar frame.

        ``bars`` must be the fixed dataset (already point-in-time valid).
        The signal at bar ``i`` is executed at bar ``i+1`` open.
        """
        strategy = STRATEGIES.get(strategy_id) or LIBRARY.get(strategy_id)
        if strategy is None:
            raise ValueError(f"unknown strategy: {strategy_id}")
        policy = get_policy(policy) if isinstance(policy, str) else policy
        merged_params = {**policy.strategy_params.get(strategy_id, {}), **(params or {})}
        min_bars = policy.ma_long + 1
        if bars is None or len(bars) < min_bars:
            raise ValueError(
                f"backtest needs at least {min_bars} {policy.interval} bars "
                f"for policy {policy.name}"
            )
        bars = bars.sort_values("bar_start").reset_index(drop=True)
        close = pd.to_numeric(bars["close"], errors="coerce").astype(float).to_numpy()
        opens = pd.to_numeric(bars["open"], errors="coerce").astype(float).to_numpy()
        bar_starts = bars["bar_start"].tolist()

        # Experiment identity: capital, parameters, policy, and the actual
        # data content all distinguish runs (Stage 01 additional checks).
        data_hash = hashlib.sha256(
            pd.util.hash_pandas_object(
                bars[["bar_start", "open", "high", "low", "close", "volume"]],
                index=False,
            ).values.tobytes()
        ).hexdigest()
        run_id = hashlib.sha256(
            json.dumps(
                {
                    "strategy": strategy_id,
                    "version": strategy.version,
                    "instrument": instrument_id,
                    "dataset": dataset_id,
                    "data_hash": data_hash,
                    "seed": seed,
                    "fee": fee_rate,
                    "slippage_bp": slippage_bp,
                    "initial_capital": initial_capital,
                    "params": merged_params,
                    "policy": policy.name,
                    "interval": policy.interval,
                    "bars": len(bars),
                    "first_bar": str(bar_starts[0]),
                    "last_bar": str(bar_starts[-1]),
                },
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()[:16]

        from .features import compute_features

        cash = initial_capital
        equity = initial_capital
        equity_curve: list[dict] = [{"ts": str(bar_starts[0]), "equity": equity}]
        trades: list[dict] = []
        position: dict | None = None  # open long position
        peak = equity
        max_dd = 0.0
        total_fees = 0.0

        # Decision at bar i uses bars[0..i] only (closed bars), executed at i+1 open.
        for i in range(policy.ma_long, len(bars) - 1):
            if cancel_flag is not None and cancel_flag.is_set():
                # Cancelled mid-run: persist nothing partial as final.
                return {"cancelled": True, "run_id": run_id}
            window = bars.iloc[: i + 1]
            if strategy_id in LIBRARY:
                # Stage 03 library strategies evaluate on the same PIT
                # window; capability-gated ones withhold (no aux data in
                # a fixed-dataset backtest unless Stage 05 supplies it).
                result = evaluate_strategy(
                    strategy_id,
                    window,
                    bar_starts[i],
                    dataset_id,
                    instrument_id,
                    params=merged_params,
                    policy=policy,
                    capabilities=frozenset({"historical_bars", "intraday_bars"}),
                )
                signal = result.signal
            else:
                try:
                    feats = compute_features(
                        window,
                        bar_starts[i],
                        ma_short=policy.ma_short,
                        ma_long=policy.ma_long,
                    )
                except Exception:  # one bad bar must not abort the backtest
                    logger.exception("feature computation failed at bar %d, skipping", i)
                    continue
                signal, _score, _why = strategy.evaluate(feats, merged_params)
            next_open = opens[i + 1]
            next_ts = bar_starts[i + 1]
            slip = slippage_bp / 10000.0
            # Intraday policy: never hold overnight — force-exit at the
            # last bar of the session (next bar belongs to a new day).
            session_end = policy.force_exit_session_end and (
                str(next_ts)[:10] != str(bar_starts[i])[:10]
            )
            if signal == "BUY" and position is None and not session_end:
                fill = next_open * (1 + slip)
                # F02: affordable quantity includes the buy commission on
                # the full notional: qty*fill*(1+fee_rate) <= cash.
                qty = int(cash // (fill * (1 + fee_rate)))
                if qty <= 0:
                    continue
                buy_fee = qty * fill * fee_rate
                cost = qty * fill + buy_fee
                cash -= cost
                position = {
                    "entry_ts": next_ts,
                    "entry_price": fill,
                    "quantity": qty,
                    "cost": cost,
                    "buy_fee": buy_fee,
                }
                total_fees += buy_fee
            elif position is not None and (signal == "SELL" or session_end):
                # Session-end force-exit fills at this session's last close;
                # a strategy SELL fills at the next bar's open.
                fill = close[i] * (1 - slip) if session_end else next_open * (1 - slip)
                exit_ts = bar_starts[i] if session_end else next_ts
                sell_fee = fill * position["quantity"] * fee_rate
                proceeds = position["quantity"] * fill - sell_fee
                pnl = proceeds - position["cost"]
                total_fees += sell_fee
                cash += proceeds
                trades.append(
                    {
                        "instrument_id": instrument_id,
                        "side": "LONG",
                        "entry_ts": str(position["entry_ts"]),
                        "entry_price": round(position["entry_price"], 2),
                        "exit_ts": str(exit_ts),
                        "exit_price": round(fill, 2),
                        "quantity": position["quantity"],
                        "buy_fee": round(position["buy_fee"], 2),
                        "sell_fee": round(sell_fee, 2),
                        "fee": round(position["buy_fee"] + sell_fee, 2),
                        "slippage": round(
                            position["quantity"] * (close[i] if session_end else next_open) * slip,
                            2,
                        ),
                        "pnl": round(pnl, 2),
                        "return_pct": round(pnl / position["cost"], 6),
                    }
                )
                position = None
            # Equity = cash + position marked at close.
            mark = cash
            if position is not None:
                mark = cash + position["quantity"] * close[i + 1]
            peak = max(peak, mark)
            if peak > 0:
                max_dd = max(max_dd, (peak - mark) / peak)
            equity_curve.append({"ts": str(bar_starts[i + 1]), "equity": round(mark, 2)})

        # Close any open position at the last bar's close (forced exit, recorded).
        if position is not None:
            fill = close[-1] * (1 - slip)
            fee = fill * position["quantity"] * fee_rate
            proceeds = position["quantity"] * fill - fee
            pnl = proceeds - position["cost"]
            total_fees += fee
            cash += proceeds
            trades.append(
                {
                    "instrument_id": instrument_id,
                    "side": "LONG",
                    "entry_ts": str(position["entry_ts"]),
                    "entry_price": round(position["entry_price"], 2),
                    "exit_ts": str(bar_starts[-1]),
                    "exit_price": round(fill, 2),
                    "quantity": position["quantity"],
                    "buy_fee": round(position["buy_fee"], 2),
                    "sell_fee": round(fee, 2),
                    "fee": round(position["buy_fee"] + fee, 2),
                    "slippage": round(position["quantity"] * close[-1] * slip, 2),
                    "pnl": round(pnl, 2),
                    "return_pct": round(pnl / position["cost"], 6),
                }
            )
            equity = cash
            equity_curve.append({"ts": str(bar_starts[-1]), "equity": round(equity, 2)})

        if position is None:
            equity = cash
        wins = [t for t in trades if t["pnl"] > 0]
        losses = [t for t in trades if t["pnl"] <= 0]
        gross_profit = sum(t["pnl"] for t in wins)
        gross_loss = abs(sum(t["pnl"] for t in losses))
        cum_return = (equity - initial_capital) / initial_capital
        result = {
            "run_id": run_id,
            "strategy_id": strategy_id,
            "strategy_version": strategy.version,
            "instrument_id": instrument_id,
            "dataset_id": dataset_id,
            "data_kind": "mock",
            "seed": seed,
            "initial_capital": initial_capital,
            "final_equity": round(equity, 2),
            "cumulative_return": round(cum_return, 6),
            "expected_return_per_trade": round(
                float(np.mean([t["return_pct"] for t in trades])) if trades else 0.0, 6
            ),
            "win_rate": round(len(wins) / len(trades), 4) if trades else 0.0,
            "profit_factor": round(gross_profit / gross_loss, 4)
            if gross_loss > 0
            # JSON has no infinity: no losing trades => null (undefined),
            # no trades at all => 0.0.
            else (None if gross_profit > 0 else 0.0),
            "max_drawdown": round(max_dd, 6),
            "trade_count": len(trades),
            "trading_costs": round(total_fees, 2),
            "equity_curve": equity_curve,
            "trades": trades,
            "policy": policy.name,
            "interval": policy.interval,
            "data_hash": data_hash,
            "config": {
                "fee_rate": fee_rate,
                "slippage_bp": slippage_bp,
                "params": merged_params,
                "policy": policy.name,
                "interval": policy.interval,
                "initial_capital": initial_capital,
                "bars": len(bars),
            },
        }
        self._persist(run_id, result)
        return result

    def _persist(self, run_id: str, result: dict) -> None:
        trades = result["trades"]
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
            ]
            for i, t in enumerate(trades)
        ]
        if rows:
            self.store.executemany_duck(
                """INSERT OR REPLACE INTO backtest_trades
                   (run_id, trade_id, instrument_id, side, entry_ts, entry_price,
                    exit_ts, exit_price, quantity, fee, slippage, pnl, return_pct)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
        eq_rows = [[run_id, e["ts"], e["equity"]] for e in result["equity_curve"]]
        self.store.executemany_duck(
            "INSERT OR REPLACE INTO backtest_equity (run_id, ts, equity) VALUES (?, ?, ?)",
            eq_rows,
        )
        self.store.meta_execute(
            """INSERT OR REPLACE INTO experiment_runs
               (run_id, strategy_id, strategy_version, config_json, dataset_id,
                seed, result_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                result["strategy_id"],
                result["strategy_version"],
                safe_dumps(result["config"]),
                result["dataset_id"],
                result["seed"],
                safe_dumps(
                    {k: v for k, v in result.items() if k not in ("equity_curve", "trades")}
                ),
                datetime.now().isoformat(),
            ),
        )
