"""Strategies: signals, score bounds, WITHHELD on insufficient data."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from app.engines.features import InsufficientData, compute_features
from app.engines.strategies import evaluate_strategy


def _bars(close_series):
    return pd.DataFrame(
        {
            "close": close_series,
            "volume": [1000] * len(close_series),
            "bar_start": pd.date_range("2026-09-01", periods=len(close_series), freq="D", tz="UTC"),
            "available_ts": pd.date_range(
                "2026-09-01", periods=len(close_series), freq="D", tz="UTC"
            ),
        }
    )


DECISION = datetime(2026, 12, 1, tzinfo=UTC)


def test_momentum_buy_on_uptrend():
    # Steady climb: MA20 > MA60, positive 20-bar return, rising volume.
    closes = [100 + i * 0.5 for i in range(70)]
    bars = _bars(closes)
    bars["volume"] = [1000 + i * 20 for i in range(70)]
    result = evaluate_strategy("momentum", bars, DECISION, "ds", "005930")
    assert result.signal == "BUY"
    assert -100 <= result.score <= 100
    assert result.rationale


def test_momentum_sell_on_downtrend():
    closes = [200 - i * 0.5 for i in range(70)]
    bars = _bars(closes)
    bars["volume"] = [5000 - i * 20 for i in range(70)]  # volume contracting
    result = evaluate_strategy("momentum", bars, DECISION, "ds", "005930")
    assert result.signal == "SELL"


def test_mean_reversion_buy_oversold_and_sell_overbought():
    # Flat then a single sharp drop at the last bar: Z deeply negative.
    closes = [100.0] * 69 + [70.0]
    result = evaluate_strategy("mean_reversion", _bars(closes), DECISION, "ds", "005930")
    assert result.signal == "BUY"
    assert result.features["z_score"] <= -2.0
    # Flat then a single sharp rise at the last bar: Z deeply positive.
    closes = [100.0] * 69 + [130.0]
    result = evaluate_strategy("mean_reversion", _bars(closes), DECISION, "ds", "005930")
    assert result.signal == "SELL"
    assert result.features["z_score"] >= 2.0


def test_insufficient_data_withholds():
    bars = _bars([100.0] * 30)
    result = evaluate_strategy("momentum", bars, DECISION, "ds", "005930")
    assert result.signal == "WITHHELD"
    assert result.withheld_reason
    assert result.score == 0.0


def test_features_require_sixty_bars():
    with pytest.raises(InsufficientData):
        compute_features(_bars([100.0] * 30), DECISION)


def test_unknown_strategy_rejected():
    with pytest.raises(ValueError):
        evaluate_strategy("nope", _bars([100.0] * 70), DECISION, "ds", "005930")
