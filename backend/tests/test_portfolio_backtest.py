"""Stage 05 portfolio backtest: allocation, caps, barriers, corporate
actions, PIT discipline, persistence identity, comparison."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from app.engines.execution import CostModel
from app.engines.portfolio_backtest import PortfolioBacktestEngine, PortfolioConfig


def make_bars(prices, volumes=None, start=datetime(2026, 9, 1, tzinfo=UTC)):
    rows = []
    for i, p in enumerate(prices):
        rows.append(
            {
                "bar_start": start + timedelta(days=i),
                "open": float(p),
                "high": float(p) * 1.01,
                "low": float(p) * 0.99,
                "close": float(p),
                "volume": float(volumes[i]) if volumes else 100_000 + i * 5_000,
                "revision": 1,
                "provider": "mock",
            }
        )
    return pd.DataFrame(rows)


def rising(n=100):
    return [100 + i * 0.5 for i in range(n)]


ENGINE = PortfolioBacktestEngine(store=None)


def test_portfolio_cash_identity_and_costs():
    frames = {"005930": make_bars(rising()), "000660": make_bars([p * 2 for p in rising()])}
    r = ENGINE.run(
        "momentum",
        frames,
        "ds-test",
        config=PortfolioConfig(initial_capital=10_000_000, max_positions=2, max_position_pct=0.5),
    )
    assert r["data_kind"] == "mock"
    assert r["trade_count"] == 2
    # Cash identity: final = capital + Σ trade PnL (costs inside PnL).
    assert r["final_equity"] == pytest.approx(
        r["initial_capital"] + sum(t["pnl"] for t in r["trades"]), abs=0.05
    )
    # Every fill paid commission; sells also paid tax.
    assert all(f["commission"] > 0 for f in r["fills"])
    assert all(f["tax"] > 0 for f in r["fills"] if f["side"] == "SELL")
    assert r["metrics"]["trading_costs"] > 0
    # Entry fill references the execution bar open (next bar after signal).
    buy = next(f for f in r["fills"] if f["side"] == "BUY")
    assert buy["price"] == pytest.approx(buy["reference_price"] * 1.0005, abs=0.01)


def test_max_positions_and_exposure_caps():
    frames = {f"00000{i}": make_bars(rising()) for i in range(5)}
    r = ENGINE.run(
        "momentum",
        frames,
        "ds-caps",
        config=PortfolioConfig(
            initial_capital=10_000_000, max_positions=2, max_exposure_pct=0.6, max_position_pct=0.4
        ),
    )
    assert r["trade_count"] <= 2
    # Caps bind at decision/fill time; marked exposure afterwards may
    # drift above the cap as positions appreciate (no forced trimming).
    first_invested = next(e for e in r["equity_curve"] if e["exposure"] > 0)
    assert first_invested["exposure"] <= 0.6 + 0.01
    # A tighter exposure cap binds allocation even with free slots:
    # 5 candidates, 5 slots, but only 30% gross may be allocated.
    tight = ENGINE.run(
        "momentum",
        frames,
        "ds-caps-tight",
        config=PortfolioConfig(
            initial_capital=10_000_000, max_positions=5, max_exposure_pct=0.3, max_position_pct=0.4
        ),
    )
    first_tight = next(e for e in tight["equity_curve"] if e["exposure"] > 0)
    assert first_tight["exposure"] <= 0.3 + 0.01
    # All 5 fit, but each is sized down to the cap (uncapped ~100%).
    uncapped = ENGINE.run(
        "momentum",
        frames,
        "ds-caps-uncapped",
        config=PortfolioConfig(
            initial_capital=10_000_000, max_positions=5, max_exposure_pct=1.0, max_position_pct=0.4
        ),
    )
    assert tight["metrics"]["avg_exposure"] < uncapped["metrics"]["avg_exposure"] - 0.2


def test_latency_delays_execution():
    frames = {"005930": make_bars(rising())}
    base = ENGINE.run(
        "momentum", frames, "ds-lat", config=PortfolioConfig(max_positions=1, max_position_pct=1.0)
    )
    delayed = ENGINE.run(
        "momentum",
        frames,
        "ds-lat",
        config=PortfolioConfig(
            max_positions=1, max_position_pct=1.0, cost=CostModel(latency_bars=3)
        ),
    )
    base_entry = base["trades"][0]["entry_ts"]
    delayed_entry = delayed["trades"][0]["entry_ts"]
    assert delayed_entry > base_entry
    delta = datetime.fromisoformat(delayed_entry) - datetime.fromisoformat(base_entry)
    assert delta.days == 3


def test_partial_fill_and_ttl_expiry():
    # Tiny volume + participation cap: buy can only fill a few shares.
    prices = rising()
    volumes = [1_000] * len(prices)
    # Momentum needs volume expansion; make volume grow but stay small.
    volumes = [500 + i * 10 for i in range(len(prices))]
    frames = {"005930": make_bars(prices, volumes)}
    r = ENGINE.run(
        "momentum",
        frames,
        "ds-partial",
        config=PortfolioConfig(
            max_positions=1,
            max_position_pct=1.0,
            order_ttl_bars=1,
            cost=CostModel(participation_rate=0.01),
        ),
    )
    assert r["metrics"]["fill_rate"] is not None
    assert r["metrics"]["fill_rate"] < 0.05
    assert any(o["status"] in ("partial_expired", "unfilled") for o in r["orders"])


def test_halt_bar_no_fill():
    prices = rising()
    volumes = [100_000 + i * 5_000 for i in range(len(prices))]
    # Halt every bar after the first possible decision (idx >= 60):
    # the buy order must never fill at a stale price.
    volumes = [v if i < 60 else 0 for i, v in enumerate(volumes)]
    frames = {"005930": make_bars(prices, volumes)}
    r = ENGINE.run(
        "momentum", frames, "ds-halt", config=PortfolioConfig(max_positions=1, max_position_pct=1.0)
    )
    assert r["trade_count"] == 0
    assert r["final_equity"] == r["initial_capital"]
    assert any(o.get("reason") == "halted" for o in r["orders"])


def test_same_bar_barrier_conservative_default_and_sensitivity():
    prices = rising(80)
    bars = make_bars(prices)
    # After entry (~bar 60, price ~130), craft a bar that touches both
    # +5% target and -3% stop in the same bar.
    idx = 70
    bars.loc[idx, "high"] = 200.0
    bars.loc[idx, "low"] = 50.0
    r = ENGINE.run(
        "momentum",
        {"005930": bars},
        "ds-barrier",
        config=PortfolioConfig(
            max_positions=1, max_position_pct=1.0, target_pct=0.05, stop_pct=0.03
        ),
    )
    assert r["trades"][0]["exit_reason"] == "stop"  # conservative headline
    assert r["sensitivity"] is not None
    opt = r["sensitivity"]["optimistic_target_first"]
    assert opt["final_equity"] > r["final_equity"]
    assert opt["final_equity_delta_vs_conservative"] > 0


def test_corporate_actions_split_and_dividend():
    prices = rising(100)
    bars = make_bars(prices)
    entry_day = (datetime(2026, 9, 1, tzinfo=UTC) + timedelta(days=70)).date().isoformat()
    div_day = (datetime(2026, 9, 1, tzinfo=UTC) + timedelta(days=75)).date().isoformat()
    actions = {
        "005930": [
            {
                "action_type": "split",
                "effective_date": entry_day,
                "ratio": 2.0,
                "cash_amount": None,
            },
            {
                "action_type": "dividend",
                "effective_date": div_day,
                "ratio": None,
                "cash_amount": 100.0,
            },
        ]
    }
    plain = ENGINE.run(
        "momentum",
        {"005930": bars},
        "ds-ca",
        config=PortfolioConfig(max_positions=1, max_position_pct=1.0),
    )
    with_ca = ENGINE.run(
        "momentum",
        {"005930": bars},
        "ds-ca",
        config=PortfolioConfig(max_positions=1, max_position_pct=1.0),
        corporate_actions=actions,
    )
    assert with_ca["trades"][0]["quantity"] == plain["trades"][0]["quantity"] * 2
    assert with_ca["trades"][0]["dividend_income"] > 0
    assert with_ca["final_equity"] > plain["final_equity"]
    assert all(e["applied"] for e in with_ca["corporate_action_events"])
    # Cash identity still holds with dividends inside trade PnL.
    assert with_ca["final_equity"] == pytest.approx(
        with_ca["initial_capital"] + sum(t["pnl"] for t in with_ca["trades"]), abs=0.05
    )


def test_no_lookahead_future_mutation():
    prices = rising(80) + [140 - i for i in range(20)]
    frames = {"005930": make_bars(prices)}
    cfg = PortfolioConfig(max_positions=1, max_position_pct=1.0)
    base = ENGINE.run("momentum", frames, "ds-pit", config=cfg)
    mutated_prices = prices[:75] + [p * 3 for p in prices[75:]]
    mutated = ENGINE.run("momentum", {"005930": make_bars(mutated_prices)}, "ds-pit", config=cfg)
    # Equity curve up to the mutation point is identical.
    cut = str(datetime(2026, 9, 1, tzinfo=UTC) + timedelta(days=74))
    base_curve = [e for e in base["equity_curve"] if e["ts"] <= cut]
    mut_curve = [e for e in mutated["equity_curve"] if e["ts"] <= cut]
    assert base_curve == mut_curve
    base_fills = [f for f in base["fills"] if f["ts"] <= cut]
    mut_fills = [f for f in mutated["fills"] if f["ts"] <= cut]
    assert base_fills == mut_fills


def test_strategy_comparison_identical_dataset():
    frames = {"005930": make_bars(rising()), "000660": make_bars([p * 2 for p in rising()])}
    out = ENGINE.compare(
        ["momentum", "mean_reversion"],
        frames,
        "ds-compare",
        config=PortfolioConfig(max_positions=2, max_position_pct=0.5),
    )
    assert out["dataset_id"] == "ds-compare"
    assert [c["strategy_id"] for c in out["comparison"]] == ["momentum", "mean_reversion"]
    assert all("metrics" in c and c["run_id"] for c in out["comparison"])
    assert out["data_kind"] == "mock"


def test_score_weighted_allocation_runs():
    frames = {"005930": make_bars(rising()), "000660": make_bars([p * 3 for p in rising()])}
    r = ENGINE.run(
        "momentum",
        frames,
        "ds-score",
        config=PortfolioConfig(allocation="score_weighted", max_positions=2, max_position_pct=0.6),
    )
    assert r["trade_count"] == 2
    assert r["final_equity"] == pytest.approx(
        r["initial_capital"] + sum(t["pnl"] for t in r["trades"]), abs=0.05
    )


def test_persistence_identity(tmp_services):
    frames = {"005930": make_bars(rising())}
    engine = PortfolioBacktestEngine(tmp_services.store)
    r = engine.run(
        "momentum",
        frames,
        "ds-persist",
        config=PortfolioConfig(max_positions=1, max_position_pct=1.0),
    )
    runs = tmp_services.list_backtest_runs()
    assert runs and runs[0]["run_id"] == r["run_id"]
    assert runs[0]["kind"] == "portfolio"
    assert runs[0]["data_kind"] == "mock"
    assert runs[0]["provider"] == "mock"
    assert runs[0]["experiment_id"] == r["experiment_id"]
    detail = tmp_services.get_backtest_run(r["run_id"])
    assert detail["trades"] and detail["equity_curve"]
    fills = tmp_services.store.query_bars(
        "SELECT dataset_id, provider, data_kind, strategy_version FROM backtest_fills "
        "WHERE run_id = ?",
        [r["run_id"]],
    )
    assert fills and all(f[0] == "ds-persist" and f[2] == "mock" for f in fills)


def test_intraday_force_exit_session_end():
    # Two sessions of 5m bars; intraday policy must not hold overnight.
    rows = []
    for day in range(3):
        base = datetime(2026, 9, 1 + day, 0, 0, tzinfo=UTC)  # 09:00 KST
        for i in range(78):
            p = 100 + day * 10 + i * 0.1
            rows.append(
                {
                    "bar_start": base + timedelta(minutes=5 * i),
                    "open": p,
                    "high": p * 1.005,
                    "low": p * 0.995,
                    "close": p,
                    "volume": 100_000 + i * 5_000,
                    "revision": 1,
                    "provider": "mock",
                }
            )
    bars = pd.DataFrame(rows)
    r = ENGINE.run(
        "momentum",
        {"005930": bars},
        "ds-intra",
        policy="intraday",
        config=PortfolioConfig(max_positions=1, max_position_pct=1.0),
    )
    for t in r["trades"]:
        assert t["entry_ts"][:10] == t["exit_ts"][:10]  # never overnight
