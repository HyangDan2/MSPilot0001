"""Strategy Library tests (WO-MSP-0002 Stage 03): 24 deterministic strategies.

Synthetic bars and indicator dicts are constructed to agree with each
other; aux-data strategies are exercised both gated (WITHHELD) and fed.
"""

from __future__ import annotations

import itertools
import json
from datetime import date, timedelta

import pandas as pd
import pytest

from app.engines.strategy_library import (
    INTRADAY_IDS,
    LIBRARY,
    SWING_IDS,
    catalog,
    get_library_strategy,
)
from app.engines.strategy_library.base import SIGNALS, StrategyContext
from app.engines.strategy_library.intraday import order_flow_imbalance

INTRA_CAPS = frozenset({"intraday_bars"})
SWING_CAPS = frozenset({"historical_bars"})
ALL_CAPS = frozenset(
    {
        "intraday_bars",
        "historical_bars",
        "index_bars",
        "sector_bars",
        "investor_flow",
        "disclosures",
        "fundamentals",
        "order_book",
    }
)

EXPECTED_INTRADAY = [
    "intraday_opening_range_breakout",
    "intraday_relative_volume_surge",
    "intraday_vwap_pullback",
    "intraday_sector_leadership",
    "intraday_previous_high_breakout",
    "intraday_gap_up_continuation",
    "intraday_range_breakout",
    "intraday_flow_confirmed_breakout",
    "intraday_gap_down_reversal",
    "intraday_mean_reversion",
    "intraday_disclosure_momentum",
    "intraday_order_flow_imbalance",
]
EXPECTED_SWING = [
    "swing_relative_strength_momentum",
    "swing_trend_pullback",
    "swing_new_high_breakout",
    "swing_volatility_contraction",
    "swing_ma_breakout",
    "swing_institutional_accumulation",
    "swing_sector_rotation",
    "swing_range_breakout",
    "swing_oversold_reversal",
    "swing_earnings_momentum",
    "swing_post_earnings_drift",
    "swing_quantified_wave",
]


# -- synthetic data helpers -----------------------------------------------------


def _weekdays(start: date, count: int) -> list[date]:
    days, day = [], start
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def daily_bars(closes, volumes=None, opens=None, start=date(2026, 9, 1), spread=0.5):
    days = _weekdays(start, len(closes))
    rows = []
    for i, close in enumerate(closes):
        open_ = opens[i] if opens else (closes[i - 1] if i else close)
        rows.append(
            {
                "bar_start": f"{days[i].isoformat()}T09:00:00+09:00",
                "open": float(open_),
                "high": max(open_, close) + spread,
                "low": min(open_, close) - spread,
                "close": float(close),
                "volume": float(volumes[i]) if volumes else 1000.0,
            }
        )
    return pd.DataFrame(rows)


def intraday_bars(sessions, opens=None, start=date(2026, 12, 7), spread=0.5):
    """sessions: list of per-session close lists (5-minute bars from 09:00 KST)."""
    days = _weekdays(start, len(sessions))
    rows = []
    for s, closes in enumerate(sessions):
        for i, close in enumerate(closes):
            if opens:
                open_ = opens[s][i]
            elif i:
                open_ = closes[i - 1]
            elif s:
                open_ = sessions[s - 1][-1]
            else:
                open_ = close
            minutes = 9 * 60 + 5 * i
            rows.append(
                {
                    "bar_start": (
                        f"{days[s].isoformat()}T{minutes // 60:02d}:{minutes % 60:02d}:00+09:00"
                    ),
                    "open": float(open_),
                    "high": max(open_, close) + spread,
                    "low": min(open_, close) - spread,
                    "close": float(close),
                    "volume": 1000.0,
                }
            )
    return pd.DataFrame(rows)


def ctx(bars, indicators=None, capabilities=ALL_CAPS, policy="swing", **aux):
    return StrategyContext(
        bars=bars,
        indicators=indicators or {},
        capabilities=capabilities,
        policy=policy,
        **aux,
    )


def intra_ctx(bars, indicators=None, capabilities=INTRA_CAPS, **aux):
    return ctx(bars, indicators, capabilities, policy="intraday", **aux)


def swing_ctx(bars, indicators=None, capabilities=SWING_CAPS, **aux):
    return ctx(bars, indicators, capabilities, policy="swing", **aux)


def flow_records(daily_amount, days=10):
    """Foreign+institution net buying of daily_amount per day (individuals oppose)."""
    records = []
    for i in range(days):
        day = (date(2026, 11, 20) + timedelta(days=i)).isoformat()
        records.append(
            {"day": day, "investor_class": "foreign", "net_buy_amount": daily_amount * 0.6}
        )
        records.append(
            {"day": day, "investor_class": "institution", "net_buy_amount": daily_amount * 0.4}
        )
        records.append(
            {"day": day, "investor_class": "individual", "net_buy_amount": -daily_amount}
        )
    return records


def financials(latest_amount, prior_amount, available_ts="2026-11-15", name="Operating income"):
    return [
        {
            "account_name": name,
            "amount": prior_amount,
            "fiscal_year": 2024,
            "report_code": "11011",
            "available_ts": "2025-03-20",
        },
        {
            "account_name": name,
            "amount": latest_amount,
            "fiscal_year": 2025,
            "report_code": "11011",
            "available_ts": available_ts,
        },
    ]


def rising(count, start, end):
    return [start + (end - start) * i / (count - 1) for i in range(count)]


def evaluate(strategy_id, context):
    return get_library_strategy(strategy_id).evaluate(context)


# -- registry / catalog ---------------------------------------------------------


def test_registry_has_24_strategies_12_plus_12():
    assert list(INTRADAY_IDS) == EXPECTED_INTRADAY
    assert list(SWING_IDS) == EXPECTED_SWING
    assert len(LIBRARY) == 24
    assert len(set(LIBRARY)) == 24


def test_every_spec_is_complete():
    for strategy_id, strategy in LIBRARY.items():
        spec = strategy.spec
        assert spec.strategy_id == strategy_id
        assert spec.version == "1.0.0"
        assert spec.name
        assert spec.policy == ("intraday" if strategy_id in INTRADAY_IDS else "swing")
        assert spec.required_features
        assert spec.required_capabilities
        assert isinstance(spec.default_params, dict) and spec.default_params
        for text in (
            spec.signal_contract,
            spec.entry_rules,
            spec.exit_rules,
            spec.risk_conditions,
            spec.withheld_conditions,
        ):
            assert text and len(text) > 20
        for signal in SIGNALS:
            assert signal in spec.signal_contract
        assert "not a profit probability" in spec.signal_contract
        assert "UNVERIFIED" in spec.profitability_status


def test_catalog_is_serializable_and_complete():
    entries = catalog()
    assert len(entries) == 24
    assert [e["strategy_id"] for e in entries] == EXPECTED_INTRADAY + EXPECTED_SWING
    json.dumps(entries)
    for entry in entries:
        assert entry["params"]
        assert entry["required_features"]
        assert entry["required_capabilities"]


def test_unknown_strategy_raises_key_error():
    with pytest.raises(KeyError):
        get_library_strategy("swing_does_not_exist")


@pytest.mark.parametrize("strategy_id", EXPECTED_INTRADAY + EXPECTED_SWING)
def test_all_strategies_withheld_on_empty_data(strategy_id):
    empty = pd.DataFrame(columns=["bar_start", "open", "high", "low", "close", "volume"])
    outcome = evaluate(strategy_id, ctx(empty))
    assert outcome.signal == "WITHHELD"
    assert outcome.withheld_reason
    assert outcome.score == 0.0


# -- capability / aux-data gating ------------------------------------------------


@pytest.mark.parametrize(
    ("strategy_id", "base_caps", "missing"),
    [
        ("intraday_sector_leadership", INTRA_CAPS, "sector_bars"),
        ("intraday_flow_confirmed_breakout", INTRA_CAPS, "investor_flow"),
        ("intraday_disclosure_momentum", INTRA_CAPS, "disclosures"),
        ("intraday_order_flow_imbalance", INTRA_CAPS, "order_book"),
        ("swing_relative_strength_momentum", SWING_CAPS, "index_bars"),
        ("swing_institutional_accumulation", SWING_CAPS, "investor_flow"),
        ("swing_sector_rotation", SWING_CAPS, "sector_bars"),
        ("swing_earnings_momentum", SWING_CAPS, "fundamentals"),
        ("swing_post_earnings_drift", SWING_CAPS, "fundamentals"),
    ],
)
def test_capability_gating_withholds_and_names_missing(strategy_id, base_caps, missing):
    bars = intraday_bars([[100.0, 101.0, 102.0]])
    outcome = evaluate(strategy_id, ctx(bars, capabilities=base_caps))
    assert outcome.signal == "WITHHELD"
    assert missing in outcome.withheld_reason


@pytest.mark.parametrize(
    ("strategy_id", "missing_data"),
    [
        ("intraday_sector_leadership", "sector_bars"),
        ("intraday_flow_confirmed_breakout", "investor_flow"),
        ("intraday_disclosure_momentum", "disclosures"),
        ("swing_relative_strength_momentum", "benchmark_bars"),
        ("swing_institutional_accumulation", "investor_flow"),
        ("swing_sector_rotation", "sector_bars"),
        ("swing_earnings_momentum", "financials"),
        ("swing_post_earnings_drift", "financials"),
    ],
)
def test_aux_data_missing_withholds_even_with_capability(strategy_id, missing_data):
    # Bars long enough that the aux-data check is what withholds.
    bars = daily_bars([100.0] * 30)
    outcome = evaluate(strategy_id, ctx(bars, {"zscore_20": 0.0}))
    assert outcome.signal == "WITHHELD"
    assert missing_data in outcome.withheld_reason


# -- intraday strategies ----------------------------------------------------------


def test_opening_range_breakout():
    sid = "intraday_opening_range_breakout"
    base = [100, 100.5, 101, 100.8, 101.2, 101.5]
    buy = evaluate(sid, intra_ctx(intraday_bars([base + [103]]), {"relative_volume_20": 2.0}))
    assert buy.signal == "BUY" and buy.score > 0
    sell = evaluate(sid, intra_ctx(intraday_bars([base + [98]]), {"relative_volume_20": 2.0}))
    assert sell.signal == "SELL" and sell.score < 0
    hold = evaluate(sid, intra_ctx(intraday_bars([base + [101]]), {"relative_volume_20": 2.0}))
    assert hold.signal == "HOLD"
    unconfirmed = evaluate(
        sid, intra_ctx(intraday_bars([base + [103]]), {"relative_volume_20": 0.8})
    )
    assert unconfirmed.signal == "HOLD"
    short = evaluate(sid, intra_ctx(intraday_bars([base]), {"relative_volume_20": 2.0}))
    assert short.signal == "WITHHELD"


def test_relative_volume_surge():
    sid = "intraday_relative_volume_surge"
    buy = evaluate(sid, intra_ctx(intraday_bars([[100, 101, 102]]), {"relative_volume_20": 2.5}))
    assert buy.signal == "BUY"
    sell = evaluate(sid, intra_ctx(intraday_bars([[100, 99, 98]]), {"relative_volume_20": 2.5}))
    assert sell.signal == "SELL"
    hold = evaluate(sid, intra_ctx(intraday_bars([[100, 101, 102]]), {"relative_volume_20": 1.0}))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(intraday_bars([[100, 101, 102]]), {}))
    assert withheld_outcome.signal == "WITHHELD"
    assert "relative_volume_20" in withheld_outcome.withheld_reason


def test_vwap_pullback():
    sid = "intraday_vwap_pullback"
    buy = evaluate(
        sid, intra_ctx(intraday_bars([[102, 103, 102.5, 100.2, 101]]), {"vwap_session": 100.0})
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid, intra_ctx(intraday_bars([[98, 97, 97.5, 99.8, 99]]), {"vwap_session": 100.0})
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid, intra_ctx(intraday_bars([[100.5, 100.6, 100.4, 100.5]]), {"vwap_session": 100.0})
    )
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(intraday_bars([[102, 103, 102.5, 100.2, 101]]), {}))
    assert withheld_outcome.signal == "WITHHELD"
    assert "vwap_session" in withheld_outcome.withheld_reason


def test_sector_leadership():
    sid = "intraday_sector_leadership"
    caps = INTRA_CAPS | {"sector_bars"}
    buy = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 102]]), capabilities=caps, sector_bars=intraday_bars([[200, 202]])
        ),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 98]]),
            capabilities=caps,
            sector_bars=intraday_bars([[200, 198.5]]),
        ),
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 100.2]]),
            capabilities=caps,
            sector_bars=intraday_bars([[200, 201]]),
        ),
    )
    assert hold.signal == "HOLD"


def test_previous_high_breakout():
    sid = "intraday_previous_high_breakout"
    ind = {"relative_volume_20": 1.5}
    buy = evaluate(sid, intra_ctx(intraday_bars([[100, 101, 100.5], [102]]), ind))
    assert buy.signal == "BUY"
    sell = evaluate(sid, intra_ctx(intraday_bars([[100, 99, 99.5], [98]]), ind))
    assert sell.signal == "SELL"
    hold = evaluate(sid, intra_ctx(intraday_bars([[100, 101], [100.5]]), ind))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(intraday_bars([[100, 101]]), ind))
    assert withheld_outcome.signal == "WITHHELD"


def test_gap_up_continuation():
    sid = "intraday_gap_up_continuation"
    buy = evaluate(
        sid,
        intra_ctx(intraday_bars([[100, 100], [102.5, 103]], opens=[[100, 100], [102, 102.5]])),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        intra_ctx(intraday_bars([[100, 100], [97.5, 97]], opens=[[100, 100], [98, 97.5]])),
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid,
        intra_ctx(intraday_bars([[100, 100], [101]], opens=[[100, 100], [100.5]])),
    )
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(intraday_bars([[100, 101]])))
    assert withheld_outcome.signal == "WITHHELD"


def test_intraday_range_breakout():
    sid = "intraday_range_breakout"
    buy = evaluate(sid, intra_ctx(intraday_bars([[100.0] * 24 + [103]])))
    assert buy.signal == "BUY"
    sell = evaluate(sid, intra_ctx(intraday_bars([[100.0] * 24 + [97]])))
    assert sell.signal == "SELL"
    hold = evaluate(sid, intra_ctx(intraday_bars([[100.0] * 25])))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(intraday_bars([[100.0] * 10])))
    assert withheld_outcome.signal == "WITHHELD"


def test_flow_confirmed_breakout():
    sid = "intraday_flow_confirmed_breakout"
    caps = INTRA_CAPS | {"investor_flow"}
    breakout = intraday_bars([[100.0] * 24 + [103]])
    breakdown = intraday_bars([[100.0] * 24 + [97]])
    buy = evaluate(sid, intra_ctx(breakout, capabilities=caps, investor_flow=flow_records(1e8)))
    assert buy.signal == "BUY"
    sell = evaluate(sid, intra_ctx(breakdown, capabilities=caps, investor_flow=flow_records(-1e8)))
    assert sell.signal == "SELL"
    unconfirmed = evaluate(
        sid, intra_ctx(breakout, capabilities=caps, investor_flow=flow_records(-1e8))
    )
    assert unconfirmed.signal == "HOLD"
    hold = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100.0] * 25]), capabilities=caps, investor_flow=flow_records(1e8)
        ),
    )
    assert hold.signal == "HOLD"


def test_gap_down_reversal():
    sid = "intraday_gap_down_reversal"
    buy = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 100], [98.5, 99, 99.5]], opens=[[100, 100], [98, 98.5, 99]]),
            {"vwap_session": 99.0},
        ),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 100], [97.5, 97]], opens=[[100, 100], [98, 97.5]]),
            {"vwap_session": 98.0},
        ),
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid,
        intra_ctx(intraday_bars([[100, 100], [100.5]], opens=[[100, 100], [100.2]])),
    )
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(intraday_bars([[100, 99]])))
    assert withheld_outcome.signal == "WITHHELD"


def test_intraday_mean_reversion():
    sid = "intraday_mean_reversion"
    bars = intraday_bars([[100, 99, 98]])
    buy = evaluate(sid, intra_ctx(bars, {"zscore_20": -2.5, "vwap_session": 100.0}))
    assert buy.signal == "BUY" and buy.score > 0
    sell = evaluate(sid, intra_ctx(bars, {"zscore_20": 2.5, "vwap_session": 96.0}))
    assert sell.signal == "SELL" and sell.score < 0
    hold = evaluate(sid, intra_ctx(bars, {"zscore_20": 0.3}))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, intra_ctx(bars, {}))
    assert withheld_outcome.signal == "WITHHELD"
    assert "zscore_20" in withheld_outcome.withheld_reason


def test_disclosure_momentum():
    sid = "intraday_disclosure_momentum"
    caps = INTRA_CAPS | {"disclosures"}
    recent = [{"receipt_date": "2026-12-07", "report_name": "Single sales contract"}]
    buy = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 102]]),
            {"relative_volume_20": 2.0},
            capabilities=caps,
            disclosures=recent,
        ),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 98]]),
            {"relative_volume_20": 2.0},
            capabilities=caps,
            disclosures=recent,
        ),
    )
    assert sell.signal == "SELL"
    stale = [{"receipt_date": "2026-11-01", "report_name": "Old filing"}]
    hold = evaluate(
        sid,
        intra_ctx(
            intraday_bars([[100, 102]]),
            {"relative_volume_20": 2.0},
            capabilities=caps,
            disclosures=stale,
        ),
    )
    assert hold.signal == "HOLD"


def test_order_flow_imbalance_helper():
    assert order_flow_imbalance(300, 100) == pytest.approx(0.5)
    assert order_flow_imbalance(100, 300) == pytest.approx(-0.5)
    assert order_flow_imbalance(100, 100) == 0.0
    with pytest.raises(ValueError):
        order_flow_imbalance(0, 0)
    with pytest.raises(ValueError):
        order_flow_imbalance(-1, 100)


def test_order_flow_imbalance_strategy_gated_and_fed():
    sid = "intraday_order_flow_imbalance"
    bars = intraday_bars([[100, 101]])
    # Always withheld without the order_book capability.
    gated = evaluate(sid, intra_ctx(bars, capabilities=INTRA_CAPS))
    assert gated.signal == "WITHHELD" and "order_book" in gated.withheld_reason
    # Capability claimed but no book data supplied: still withheld.
    no_data = evaluate(sid, intra_ctx(bars, capabilities=INTRA_CAPS | {"order_book"}))
    assert no_data.signal == "WITHHELD" and "bid_volume" in no_data.withheld_reason
    caps = INTRA_CAPS | {"order_book"}
    buy = evaluate(
        sid, intra_ctx(bars, capabilities=caps, params={"bid_volume": 300, "ask_volume": 100})
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid, intra_ctx(bars, capabilities=caps, params={"bid_volume": 100, "ask_volume": 300})
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid, intra_ctx(bars, capabilities=caps, params={"bid_volume": 100, "ask_volume": 100})
    )
    assert hold.signal == "HOLD"


# -- swing strategies -------------------------------------------------------------


def test_relative_strength_momentum():
    sid = "swing_relative_strength_momentum"
    caps = SWING_CAPS | {"index_bars"}
    bars = daily_bars(rising(70, 90, 112))
    benchmark = daily_bars(rising(70, 100, 105))
    buy = evaluate(
        sid,
        swing_ctx(
            bars,
            {"relative_strength_20": 0.05, "sma_20": 110.0, "sma_60": 100.0},
            capabilities=caps,
            benchmark_bars=benchmark,
        ),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        swing_ctx(
            bars,
            {"relative_strength_20": -0.05, "sma_20": 90.0, "sma_60": 100.0},
            capabilities=caps,
            benchmark_bars=benchmark,
        ),
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid,
        swing_ctx(
            bars,
            {"relative_strength_20": 0.05, "sma_20": 90.0, "sma_60": 100.0},
            capabilities=caps,
            benchmark_bars=benchmark,
        ),
    )
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(
        sid,
        swing_ctx(
            bars, {"sma_20": 110.0, "sma_60": 100.0}, capabilities=caps, benchmark_bars=benchmark
        ),
    )
    assert withheld_outcome.signal == "WITHHELD"
    assert "relative_strength_20" in withheld_outcome.withheld_reason


def test_trend_pullback():
    sid = "swing_trend_pullback"
    buy_bars = daily_bars(rising(50, 85, 100.5)[:-1] + [100.5, 101.0])
    buy = evaluate(sid, swing_ctx(buy_bars, {"sma_20": 100.0, "sma_60": 90.0, "rsi_14": 50.0}))
    assert buy.signal == "BUY"
    sell_bars = daily_bars(rising(50, 115, 100.5)[:-1] + [100.5, 100.0])
    sell = evaluate(sid, swing_ctx(sell_bars, {"sma_20": 100.0, "sma_60": 110.0, "rsi_14": 50.0}))
    assert sell.signal == "SELL"
    hold = evaluate(
        sid,
        swing_ctx(
            daily_bars(rising(50, 85, 110)), {"sma_20": 100.0, "sma_60": 90.0, "rsi_14": 50.0}
        ),
    )
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, swing_ctx(buy_bars, {"sma_20": 100.0, "sma_60": 90.0}))
    assert withheld_outcome.signal == "WITHHELD"
    assert "rsi_14" in withheld_outcome.withheld_reason


def test_new_high_breakout():
    sid = "swing_new_high_breakout"
    ind = {"relative_volume_20": 2.0}
    buy = evaluate(sid, swing_ctx(daily_bars([100.0] * 65 + [102]), ind))
    assert buy.signal == "BUY"
    sell = evaluate(sid, swing_ctx(daily_bars([100.0] * 65 + [98]), ind))
    assert sell.signal == "SELL"
    hold = evaluate(sid, swing_ctx(daily_bars([100.0] * 66), ind))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, swing_ctx(daily_bars([100.0] * 30), ind))
    assert withheld_outcome.signal == "WITHHELD"


def test_volatility_contraction():
    sid = "swing_volatility_contraction"
    contracted = [95.0, 105.0] * 15 + [100.0] * 30
    ind = {"bb_upper": 101.0, "bb_lower": 99.0, "bb_width": 0.02}
    buy = evaluate(sid, swing_ctx(daily_bars(contracted + [105]), ind))
    assert buy.signal == "BUY"
    sell = evaluate(sid, swing_ctx(daily_bars(contracted + [95]), ind))
    assert sell.signal == "SELL"
    hold = evaluate(sid, swing_ctx(daily_bars(contracted + [100.5]), ind))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(sid, swing_ctx(daily_bars(contracted[:30]), ind))
    assert withheld_outcome.signal == "WITHHELD"
    no_bands = evaluate(sid, swing_ctx(daily_bars(contracted + [105]), {}))
    assert no_bands.signal == "WITHHELD" and "bb_upper" in no_bands.withheld_reason


def test_ma_breakout():
    sid = "swing_ma_breakout"
    buy = evaluate(
        sid,
        swing_ctx(daily_bars([100.0] * 60 + [100, 103]), {"sma_20": 100.15, "sma_60": 100.05}),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        swing_ctx(daily_bars([100.0] * 60 + [100, 97]), {"sma_20": 99.85, "sma_60": 99.95}),
    )
    assert sell.signal == "SELL"
    hold = evaluate(sid, swing_ctx(daily_bars([100.0] * 62), {"sma_20": 100.0, "sma_60": 100.0}))
    assert hold.signal == "HOLD"
    withheld_outcome = evaluate(
        sid, swing_ctx(daily_bars([100.0] * 10), {"sma_20": 100.0, "sma_60": 100.0})
    )
    assert withheld_outcome.signal == "WITHHELD"


def test_institutional_accumulation():
    sid = "swing_institutional_accumulation"
    caps = SWING_CAPS | {"investor_flow"}
    bars = daily_bars(rising(30, 95, 105))
    buy = evaluate(
        sid, swing_ctx(bars, {"zscore_20": 0.5}, capabilities=caps, investor_flow=flow_records(1e8))
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        swing_ctx(bars, {"zscore_20": -0.5}, capabilities=caps, investor_flow=flow_records(-1e8)),
    )
    assert sell.signal == "SELL"
    extended = evaluate(
        sid, swing_ctx(bars, {"zscore_20": 2.5}, capabilities=caps, investor_flow=flow_records(1e8))
    )
    assert extended.signal == "HOLD"
    withheld_outcome = evaluate(
        sid, swing_ctx(bars, {}, capabilities=caps, investor_flow=flow_records(1e8))
    )
    assert withheld_outcome.signal == "WITHHELD"
    assert "zscore_20" in withheld_outcome.withheld_reason


def test_sector_rotation():
    sid = "swing_sector_rotation"
    caps = SWING_CAPS | {"sector_bars"}
    buy = evaluate(
        sid,
        swing_ctx(
            daily_bars(rising(25, 100, 110)),
            capabilities=caps,
            sector_bars=daily_bars(rising(25, 100, 120)),
            benchmark_bars=daily_bars(rising(25, 100, 105)),
        ),
    )
    assert buy.signal == "BUY"
    sell = evaluate(
        sid,
        swing_ctx(
            daily_bars(rising(25, 110, 100)),
            capabilities=caps,
            sector_bars=daily_bars(rising(25, 120, 100)),
            benchmark_bars=daily_bars(rising(25, 105, 100)),
        ),
    )
    assert sell.signal == "SELL"
    hold = evaluate(
        sid,
        swing_ctx(
            daily_bars(rising(25, 100, 110)),
            capabilities=caps,
            sector_bars=daily_bars(rising(25, 100, 105)),
            benchmark_bars=daily_bars(rising(25, 100, 105)),
        ),
    )
    assert hold.signal == "HOLD"
    short_sector = evaluate(
        sid,
        swing_ctx(
            daily_bars(rising(25, 100, 110)),
            capabilities=caps,
            sector_bars=daily_bars(rising(10, 100, 105)),
        ),
    )
    assert short_sector.signal == "WITHHELD"


def test_swing_range_breakout():
    sid = "swing_range_breakout"
    ind = {"relative_volume_20": 2.0}
    buy = evaluate(sid, swing_ctx(daily_bars([100.0] * 24 + [103]), ind))
    assert buy.signal == "BUY"
    sell = evaluate(sid, swing_ctx(daily_bars([100.0] * 24 + [97]), ind))
    assert sell.signal == "SELL"
    hold = evaluate(sid, swing_ctx(daily_bars([100.0] * 25), ind))
    assert hold.signal == "HOLD"
    unconfirmed = evaluate(
        sid, swing_ctx(daily_bars([100.0] * 24 + [103]), {"relative_volume_20": 0.5})
    )
    assert unconfirmed.signal == "HOLD"
    withheld_outcome = evaluate(sid, swing_ctx(daily_bars([100.0] * 10), ind))
    assert withheld_outcome.signal == "WITHHELD"


def test_oversold_reversal():
    sid = "swing_oversold_reversal"
    buy_bars = daily_bars([102, 101, 100, 99, 100])
    buy = evaluate(sid, swing_ctx(buy_bars, {"rsi_14": 25.0}))
    assert buy.signal == "BUY"
    sell_bars = daily_bars([98, 99, 100, 101, 100])
    sell = evaluate(sid, swing_ctx(sell_bars, {"rsi_14": 75.0}))
    assert sell.signal == "SELL"
    hold = evaluate(sid, swing_ctx(buy_bars, {"rsi_14": 50.0}))
    assert hold.signal == "HOLD"
    no_reversal = evaluate(sid, swing_ctx(daily_bars([102, 101, 100, 99, 98]), {"rsi_14": 25.0}))
    assert no_reversal.signal == "HOLD"
    withheld_outcome = evaluate(sid, swing_ctx(buy_bars, {}))
    assert withheld_outcome.signal == "WITHHELD"
    assert "rsi_14" in withheld_outcome.withheld_reason


def test_earnings_momentum():
    sid = "swing_earnings_momentum"
    caps = SWING_CAPS | {"fundamentals"}
    bars = daily_bars(rising(30, 95, 105))
    buy = evaluate(sid, swing_ctx(bars, capabilities=caps, financials=financials(120, 100)))
    assert buy.signal == "BUY"
    korean = evaluate(
        sid, swing_ctx(bars, capabilities=caps, financials=financials(120, 100, name="영업이익"))
    )
    assert korean.signal == "BUY"
    sell = evaluate(sid, swing_ctx(bars, capabilities=caps, financials=financials(80, 100)))
    assert sell.signal == "SELL"
    hold = evaluate(sid, swing_ctx(bars, capabilities=caps, financials=financials(105, 100)))
    assert hold.signal == "HOLD"
    one_year = evaluate(
        sid, swing_ctx(bars, capabilities=caps, financials=financials(120, 100)[1:])
    )
    assert one_year.signal == "WITHHELD"
    assert "operating income" in one_year.withheld_reason


def test_post_earnings_drift():
    sid = "swing_post_earnings_drift"
    caps = SWING_CAPS | {"fundamentals"}
    bars = daily_bars(rising(30, 100, 115))
    last_day = pd.to_datetime(bars["bar_start"].iloc[-1]).date()
    filing = (last_day - timedelta(days=10)).isoformat()
    buy = evaluate(
        sid,
        swing_ctx(bars, capabilities=caps, financials=financials(120, 100, available_ts=filing)),
    )
    assert buy.signal == "BUY"
    falling = daily_bars(rising(30, 115, 100))
    sell = evaluate(
        sid,
        swing_ctx(falling, capabilities=caps, financials=financials(80, 100, available_ts=filing)),
    )
    assert sell.signal == "SELL"
    stale_filing = (last_day - timedelta(days=100)).isoformat()
    hold = evaluate(
        sid,
        swing_ctx(
            bars, capabilities=caps, financials=financials(120, 100, available_ts=stale_filing)
        ),
    )
    assert hold.signal == "HOLD"
    no_ts = financials(120, 100)
    no_ts[1]["available_ts"] = None
    withheld_outcome = evaluate(sid, swing_ctx(bars, capabilities=caps, financials=no_ts))
    assert withheld_outcome.signal == "WITHHELD"
    assert "available_ts" in withheld_outcome.withheld_reason


def _zigzag(waypoints, segment=8):
    closes = []
    for start, end in itertools.pairwise(waypoints):
        closes.extend(start + (end - start) * i / segment for i in range(segment))
    closes.append(float(waypoints[-1]))
    return closes


def test_quantified_wave():
    sid = "swing_quantified_wave"

    def wave_bars(waypoints):
        closes = _zigzag(waypoints)
        # open == close so highs/lows track closes without tie plateaus
        # at the pivots (strict fractal definition).
        return daily_bars(closes, opens=closes)

    buy = evaluate(sid, swing_ctx(wave_bars([100, 110, 105, 115, 108, 117])))
    assert buy.signal == "BUY"
    assert "HH" in buy.rationale and "HL" in buy.rationale
    sell = evaluate(sid, swing_ctx(wave_bars([120, 110, 115, 105, 112, 103])))
    assert sell.signal == "SELL"
    assert "LH" in sell.rationale and "LL" in sell.rationale
    # Uptrend structure but no breakout above the last pivot high yet.
    hold = evaluate(sid, swing_ctx(wave_bars([100, 110, 105, 115, 108, 112])))
    assert hold.signal == "HOLD"
    flat = evaluate(sid, swing_ctx(daily_bars([100.0] * 41)))
    assert flat.signal == "WITHHELD"
    assert "pivot" in flat.withheld_reason
    short = evaluate(sid, swing_ctx(daily_bars([100.0] * 10)))
    assert short.signal == "WITHHELD"


def test_quantified_wave_limitations_documented():
    spec = get_library_strategy("swing_quantified_wave").spec
    assert "Elliott" in spec.limitations
    assert "NOT implemented" in spec.limitations


# -- determinism / bounds ----------------------------------------------------------


def test_determinism_and_score_bounds_for_all_strategies():
    bars = daily_bars(rising(80, 90, 120))
    last_day = pd.to_datetime(bars["bar_start"].iloc[-1]).date()
    indicators = {
        "sma_5": 118.0,
        "sma_20": 115.0,
        "sma_60": 105.0,
        "ema_12": 117.0,
        "ema_26": 112.0,
        "rsi_14": 55.0,
        "macd": 1.0,
        "macd_signal": 0.8,
        "macd_hist": 0.2,
        "bb_upper": 122.0,
        "bb_mid": 115.0,
        "bb_lower": 108.0,
        "bb_width": 0.12,
        "bb_percent_b": 0.85,
        "atr_14": 1.5,
        "adx_14": 25.0,
        "plus_di": 28.0,
        "minus_di": 15.0,
        "vwap_session": 119.0,
        "obv": 1e6,
        "roc_10": 3.0,
        "zscore_20": 0.8,
        "relative_strength_20": 0.04,
        "relative_volume_20": 1.4,
        "volatility_20": 0.02,
        "rolling_high_20": 121.0,
        "rolling_low_20": 110.0,
        "drawdown_current": -0.01,
        "drawdown_max_60": -0.08,
    }
    context = ctx(
        bars,
        indicators,
        benchmark_bars=daily_bars(rising(80, 100, 110)),
        sector_bars=daily_bars(rising(80, 100, 115)),
        investor_flow=flow_records(1e8),
        disclosures=[{"receipt_date": last_day.isoformat(), "report_name": "Filing"}],
        financials=financials(120, 100, available_ts=(last_day - timedelta(days=5)).isoformat()),
    )
    for strategy_id, strategy in LIBRARY.items():
        first = strategy.evaluate(context)
        second = strategy.evaluate(context)
        assert first == second, strategy_id
        assert first.signal in SIGNALS, strategy_id
        assert -100.0 <= first.score <= 100.0, strategy_id
        assert first.rationale, strategy_id
        if first.signal == "WITHHELD":
            assert first.withheld_reason, strategy_id
