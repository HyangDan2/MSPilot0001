"""Market Regime Engine tests (WO-MSP-0002 Stage 03).

Synthetic regimes are constructed so the expected label is known by
construction. For trend/sideways cases the noise amplitude is phased
(high -> low -> medium) so the final realized vol sits mid-distribution
(percentile strictly between the 20/80 cutoffs) and the volatility
rules — which take precedence — do not mask the trend label.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.engines.regime import (
    REGIMES,
    RegimeConfig,
    classify_regime,
    classify_regime_series,
)

N = 300


def make_bars(closes: np.ndarray, volume: float = 1_000.0) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "bar_start": pd.date_range("2026-01-01", periods=len(closes), freq="D"),
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "volume": np.full(len(closes), volume),
        }
    )


def phased_sigmas(n: int = N) -> np.ndarray:
    """Noise sigma per bar: high, then low, then medium (see docstring).

    Phase boundaries are aligned to the trailing 120 vol samples ending
    at bar 299 (bars 180-299): roughly 40 high-vol samples, 30 low-vol
    samples plus transitions, and a medium-vol final window, so the
    final percentile lands mid-distribution by construction.
    """
    sigma = np.full(n, 0.00675)
    sigma[:220] = 0.009
    sigma[220:270] = 0.0045
    return sigma


def trending_closes(drift: float, seed: int = 7, n: int = N) -> np.ndarray:
    rng = np.random.default_rng(seed)
    returns = drift + rng.normal(0.0, phased_sigmas(n))
    returns[0] = 0.0
    return 100.0 * np.exp(np.cumsum(returns))


def sideways_closes(seed: int = 11, n: int = N) -> np.ndarray:
    """Oscillation around a flat mean: sine plus AR(1) mean-reverting noise."""
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    eps = rng.normal(0.0, phased_sigmas(n) * 100.0)  # price units, same phasing
    ar = np.zeros(n)
    for i in range(1, n):
        ar[i] = 0.9 * ar[i - 1] + eps[i]
    return 100.0 + 1.5 * np.sin(2.0 * np.pi * t / 30.0) + ar


def high_vol_closes(seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    calm = 0.0005 + rng.normal(0.0, 0.005, 280)
    explosion = np.where(np.arange(20) % 2 == 0, 0.04, -0.04)
    returns = np.concatenate([calm, explosion])
    returns[0] = 0.0
    return 100.0 * np.exp(np.cumsum(returns))


def low_vol_closes(seed: int = 5) -> np.ndarray:
    rng = np.random.default_rng(seed)
    returns = np.concatenate(
        [0.001 + rng.normal(0.0, 0.01, 270), 0.001 + rng.normal(0.0, 0.001, 30)]
    )
    returns[0] = 0.0
    return 100.0 * np.exp(np.cumsum(returns))


# ---------------------------------------------------------------------------
# Synthetic regimes
# ---------------------------------------------------------------------------


def test_steady_uptrend_is_bull():
    result = classify_regime(make_bars(trending_closes(drift=0.003)))
    assert result.regime == "bull"
    assert result.inputs["sma_fast"] > result.inputs["sma_slow"]
    assert result.inputs["slope_pct_per_bar"] > RegimeConfig().sideways_slope_threshold
    # Vol percentile must be mid-distribution, else vol rules would win.
    assert 20.0 < result.inputs["vol_percentile"] < 80.0


def test_steady_downtrend_is_bear():
    result = classify_regime(make_bars(trending_closes(drift=-0.003)))
    assert result.regime == "bear"
    assert result.inputs["sma_fast"] < result.inputs["sma_slow"]
    assert result.inputs["slope_pct_per_bar"] < -RegimeConfig().sideways_slope_threshold
    assert 20.0 < result.inputs["vol_percentile"] < 80.0


def test_flat_oscillation_is_sideways():
    result = classify_regime(make_bars(sideways_closes()))
    assert result.regime == "sideways"
    assert abs(result.inputs["slope_pct_per_bar"]) <= RegimeConfig().sideways_slope_threshold
    assert 20.0 < result.inputs["vol_percentile"] < 80.0


def test_vol_explosion_is_high_volatility():
    result = classify_regime(make_bars(high_vol_closes()))
    assert result.regime == "high_volatility"
    assert result.inputs["vol_percentile"] >= RegimeConfig().high_vol_percentile


def test_quiet_period_after_normal_history_is_low_volatility():
    # Even though the drift is positive, volatility takes precedence.
    result = classify_regime(make_bars(low_vol_closes()))
    assert result.regime == "low_volatility"
    assert result.inputs["vol_percentile"] <= RegimeConfig().low_vol_percentile
    assert result.inputs["slope_pct_per_bar"] > 0.0  # trend still recorded


def test_too_few_bars_is_unknown():
    result = classify_regime(make_bars(trending_closes(drift=0.003, n=50)))
    assert result.regime == "unknown"
    assert result.inputs["bars_used"] == 50
    assert "insufficient history" in result.rationale
    assert str(RegimeConfig().min_bars) in result.rationale


def test_empty_and_all_invalid_are_unknown():
    empty = classify_regime(make_bars(np.array([])))
    assert empty.regime == "unknown"
    assert empty.as_of_index == -1
    assert empty.inputs["bars_used"] == 0

    invalid = classify_regime(make_bars(np.array([np.nan, -5.0, 0.0, np.inf])))
    assert invalid.regime == "unknown"
    assert invalid.as_of_index == -1
    assert invalid.inputs["bars_used"] == 0


def test_flat_constant_series_is_sideways_not_a_crash():
    result = classify_regime(make_bars(np.full(N, 100.0), volume=0.0))
    # All vols are 0 and tied, so the midrank percentile is exactly 50:
    # neither vol regime fires, slope is 0, SMAs are equal -> sideways.
    assert result.regime == "sideways"
    assert result.inputs["realized_vol"] == 0.0
    assert result.inputs["vol_percentile"] == 50.0
    assert result.inputs["slope_pct_per_bar"] == pytest.approx(0.0, abs=1e-12)
    assert result.rationale


# ---------------------------------------------------------------------------
# Point-in-time proof
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("t", [120, 200, 250, 299])
def test_truncation_matches_series_at_t(t):
    bars = make_bars(trending_closes(drift=0.003))
    series = classify_regime_series(bars)
    truncated = classify_regime(bars.iloc[: t + 1])
    assert truncated.regime == series["regime"].iloc[t]
    assert truncated.as_of_index == t
    assert truncated.inputs["bars_used"] == t + 1
    assert truncated.inputs["sma_fast"] == pytest.approx(series["sma_fast"].iloc[t])
    assert truncated.inputs["realized_vol"] == pytest.approx(series["realized_vol"].iloc[t])
    assert truncated.inputs["vol_percentile"] == pytest.approx(series["vol_percentile"].iloc[t])


def test_appending_extreme_future_bars_changes_nothing_earlier():
    bars = make_bars(trending_closes(drift=0.003))
    before = classify_regime_series(bars)

    crash = bars["close"].iloc[-1] * np.exp(np.cumsum(np.full(50, -0.10)))
    extended = pd.concat([bars, make_bars(crash)], ignore_index=True)
    after = classify_regime_series(extended)

    pd.testing.assert_frame_equal(before, after.iloc[: len(bars)].reset_index(drop=True))
    # Sanity: the appended crash really is extreme in its own right.
    assert classify_regime(extended).regime != "bull"


def test_series_warmup_is_unknown_then_classifies():
    bars = make_bars(trending_closes(drift=0.003))
    series = classify_regime_series(bars)
    required = RegimeConfig().required_bars
    assert list(series.columns) == [
        "regime",
        "sma_fast",
        "sma_slow",
        "realized_vol",
        "vol_percentile",
        "slope_pct_per_bar",
    ]
    assert (series["regime"].iloc[: required - 1] == "unknown").all()
    assert series["regime"].iloc[-1] == "bull"
    assert set(series["regime"]) <= set(REGIMES)


# ---------------------------------------------------------------------------
# Determinism, inputs, config effects, invalid data
# ---------------------------------------------------------------------------


def test_determinism():
    bars = make_bars(trending_closes(drift=-0.003))
    first = classify_regime(bars)
    second = classify_regime(bars.copy())
    assert first.to_dict() == second.to_dict()
    pd.testing.assert_frame_equal(classify_regime_series(bars), classify_regime_series(bars))


def test_result_shape_and_inputs():
    result = classify_regime(make_bars(trending_closes(drift=0.003)))
    assert result.regime in REGIMES
    assert result.as_of_index == N - 1
    assert result.config_version == "regime-1.0.0"
    assert result.rationale
    for key in (
        "sma_fast",
        "sma_slow",
        "slope_pct_per_bar",
        "realized_vol",
        "vol_percentile",
        "bars_used",
    ):
        assert key in result.inputs
        assert result.inputs[key] is not None
    assert result.inputs["bars_used"] == N
    as_dict = result.to_dict()
    assert as_dict["regime"] == result.regime
    assert as_dict["inputs"] == result.inputs


def test_raising_high_vol_percentile_removes_high_volatility_label():
    bars = make_bars(high_vol_closes())
    assert classify_regime(bars).regime == "high_volatility"
    strict = RegimeConfig(high_vol_percentile=99.9)
    assert classify_regime(bars, strict).regime != "high_volatility"


def test_widening_sideways_band_removes_bull_label():
    bars = make_bars(trending_closes(drift=0.003))
    assert classify_regime(bars).regime == "bull"
    wide = RegimeConfig(sideways_slope_threshold=10.0)  # %/bar, unreachable
    assert classify_regime(bars, wide).regime == "sideways"


def test_nan_and_nonpositive_closes_are_dropped_and_counted():
    closes = trending_closes(drift=0.003)
    closes[::37] = np.nan
    closes[100] = -1.0
    bars = make_bars(closes)
    result = classify_regime(bars)
    n_invalid = int(np.count_nonzero(~np.isfinite(closes) | (closes <= 0)))
    assert result.inputs["bars_used"] == N - n_invalid
    assert result.regime != "unknown"

    series = classify_regime_series(bars)
    invalid_rows = ~np.isfinite(closes) | (closes <= 0)
    assert (series.loc[invalid_rows, "regime"] == "unknown").all()
    assert series["regime"].iloc[-1] == result.regime


def test_missing_close_column_raises():
    with pytest.raises(ValueError, match="close"):
        classify_regime(pd.DataFrame({"open": [1.0, 2.0]}))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trend_fast": 60, "trend_slow": 60},
        {"vol_window": 1},
        {"low_vol_percentile": 80.0, "high_vol_percentile": 80.0},
        {"sideways_slope_threshold": -0.1},
        {"periods_per_year": 0},
    ],
)
def test_invalid_config_raises(kwargs):
    with pytest.raises(ValueError):
        RegimeConfig(**kwargs)
