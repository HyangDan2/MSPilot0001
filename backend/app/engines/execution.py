"""Execution & cost model (WO-MSP-0002 Stage 05, B0.5).

The single authoritative fill/cost model shared by the portfolio
backtest engine and the internal paper-trading engine, so both report
identical economics for identical inputs. It replaces the Stage 04
alpha placeholder cost policy as the source of truth (alpha keeps its
round-trip fraction for net-EV, with the same defaults).

Model (all assumptions explicit, all configurable):

- **Reference price** is the execution bar's open. A decision made on
  bar ``t`` close executes no earlier than bar ``t + 1 + latency``
  open — never on the signal bar (no look-ahead).
- **Slippage** moves the fill adversely by ``slippage_bp`` from the
  reference, capped inside the bar's [low, high] range (a fill cannot
  print outside the bar that contains it). The slippage *cost* is the
  adverse difference vs the reference price times quantity.
- **Commission** is charged per side on filled notional
  (``commission_rate``). **Transaction tax** is charged on sells only
  (``sell_tax_rate``; Korean equities default 0.18%).
- **Partial fills**: filled quantity per bar is capped at
  ``participation_rate`` of the bar's volume (``None`` = unlimited).
  The remainder stays pending (paper) or is recorded unfilled
  (backtest order expires after its execution bar unless
  ``order_ttl_bars`` allows retries on later bars).
- **Trading halt**: a bar with zero volume (or an explicit halt flag)
  produces no fill; the order is not silently executed at a stale
  price.
- **Gap risk** is inherent: execution at the next open means an
  overnight/intrabar gap is borne in full. Nothing in the model
  assumes the signal-bar close is achievable.

Undefined metrics are ``None`` (JSON null) — never inf, never a
fabricated 0. Mock results are labelled by the caller and are never
presented as real investment performance.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    """Authoritative trading-cost assumptions (Stage 05)."""

    commission_rate: float = 0.00015  # per side, fraction of notional (1.5 bp)
    sell_tax_rate: float = 0.0018  # sell side only (18 bp, KRX default)
    slippage_bp: float = 5.0  # adverse, per fill
    participation_rate: float | None = None  # max fraction of bar volume
    latency_bars: int = 0  # extra bars between decision and execution

    def __post_init__(self) -> None:
        if self.commission_rate < 0 or self.sell_tax_rate < 0 or self.slippage_bp < 0:
            raise ValueError("cost rates must be non-negative")
        if self.participation_rate is not None and not (0 < self.participation_rate <= 1):
            raise ValueError("participation_rate must be in (0, 1]")
        if self.latency_bars < 0:
            raise ValueError("latency_bars must be >= 0")

    @property
    def round_trip_fraction(self) -> float:
        """Round-trip cost fraction (matches alpha CostPolicy defaults)."""
        return 2 * self.commission_rate + self.sell_tax_rate + 2 * self.slippage_bp / 10_000.0

    def to_dict(self) -> dict:
        return {
            "commission_rate": self.commission_rate,
            "sell_tax_rate": self.sell_tax_rate,
            "slippage_bp": self.slippage_bp,
            "participation_rate": self.participation_rate,
            "latency_bars": self.latency_bars,
            "round_trip_fraction": self.round_trip_fraction,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> CostModel:
        if not data:
            return cls()
        allowed = {
            "commission_rate",
            "sell_tax_rate",
            "slippage_bp",
            "participation_rate",
            "latency_bars",
        }
        return cls(**{k: v for k, v in data.items() if k in allowed})


@dataclass(frozen=True)
class Fill:
    side: str  # BUY / SELL
    quantity: int  # filled quantity (0 = no fill)
    requested_quantity: int
    price: float  # fill price (reference when quantity == 0)
    reference_price: float
    commission: float
    tax: float
    slippage_cost: float  # adverse vs reference, >= 0
    halted: bool = False

    @property
    def notional(self) -> float:
        return self.price * self.quantity

    @property
    def total_cost(self) -> float:
        return self.commission + self.tax + self.slippage_cost

    def cash_delta(self) -> float:
        """Signed cash change: buys pay notional+commission, sells
        receive notional-commission-tax. Slippage is already inside
        the fill price, so it is not charged twice."""
        if self.side == "BUY":
            return -(self.notional + self.commission)
        return self.notional - self.commission - self.tax


def simulate_fill(
    side: str,
    quantity: int,
    *,
    open_price: float,
    high: float,
    low: float,
    volume: float,
    cost: CostModel,
    halted: bool = False,
) -> Fill:
    """Simulate one bar's fill for a market order.

    ``quantity`` is the requested (remaining) quantity. Returns a
    :class:`Fill` with ``quantity == 0`` when halted or when the
    participation cap rounds to zero — never a fabricated fill.
    """
    if side not in ("BUY", "SELL"):
        raise ValueError(f"side must be BUY or SELL, got {side!r}")
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    reference = float(open_price)
    if halted or volume is None or float(volume) <= 0:
        return Fill(side, 0, quantity, reference, reference, 0.0, 0.0, 0.0, halted=True)
    filled = quantity
    if cost.participation_rate is not None:
        cap = int(float(volume) * cost.participation_rate)
        filled = min(quantity, cap)
    if filled <= 0:
        return Fill(side, 0, quantity, reference, reference, 0.0, 0.0, 0.0)
    slip = cost.slippage_bp / 10_000.0
    if side == "BUY":
        price = min(reference * (1 + slip), float(high)) if high else reference * (1 + slip)
        price = max(price, reference)  # slippage never improves the fill
    else:
        price = max(reference * (1 - slip), float(low)) if low else reference * (1 - slip)
        price = min(price, reference)
    notional = price * filled
    commission = notional * cost.commission_rate
    tax = notional * cost.sell_tax_rate if side == "SELL" else 0.0
    slippage_cost = abs(price - reference) * filled
    return Fill(
        side=side,
        quantity=filled,
        requested_quantity=quantity,
        price=price,
        reference_price=reference,
        commission=commission,
        tax=tax,
        slippage_cost=slippage_cost,
    )


def affordable_quantity(cash: float, price: float, cost: CostModel) -> int:
    """Max buy quantity whose notional + commission fits in cash.

    Uses the slipped price estimate (reference is unknown pre-fill in
    sizing contexts, so callers pass the decision-bar close and the
    engine re-checks affordability at the actual fill price).
    """
    if price <= 0 or cash <= 0:
        return 0
    slipped = price * (1 + cost.slippage_bp / 10_000.0)
    return int(cash // (slipped * (1 + cost.commission_rate)))


# -- performance metrics -----------------------------------------------------
# Every metric that is undefined for the given inputs is None.


def _r(x: float | None, nd: int = 6) -> float | None:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), nd)


def compute_metrics(
    *,
    initial_capital: float,
    final_equity: float,
    equity_curve: list[float],
    trade_pnls: list[float],
    trade_returns: list[float],
    periods_per_year: float,
    total_costs: float,
    traded_notional: float,
    avg_exposure: float | None,
    ordered_quantity: int,
    filled_quantity: int,
) -> dict:
    """Portfolio metrics; undefined values are None, never inf/0-faked.

    ``equity_curve`` is per-bar marked equity (including the initial
    point). Sharpe/Sortino use per-bar simple returns, risk-free = 0,
    annualised by sqrt(periods_per_year). Annualised return uses the
    number of bars in the curve as the elapsed periods.
    """
    n_trades = len(trade_pnls)
    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p <= 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))

    total_return = (
        (final_equity - initial_capital) / initial_capital if initial_capital > 0 else None
    )
    periods = max(0, len(equity_curve) - 1)
    annualized = None
    if total_return is not None and periods > 0 and periods_per_year > 0:
        growth = final_equity / initial_capital if initial_capital > 0 else 0.0
        if growth > 0:
            annualized = growth ** (periods_per_year / periods) - 1

    # Drawdown on the marked curve.
    peak = -math.inf
    max_dd = 0.0
    for eq in equity_curve:
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)

    bar_returns = [
        equity_curve[i] / equity_curve[i - 1] - 1
        for i in range(1, len(equity_curve))
        if equity_curve[i - 1] > 0
    ]
    sharpe = sortino = None
    if len(bar_returns) >= 2:
        mean = sum(bar_returns) / len(bar_returns)
        var = sum((r - mean) ** 2 for r in bar_returns) / (len(bar_returns) - 1)
        std = math.sqrt(var)
        if std > 0:
            sharpe = mean / std * math.sqrt(periods_per_year)
        downside = [min(r, 0.0) for r in bar_returns]
        dd_var = sum(d * d for d in downside) / len(bar_returns)
        dd = math.sqrt(dd_var)
        if dd > 0:
            sortino = mean / dd * math.sqrt(periods_per_year)

    calmar = None
    if annualized is not None and max_dd > 0:
        calmar = annualized / max_dd

    avg_equity = sum(equity_curve) / len(equity_curve) if equity_curve else None
    turnover = traded_notional / avg_equity if avg_equity and avg_equity > 0 else None
    fill_rate = filled_quantity / ordered_quantity if ordered_quantity > 0 else None

    return {
        "total_return": _r(total_return),
        "annualized_return": _r(annualized),
        "expectancy": _r(sum(trade_pnls) / n_trades, 2) if n_trades else None,
        "expected_return_per_trade": (
            _r(sum(trade_returns) / len(trade_returns)) if trade_returns else None
        ),
        "win_rate": _r(len(wins) / n_trades, 4) if n_trades else None,
        "profit_factor": _r(gross_profit / gross_loss, 4) if gross_loss > 0 else None,
        "max_drawdown": _r(max_dd),
        "sharpe": _r(sharpe, 4),
        "sortino": _r(sortino, 4),
        "calmar": _r(calmar, 4),
        "turnover": _r(turnover, 4),
        "avg_exposure": _r(avg_exposure, 4),
        "fill_rate": _r(fill_rate, 4),
        "trading_costs": _r(total_costs, 2),
        "trade_count": n_trades,
    }
