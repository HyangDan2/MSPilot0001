"""Backtest: reproducibility, no lookahead, costs, metrics."""

from __future__ import annotations


def _daily_bars(seeded_services, instrument_id="005930"):
    return seeded_services.store.query_bars_df(
        "SELECT * FROM price_bars WHERE instrument_id = ? AND interval = '1d' ORDER BY bar_start",
        [instrument_id],
    )


def test_backtest_reproducible_same_config(seeded_services):
    bars = _daily_bars(seeded_services)
    r1 = seeded_services.backtest_engine.run("momentum", "005930", bars, "ds-mock", seed=42)
    r2 = seeded_services.backtest_engine.run("momentum", "005930", bars, "ds-mock", seed=42)
    assert r1["run_id"] == r2["run_id"]
    assert r1["final_equity"] == r2["final_equity"]
    assert r1["equity_curve"] == r2["equity_curve"]
    assert r1["trades"] == r2["trades"]
    assert r1["cumulative_return"] == r2["cumulative_return"]


def test_backtest_metrics_present_and_costs_reflected(seeded_services):
    bars = _daily_bars(seeded_services)
    result = seeded_services.backtest_engine.run(
        "mean_reversion", "005930", bars, "ds-mock", seed=7
    )
    for key in (
        "cumulative_return",
        "expected_return_per_trade",
        "win_rate",
        "profit_factor",
        "max_drawdown",
        "trade_count",
        "trading_costs",
        "equity_curve",
    ):
        assert key in result
    assert 0.0 <= result["win_rate"] <= 1.0
    assert 0.0 <= result["max_drawdown"] <= 1.0
    assert result["data_kind"] == "mock"
    if result["trade_count"] > 0:
        assert result["trading_costs"] > 0  # fee + slippage on every fill


def test_no_same_bar_execution(seeded_services):
    """Every trade entry happens strictly after the bar that produced its signal."""
    bars = _daily_bars(seeded_services)
    result = seeded_services.backtest_engine.run("momentum", "005930", bars, "ds-mock", seed=42)
    bar_starts = [str(t) for t in bars["bar_start"].tolist()]
    for trade in result["trades"]:
        assert trade["entry_ts"] in bar_starts
        entry_idx = bar_starts.index(trade["entry_ts"])
        # Signal was computed on bar entry_idx - 1 at the earliest (needs 60 bars).
        assert entry_idx >= 60
        # Exit is at a later bar than entry.
        assert trade["exit_ts"] > trade["entry_ts"]
