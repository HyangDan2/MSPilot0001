"""Stage 05 execution model: hand-computed fills, costs, metrics."""

from __future__ import annotations

import pytest

from app.engines.execution import (
    CostModel,
    affordable_quantity,
    compute_metrics,
    simulate_fill,
)

COST = CostModel(commission_rate=0.00015, sell_tax_rate=0.0018, slippage_bp=5.0)


def test_buy_fill_hand_computed():
    fill = simulate_fill(
        "BUY", 100, open_price=10_000, high=10_200, low=9_900, volume=50_000, cost=COST
    )
    # Slippage 5bp adverse: 10000 * 1.0005 = 10005, inside bar range.
    assert fill.price == pytest.approx(10_005)
    assert fill.quantity == 100
    assert fill.commission == pytest.approx(100 * 10_005 * 0.00015)
    assert fill.tax == 0.0  # tax is sell-side only
    assert fill.slippage_cost == pytest.approx(5 * 100)
    assert fill.cash_delta() == pytest.approx(-(100 * 10_005 + 100 * 10_005 * 0.00015))


def test_sell_fill_tax_and_slippage():
    fill = simulate_fill(
        "SELL", 100, open_price=10_000, high=10_100, low=9_800, volume=50_000, cost=COST
    )
    assert fill.price == pytest.approx(9_995)  # 10000 * (1 - 0.0005)
    assert fill.tax == pytest.approx(100 * 9_995 * 0.0018)
    assert fill.commission == pytest.approx(100 * 9_995 * 0.00015)
    assert fill.cash_delta() == pytest.approx(
        100 * 9_995 - 100 * 9_995 * 0.00015 - 100 * 9_995 * 0.0018
    )


def test_slippage_capped_inside_bar():
    # Buy slippage would print above the bar high: capped at high.
    fill = simulate_fill(
        "BUY", 10, open_price=10_000, high=10_002, low=9_900, volume=50_000, cost=COST
    )
    assert fill.price == pytest.approx(10_002)
    # Sell slippage capped at low.
    fill = simulate_fill(
        "SELL", 10, open_price=10_000, high=10_100, low=9_998, volume=50_000, cost=COST
    )
    assert fill.price == pytest.approx(9_998)


def test_partial_fill_participation_cap():
    cost = CostModel(participation_rate=0.1)
    fill = simulate_fill(
        "BUY", 1_000, open_price=10_000, high=10_100, low=9_900, volume=3_000, cost=cost
    )
    assert fill.quantity == 300  # 10% of 3000
    assert fill.requested_quantity == 1_000


def test_halt_no_fill():
    fill = simulate_fill(
        "BUY", 100, open_price=10_000, high=10_000, low=10_000, volume=0, cost=COST
    )
    assert fill.quantity == 0 and fill.halted
    fill = simulate_fill(
        "SELL",
        100,
        open_price=10_000,
        high=10_100,
        low=9_900,
        volume=50_000,
        cost=COST,
        halted=True,
    )
    assert fill.quantity == 0 and fill.halted


def test_gap_borne_at_next_open():
    # Signal-bar close 10,000; next bar gaps to 11,000 open. The fill
    # references the gapped open — the gap is borne in full.
    fill = simulate_fill(
        "BUY", 100, open_price=11_000, high=11_200, low=10_900, volume=50_000, cost=COST
    )
    assert fill.reference_price == 11_000
    assert fill.price == pytest.approx(11_000 * 1.0005)


def test_affordable_quantity_includes_fees():
    # cash 1,000,000, price 10,000, slip 5bp, commission 1.5bp:
    # unit cost = 10005 * 1.00015 = 10006.50075 -> 99 shares.
    assert affordable_quantity(1_000_000, 10_000, COST) == 99
    assert affordable_quantity(0, 10_000, COST) == 0


def test_metrics_undefined_are_none_not_inf_or_zero():
    m = compute_metrics(
        initial_capital=1_000_000,
        final_equity=1_000_000,
        equity_curve=[1_000_000, 1_000_000, 1_000_000],
        trade_pnls=[],
        trade_returns=[],
        periods_per_year=252,
        total_costs=0.0,
        traded_notional=0.0,
        avg_exposure=0.0,
        ordered_quantity=0,
        filled_quantity=0,
    )
    assert m["total_return"] == 0.0
    assert m["win_rate"] is None
    assert m["profit_factor"] is None
    assert m["expectancy"] is None
    assert m["sharpe"] is None  # zero variance
    assert m["sortino"] is None  # no downside
    assert m["calmar"] is None  # zero drawdown
    assert m["fill_rate"] is None
    assert m["trade_count"] == 0


def test_metrics_hand_computed():
    # Equity 100 -> 110 -> 99 -> 108.9: returns +10%, -10%, +10%.
    m = compute_metrics(
        initial_capital=100.0,
        final_equity=108.9,
        equity_curve=[100.0, 110.0, 99.0, 108.9],
        trade_pnls=[20.0, -10.0, 5.0],
        trade_returns=[0.2, -0.1, 0.05],
        periods_per_year=252,
        total_costs=3.0,
        traded_notional=300.0,
        avg_exposure=0.5,
        ordered_quantity=200,
        filled_quantity=150,
    )
    assert m["total_return"] == pytest.approx(0.089)
    assert m["max_drawdown"] == pytest.approx(0.10)  # 110 -> 99
    assert m["win_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert m["profit_factor"] == pytest.approx(25 / 10)
    assert m["expectancy"] == pytest.approx(5.0)
    assert m["fill_rate"] == pytest.approx(0.75)
    assert m["turnover"] == pytest.approx(300 / ((100 + 110 + 99 + 108.9) / 4), abs=1e-4)
    assert m["sharpe"] is not None and m["sortino"] is not None
    # Annualised: 3 periods at 252/yr.
    assert m["annualized_return"] == pytest.approx(1.089 ** (252 / 3) - 1, rel=1e-5)
    assert m["calmar"] == pytest.approx(m["annualized_return"] / 0.10, rel=1e-3)


def test_cost_model_defaults_match_alpha_placeholder():
    # Stage 05 authoritative defaults keep Stage 04 net-EV economics.
    assert CostModel().round_trip_fraction == pytest.approx(0.0031)
