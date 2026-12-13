"""Independent reference tests for app.engines.indicators.

Expected values are hand-computed by explicit arithmetic in each test,
not derived by calling the implementation a second way.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from app.engines import indicators as ind

EXPECTED_KEYS = [
    "sma_5",
    "sma_20",
    "sma_60",
    "ema_12",
    "ema_26",
    "rsi_14",
    "macd",
    "macd_signal",
    "macd_hist",
    "bb_upper",
    "bb_mid",
    "bb_lower",
    "bb_width",
    "bb_percent_b",
    "atr_14",
    "adx_14",
    "plus_di",
    "minus_di",
    "vwap_session",
    "obv",
    "roc_10",
    "zscore_20",
    "relative_strength_20",
    "relative_volume_20",
    "volatility_20",
    "rolling_high_20",
    "rolling_low_20",
    "drawdown_current",
    "drawdown_max_60",
]


def make_bars(closes, highs=None, lows=None, volumes=None, starts=None):
    closes = [float(c) for c in closes]
    n = len(closes)
    if starts is None:
        starts = pd.date_range("2026-01-05 09:00", periods=n, freq="D", tz="Asia/Seoul")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [float(h) for h in highs] if highs is not None else closes,
            "low": [float(low) for low in lows] if lows is not None else closes,
            "close": closes,
            "volume": [float(v) for v in volumes] if volumes is not None else [100.0] * n,
            "bar_start": starts,
        }
    )


# ---------------------------------------------------------------- registry


def test_specs_registry_complete():
    expected = {
        "sma",
        "ema",
        "rsi",
        "macd",
        "bollinger",
        "atr",
        "adx",
        "vwap_session",
        "obv",
        "roc",
        "zscore",
        "relative_strength",
        "relative_volume",
        "volatility",
        "rolling_high",
        "rolling_low",
        "drawdown",
    }
    assert set(ind.INDICATOR_SPECS) == expected
    for spec in ind.INDICATOR_SPECS.values():
        assert isinstance(spec["definition"], str) and len(spec["definition"]) > 20
        assert isinstance(spec["warmup"], int) and spec["warmup"] >= 0
        assert isinstance(spec["inputs"], tuple) and spec["inputs"]


# ---------------------------------------------------------------- SMA / EMA


def test_sma_hand_computed():
    bars = make_bars([1, 2, 3, 4, 5])
    result = ind.sma(bars, 3)
    assert math.isnan(result.iloc[0]) and math.isnan(result.iloc[1])
    assert result.iloc[2] == pytest.approx((1 + 2 + 3) / 3)
    assert result.iloc[3] == pytest.approx((2 + 3 + 4) / 3)
    assert result.iloc[4] == pytest.approx((3 + 4 + 5) / 3)


def test_ema_seed_and_recursion():
    # period=3, k=2/(3+1)=0.5; seed = SMA(1,2,3)=2 at index 2.
    bars = make_bars([1, 2, 3, 5, 9])
    result = ind.ema(bars, 3)
    assert math.isnan(result.iloc[0]) and math.isnan(result.iloc[1])
    assert result.iloc[2] == pytest.approx(2.0)
    assert result.iloc[3] == pytest.approx(0.5 * 5 + 0.5 * 2.0)  # 3.5
    assert result.iloc[4] == pytest.approx(0.5 * 9 + 0.5 * 3.5)  # 6.25


# ---------------------------------------------------------------- RSI


def test_rsi_wilder_hand_computed():
    # changes: +2, -1, +2, -1, +2 ; period=3
    bars = make_bars([100, 102, 101, 103, 102, 104])
    result = ind.rsi(bars, period=3)
    assert result.iloc[:3].isna().all()
    # seed: avg_gain=(2+0+2)/3=4/3, avg_loss=(0+1+0)/3=1/3, RS=4
    assert result.iloc[3] == pytest.approx(100 - 100 / (1 + 4.0))  # 80
    # Wilder after -1: avg_gain=(4/3*2+0)/3=8/9, avg_loss=(1/3*2+1)/3=5/9
    rs = (8 / 9) / (5 / 9)
    assert result.iloc[4] == pytest.approx(100 - 100 / (1 + rs))
    # Wilder after +2: avg_gain=(8/9*2+2)/3=34/27, avg_loss=(5/9*2+0)/3=10/27
    rs = (34 / 27) / (10 / 27)
    assert result.iloc[5] == pytest.approx(100 - 100 / (1 + rs))


def test_rsi_flat_is_50_and_all_up_is_100_all_down_is_0():
    flat = ind.rsi(make_bars([50.0] * 20))
    assert flat.iloc[:14].isna().all()
    assert (flat.iloc[14:] == 50.0).all()

    up = ind.rsi(make_bars([100.0 + i for i in range(20)]))
    assert (up.iloc[14:] == 100.0).all()

    down = ind.rsi(make_bars([100.0 - i for i in range(20)]))
    assert (down.iloc[14:] == 0.0).all()


# ---------------------------------------------------------------- MACD


def test_macd_linear_series():
    # closes rise by exactly 1/bar. EMA(p) of a linear series lags close by
    # (p-1)/2 exactly (SMA seed already has that lag and recursion keeps it),
    # so macd = (close-5.5) - (close-12.5) = 7.0, signal = 7.0, hist = 0.
    bars = make_bars([100.0 + i for i in range(40)])
    frame = ind.macd(bars)
    assert frame["macd"].iloc[:25].isna().all()
    assert frame["macd"].iloc[25] == pytest.approx(7.0)
    assert frame["macd"].iloc[-1] == pytest.approx(7.0)
    # signal seeded from 9 macd values: first valid at 25+8=33
    assert frame["signal"].iloc[:33].isna().all()
    assert frame["signal"].iloc[33] == pytest.approx(7.0)
    assert frame["hist"].iloc[-1] == pytest.approx(0.0)


# ---------------------------------------------------------------- Bollinger


def test_bollinger_known_window_sample_stdev():
    # window [10,12,14,16,18]: mid=14, sample var=(16+4+0+4+16)/4=10
    bars = make_bars([10, 12, 14, 16, 18])
    frame = ind.bollinger(bars, period=5, k=2.0)
    sd = math.sqrt(10.0)
    row = frame.iloc[4]
    assert row["mid"] == pytest.approx(14.0)
    assert row["upper"] == pytest.approx(14.0 + 2 * sd)
    assert row["lower"] == pytest.approx(14.0 - 2 * sd)
    assert row["width"] == pytest.approx(4 * sd / 14.0)
    assert row["percent_b"] == pytest.approx((18.0 - (14.0 - 2 * sd)) / (4 * sd))
    assert frame.iloc[:4].isna().all().all()


# ---------------------------------------------------------------- ATR / ADX


def test_atr_known_true_ranges_with_gap():
    # TRs: t1 max(1, |11-9.5|, |10-9.5|)=1.5
    #      t2 (gap up) max(1, |14-10.5|, |13-10.5|)=3.5
    #      t3 max(1.5, |14-13.5|, |12.5-13.5|)=1.5
    #      t4 max(1, |13.5-13|, |12.5-13|)=1.0
    bars = make_bars(
        closes=[9.5, 10.5, 13.5, 13.0, 13.0],
        highs=[10, 11, 14, 14, 13.5],
        lows=[9, 10, 13, 12.5, 12.5],
    )
    result = ind.atr(bars, period=3)
    assert result.iloc[:3].isna().all()
    seed = (1.5 + 3.5 + 1.5) / 3
    assert result.iloc[3] == pytest.approx(seed)
    # Wilder: (seed*2 + 1.0)/3 = 14/9
    assert result.iloc[4] == pytest.approx((seed * 2 + 1.0) / 3)


def test_adx_strong_uptrend_and_flat():
    # close rises 1/bar, high=close+0.5, low=close-0.5:
    # +DM=1, -DM=0, TR=max(1, 1.5, 0.5)=1.5 every bar.
    # Smoothed sums are stationary: +DI=100*14/21, -DI=0, DX=100, ADX=100.
    closes = [100.0 + i for i in range(60)]
    bars = make_bars(closes, highs=[c + 0.5 for c in closes], lows=[c - 0.5 for c in closes])
    frame = ind.adx(bars)
    assert frame["plus_di"].iloc[:14].isna().all()
    assert frame["plus_di"].iloc[14] == pytest.approx(100 * 14 / 21)
    assert frame["minus_di"].iloc[14] == pytest.approx(0.0)
    assert frame["adx"].iloc[:27].isna().all()  # 2*14-1
    assert frame["adx"].iloc[27] == pytest.approx(100.0)
    assert frame["adx"].iloc[-1] == pytest.approx(100.0)

    # Flat with zero range: TR=0 -> DI and ADX undefined (NaN), documented.
    flat = ind.adx(make_bars([50.0] * 60))
    assert flat.isna().all().all()

    # Flat close with a constant range: DI both 0, DX/ADX NaN (no direction).
    closes = [50.0] * 60
    ranged = ind.adx(make_bars(closes, highs=[51.0] * 60, lows=[49.0] * 60))
    assert ranged["plus_di"].iloc[-1] == pytest.approx(0.0)
    assert ranged["minus_di"].iloc[-1] == pytest.approx(0.0)
    assert math.isnan(ranged["adx"].iloc[-1])

    # Downtrend mirrors the uptrend into -DI.
    closes = [200.0 - i for i in range(60)]
    down = ind.adx(
        make_bars(closes, highs=[c + 0.5 for c in closes], lows=[c - 0.5 for c in closes])
    )
    assert down["minus_di"].iloc[-1] == pytest.approx(100 * 14 / 21)
    assert down["plus_di"].iloc[-1] == pytest.approx(0.0)
    assert down["adx"].iloc[-1] == pytest.approx(100.0)


# ---------------------------------------------------------------- VWAP / OBV


def test_vwap_two_sessions_reset_and_kst_boundary():
    # UTC times: 2026-01-05 00:00Z/01:00Z are Jan 5 in KST;
    # 2026-01-05 15:30Z is Jan 6 00:30 KST (new session despite same UTC date).
    starts = pd.to_datetime(
        [
            "2026-01-05T00:00:00Z",
            "2026-01-05T01:00:00Z",
            "2026-01-05T15:30:00Z",
            "2026-01-06T01:00:00Z",
        ]
    )
    # typical prices: (12+9+12)/3=11, (15+12+15)/3=14, (12+9+9)/3=10, (24+18+18)/3=20
    bars = make_bars(
        closes=[12, 15, 9, 18],
        highs=[12, 15, 12, 24],
        lows=[9, 12, 9, 18],
        volumes=[100, 300, 50, 50],
        starts=starts,
    )
    result = ind.vwap_session(bars)
    assert result.iloc[0] == pytest.approx(11.0)
    assert result.iloc[1] == pytest.approx((11 * 100 + 14 * 300) / 400)  # 13.25
    assert result.iloc[2] == pytest.approx(10.0)  # reset on new KST session
    assert result.iloc[3] == pytest.approx((10 * 50 + 20 * 50) / 100)  # 15.0


def test_vwap_zero_volume_is_nan():
    bars = make_bars([10, 11], volumes=[0, 0])
    assert ind.vwap_session(bars).isna().all()


def test_obv_sign_accumulation():
    bars = make_bars([10, 11, 11, 9, 12], volumes=[100, 200, 300, 400, 500])
    result = ind.obv(bars)
    # start 0, +200 (up), +0 (flat), -400 (down), +500 (up)
    assert list(result) == [0.0, 200.0, 200.0, -200.0, 300.0]


# ---------------------------------------------------------------- ROC / Z / RS / RV


def test_roc_percent():
    bars = make_bars([100, 110, 121])
    result = ind.roc(bars, period=2)
    assert result.iloc[:2].isna().all()
    assert result.iloc[2] == pytest.approx(21.0)  # 121/100 - 1, in percent


def test_zscore_known_window():
    # window [10,12,14,16,18]: mean 14, sample sd sqrt(10)
    bars = make_bars([10, 12, 14, 16, 18])
    result = ind.zscore(bars, period=5)
    assert result.iloc[4] == pytest.approx((18 - 14) / math.sqrt(10.0))
    # flat window: sd=0 -> NaN, not fabricated
    flat = ind.zscore(make_bars([7.0] * 25))
    assert flat.isna().all()


def test_relative_strength_with_benchmark_and_missing():
    bars = make_bars([100, 100, 110])
    bench = make_bars([200, 200, 200])
    result = ind.relative_strength(bars, bench, period=2)
    # (110/100) / (200/200) - 1 = 0.10
    assert result.iloc[2] == pytest.approx(0.10)
    assert result.iloc[:2].isna().all()

    # No benchmark -> all NaN.
    assert ind.relative_strength(bars, None, period=2).isna().all()

    # Benchmark missing the endpoint timestamps -> NaN (alignment on bar_start).
    shifted = make_bars(
        [200, 200, 200],
        starts=pd.date_range("2026-02-01 09:00", periods=3, freq="D", tz="Asia/Seoul"),
    )
    assert ind.relative_strength(bars, shifted, period=2).isna().all()

    # Benchmark underperforming: instrument flat, benchmark -10% over period.
    bars2 = make_bars([100, 100, 100])
    bench2 = make_bars([200, 190, 180])
    result2 = ind.relative_strength(bars2, bench2, period=2)
    assert result2.iloc[2] == pytest.approx((100 / 100) / (180 / 200) - 1)


def test_relative_volume_excludes_current_bar():
    bars = make_bars([10] * 5, volumes=[100, 200, 300, 600, 300])
    result = ind.relative_volume(bars, period=3)
    assert result.iloc[:3].isna().all()
    assert result.iloc[3] == pytest.approx(600 / ((100 + 200 + 300) / 3))  # 3.0
    assert result.iloc[4] == pytest.approx(300 / ((200 + 300 + 600) / 3))


# ---------------------------------------------------------------- volatility etc.


def test_volatility_constant_return_is_zero_and_alternating_known():
    closes = [100.0 * (1.01**i) for i in range(30)]
    result = ind.volatility(make_bars(closes), period=20)
    assert result.iloc[:20].isna().all()
    assert result.iloc[-1] == pytest.approx(0.0, abs=1e-9)

    # log returns +0.02, -0.02, +0.02, -0.02 over period=4:
    # mean 0, sample var = 4*0.02^2/3, annualised by sqrt(252)
    rets = [0.02, -0.02, 0.02, -0.02]
    closes = [100.0]
    for r in rets:
        closes.append(closes[-1] * math.exp(r))
    result = ind.volatility(make_bars(closes), period=4, periods_per_year=252)
    expected = math.sqrt(4 * 0.02**2 / 3) * math.sqrt(252)
    assert result.iloc[4] == pytest.approx(expected)


def test_rolling_high_low():
    bars = make_bars(
        closes=[10, 12, 11, 13],
        highs=[11, 15, 12, 14],
        lows=[9, 10, 8, 12],
    )
    high = ind.rolling_high(bars, period=3)
    low = ind.rolling_low(bars, period=3)
    assert high.iloc[2] == 15.0 and high.iloc[3] == 15.0
    assert low.iloc[2] == 8.0 and low.iloc[3] == 8.0
    assert high.iloc[:2].isna().all() and low.iloc[:2].isna().all()


def test_drawdown_known_peak_to_trough():
    bars = make_bars([100, 120, 90, 110, 60, 130])
    frame = ind.drawdown(bars, period=3)
    # rolling peak(3): idx2=120 -> 90/120-1=-0.25; idx3=120 -> 110/120-1;
    # idx4=110 -> 60/110-1; idx5=130 -> 0
    assert frame["current"].iloc[:2].isna().all()
    assert frame["current"].iloc[2] == pytest.approx(-0.25)
    assert frame["current"].iloc[3] == pytest.approx(110 / 120 - 1)
    assert frame["current"].iloc[4] == pytest.approx(60 / 110 - 1)
    assert frame["current"].iloc[5] == pytest.approx(0.0)
    # max = min of current over trailing 3 current values
    assert frame["max"].iloc[:4].isna().all()
    assert frame["max"].iloc[4] == pytest.approx(60 / 110 - 1)
    assert frame["max"].iloc[5] == pytest.approx(60 / 110 - 1)


# ---------------------------------------------------------------- combined API


def test_compute_indicators_exact_keys_and_values_long_series():
    closes = [100.0 + i for i in range(130)]  # last close 229
    bars = make_bars(
        closes,
        highs=[c + 0.5 for c in closes],
        lows=[c - 0.5 for c in closes],
        volumes=[1000.0] * 130,
    )
    bench = make_bars([200.0] * 130)  # flat benchmark, same timestamps
    result = ind.compute_indicators(bars, bench)
    assert list(result.keys()) == EXPECTED_KEYS
    assert result["sma_5"] == pytest.approx(np.mean(closes[-5:]))
    assert result["sma_60"] == pytest.approx(np.mean(closes[-60:]))
    # EMA lag on a linear series is (p-1)/2
    assert result["ema_12"] == pytest.approx(229 - 5.5)
    assert result["ema_26"] == pytest.approx(229 - 12.5)
    assert result["rsi_14"] == pytest.approx(100.0)
    assert result["macd"] == pytest.approx(7.0)
    assert result["macd_hist"] == pytest.approx(0.0)
    assert result["adx_14"] == pytest.approx(100.0)
    assert result["roc_10"] == pytest.approx(100 * (229 / 219 - 1))
    # instrument +20/209 over 20 bars vs flat benchmark
    assert result["relative_strength_20"] == pytest.approx(229 / 209 - 1)
    assert result["relative_volume_20"] == pytest.approx(1.0)
    assert result["rolling_high_20"] == pytest.approx(229.5)
    assert result["rolling_low_20"] == pytest.approx(209.5)
    assert result["drawdown_current"] == pytest.approx(0.0)
    assert result["drawdown_max_60"] == pytest.approx(0.0)
    assert result["obv"] == pytest.approx(129 * 1000.0)
    assert all(v is None or isinstance(v, float) for v in result.values())

    # Without a benchmark, relative strength is None, the rest still computed.
    no_bench = ind.compute_indicators(bars)
    assert no_bench["relative_strength_20"] is None
    assert no_bench["sma_5"] == pytest.approx(np.mean(closes[-5:]))


def test_indicator_frame_columns_and_warmup():
    bars = make_bars([100.0 + i for i in range(130)])
    frame = ind.indicator_frame(bars)
    assert list(frame.columns) == EXPECTED_KEYS
    assert len(frame) == 130
    assert frame["sma_60"].iloc[:59].isna().all()
    assert not math.isnan(frame["sma_60"].iloc[59])
    assert frame["relative_strength_20"].isna().all()  # no benchmark
    assert frame["adx_14"].iloc[:27].isna().all()


# ---------------------------------------------------------------- edge cases


def test_empty_bars_all_none_no_exception():
    empty = make_bars([])
    result = ind.compute_indicators(empty)
    assert list(result.keys()) == EXPECTED_KEYS
    assert all(v is None for v in result.values())
    frame = ind.indicator_frame(empty)
    assert list(frame.columns) == EXPECTED_KEYS and len(frame) == 0


def test_short_bars_warmup_nones_no_exception():
    bars = make_bars([10, 11, 12], volumes=[100, 100, 100])
    result = ind.compute_indicators(bars)
    # Warm-up not met for windowed/recursive indicators.
    for key in (
        "sma_5",
        "sma_60",
        "ema_12",
        "rsi_14",
        "macd",
        "bb_mid",
        "atr_14",
        "adx_14",
        "roc_10",
        "zscore_20",
        "volatility_20",
        "drawdown_current",
        "relative_strength_20",
    ):
        assert result[key] is None, key
    # Warmup-0 indicators are defined even on short input.
    assert result["obv"] == pytest.approx(200.0)
    assert result["vwap_session"] == pytest.approx(12.0)  # last bar, own session


def test_flat_long_series_no_exception_documented_values():
    bars = make_bars([50.0] * 130, volumes=[100.0] * 130)
    result = ind.compute_indicators(bars, make_bars([50.0] * 130))
    assert result["rsi_14"] == pytest.approx(50.0)
    assert result["macd"] == pytest.approx(0.0)
    assert result["bb_width"] == pytest.approx(0.0)
    assert result["bb_percent_b"] is None  # 0/0 undefined
    assert result["atr_14"] == pytest.approx(0.0)
    assert result["adx_14"] is None  # no directional movement
    assert result["zscore_20"] is None  # zero stdev
    assert result["volatility_20"] == pytest.approx(0.0)
    assert result["relative_strength_20"] == pytest.approx(0.0)
    assert result["drawdown_current"] == pytest.approx(0.0)
    assert result["vwap_session"] == pytest.approx(50.0)


def test_nan_close_in_middle_documented_behavior():
    closes = [100.0 + i for i in range(30)]
    closes[10] = np.nan
    bars = make_bars(closes)
    # Rolling SMA: NaN while the window contains the NaN, recovers after.
    sma5 = ind.sma(bars, 5)
    assert math.isnan(sma5.iloc[10]) and math.isnan(sma5.iloc[14])
    assert sma5.iloc[15] == pytest.approx(np.mean([111, 112, 113, 114, 115]))
    # Recursive EMA: state contaminated by NaN, stays NaN (documented).
    ema5 = ind.ema(bars, 5)
    assert not math.isnan(ema5.iloc[9])
    assert ema5.iloc[10:].isna().all()
    # compute_indicators does not raise; contaminated values are None.
    result = ind.compute_indicators(bars)
    assert result["ema_12"] is None
    assert result["sma_5"] is not None


def test_zero_volume_everywhere():
    bars = make_bars([100.0 + i for i in range(40)], volumes=[0.0] * 40)
    result = ind.compute_indicators(bars)
    assert result["vwap_session"] is None
    assert result["relative_volume_20"] is None  # prior mean volume is 0
    assert result["obv"] == pytest.approx(0.0)


def test_gappy_and_missing_columns_do_not_raise():
    bars = make_bars([100.0, np.nan, 102.0, np.nan, 104.0])
    result = ind.compute_indicators(bars, make_bars([50.0]))
    assert list(result.keys()) == EXPECTED_KEYS

    bare = pd.DataFrame({"close": [1.0, 2.0, 3.0]})  # missing other columns
    result = ind.compute_indicators(bare)
    assert list(result.keys()) == EXPECTED_KEYS
    assert result["vwap_session"] is None
