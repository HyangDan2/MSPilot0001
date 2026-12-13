"""Market Regime Engine (WO-MSP-0002 Stage 03, WO section 6.3).

Classifies the market state at a bar into exactly one of::

    bull / bear / sideways / high_volatility / low_volatility / unknown

Design principles
-----------------
* **Deterministic rules only.** No ML, no randomness, no hidden state:
  the same bars and config always produce the same result.
* **Point-in-time (PIT).** The classification at bar ``t`` uses only bars
  ``<= t``. Every measured input (SMAs, regression slope, realized
  volatility, and each historical volatility sample entering the
  percentile) is computed from closes at or before ``t``. Appending
  future bars therefore never changes an earlier classification; the
  test suite proves this by truncation and by appending extreme future
  bars.
* **Explicit warm-up.** Fewer than the required number of valid closes
  yields ``unknown`` with a rationale, never a guessed label.

Inputs
------
``bars`` is a DataFrame with at least a ``close`` column (the canonical
frame also carries ``open``/``high``/``low``/``volume``/``bar_start``),
oldest first. Only ``close`` is used; volume is irrelevant to the
regime. Closes that are NaN, infinite, or non-positive are invalid
(log returns are undefined for them): they are dropped explicitly,
counted out of ``bars_used``, and — in the series output — their rows
are labelled ``unknown``. Gaps in time are not interpolated; the
engine works on the sequence of valid closes.

Measured inputs (all PIT at the classified bar ``t``)
-----------------------------------------------------
``sma_fast`` / ``sma_slow``
    Simple moving averages of the last ``trend_fast`` / ``trend_slow``
    valid closes (price units).
``slope_pct_per_bar``
    Ordinary-least-squares slope of log close over the last
    ``trend_slow`` valid closes, expressed in **percent per bar**
    (log-slope x 100). E.g. ``0.20`` means the fitted log-price trend
    rises about 0.20% per bar.
``realized_vol``
    Sample standard deviation (ddof=1) of the last ``vol_window`` log
    returns, annualized by ``sqrt(periods_per_year)``. Units: fraction
    per year (``0.20`` = 20% annualized). For daily bars with the
    default ``periods_per_year=252`` this is the usual annualized vol.
``vol_percentile``
    Midrank percentile (0-100) of the current ``realized_vol`` within
    the trailing ``vol_lookback`` realized-vol samples ending at ``t``
    (each sample itself computed PIT at its own bar). Midrank means
    ties count half: ``100 * (count_below + 0.5 * count_equal) / N``.
    This matters for degenerate data: a perfectly flat series has all
    vols equal to 0, so its percentile is exactly 50 — neither high
    nor low volatility — instead of a spurious 100.
``bars_used``
    Number of valid closes at or before ``t``.

Rule precedence (first match wins)
----------------------------------
1. **unknown** — valid closes ``< max(min_bars, trend_slow,
   vol_window + 1)``. With defaults that is 80 bars: enough for the
   slow SMA, a full vol window, and 60 trailing vol samples for a
   meaningful percentile.
2. **high_volatility** — ``vol_percentile >= high_vol_percentile``
   (default 80th percentile of trailing realized vol).
3. **low_volatility** — ``vol_percentile <= low_vol_percentile``
   (default 20th percentile).
4. **bull** — ``sma_fast > sma_slow`` *and*
   ``slope_pct_per_bar > sideways_slope_threshold``.
5. **bear** — ``sma_fast < sma_slow`` *and*
   ``slope_pct_per_bar < -sideways_slope_threshold``.
6. **sideways** — everything else (SMAs crossed/flat, or trend slope
   inside the sideways band).

Volatility regimes take precedence over trend regimes because the
risk state dominates position sizing and strategy eligibility: a
quiet uptrend and a violent uptrend demand different handling, and
the label should say so. The trend inputs are still recorded in
``inputs`` so callers can see the underlying trend direction.

Threshold units
---------------
``sideways_slope_threshold`` (default ``0.05``) is in **percent per
bar**: a fitted trend weaker than +/-0.05%/bar (about +/-12.6%/year
at 252 bars/year, simple sum) is treated as sideways even if the SMAs
are ordered. ``high_vol_percentile`` / ``low_vol_percentile`` are
percentiles (0-100) of the trailing realized-vol distribution, not
absolute vol levels, so the engine adapts to each instrument's own
vol history. All thresholds live on :class:`RegimeConfig` and are
validated on construction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

REGIMES = ("bull", "bear", "sideways", "high_volatility", "low_volatility", "unknown")

CONFIG_VERSION = "regime-1.0.0"


@dataclass(frozen=True)
class RegimeConfig:
    """Thresholds and windows for regime classification.

    ``trend_fast`` / ``trend_slow``: SMA windows in bars.
    ``vol_window``: log returns per realized-vol sample, in bars.
    ``vol_lookback``: trailing realized-vol samples in the percentile.
    ``high_vol_percentile`` / ``low_vol_percentile``: percentile cutoffs
    (0-100) for the volatility regimes.
    ``min_bars``: minimum valid closes before any non-unknown label.
    ``sideways_slope_threshold``: trend-slope band half-width in
    percent per bar (see module docstring).
    ``periods_per_year``: annualization factor for realized vol
    (252 for daily bars).
    """

    trend_fast: int = 20
    trend_slow: int = 60
    vol_window: int = 20
    vol_lookback: int = 120
    high_vol_percentile: float = 80.0
    low_vol_percentile: float = 20.0
    min_bars: int = 80
    sideways_slope_threshold: float = 0.05
    periods_per_year: int = 252

    def __post_init__(self) -> None:
        if not 1 <= self.trend_fast < self.trend_slow:
            raise ValueError("need 1 <= trend_fast < trend_slow")
        if self.vol_window < 2:
            raise ValueError("vol_window must be >= 2 (sample stdev of log returns)")
        if self.vol_lookback < 1:
            raise ValueError("vol_lookback must be >= 1")
        if not 0.0 <= self.low_vol_percentile < self.high_vol_percentile <= 100.0:
            raise ValueError("need 0 <= low_vol_percentile < high_vol_percentile <= 100")
        if self.min_bars < 1:
            raise ValueError("min_bars must be >= 1")
        if self.sideways_slope_threshold < 0.0:
            raise ValueError("sideways_slope_threshold must be >= 0 (%/bar)")
        if self.periods_per_year < 1:
            raise ValueError("periods_per_year must be >= 1")

    @property
    def required_bars(self) -> int:
        """Valid closes needed before a non-unknown label is possible."""
        return max(self.min_bars, self.trend_slow, self.vol_window + 1)


@dataclass(frozen=True)
class RegimeResult:
    """Classification of one bar.

    ``as_of_index`` is the 0-based positional index into the input
    frame of the classified bar (the latest valid close), or ``-1``
    when the frame contains no valid close at all. ``inputs`` holds
    the measured values behind the label (``None`` where a value is
    not yet computable during warm-up).
    """

    regime: str
    as_of_index: int
    inputs: dict = field(default_factory=dict)
    rationale: str = ""
    config_version: str = CONFIG_VERSION

    def to_dict(self) -> dict:
        return {
            "regime": self.regime,
            "as_of_index": self.as_of_index,
            "inputs": dict(self.inputs),
            "rationale": self.rationale,
            "config_version": self.config_version,
        }


def _valid_closes(bars: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Return (positional indices, values) of finite, positive closes."""
    if not isinstance(bars, pd.DataFrame):
        raise TypeError("bars must be a pandas DataFrame")
    if "close" not in bars.columns:
        raise ValueError("bars must have a 'close' column")
    close = pd.to_numeric(bars["close"], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(close) & (close > 0.0)
    return np.flatnonzero(valid), close[valid]


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    """Trailing mean; NaN until ``window`` values are available."""
    out = np.full(len(values), np.nan)
    if len(values) >= window:
        csum = np.concatenate(([0.0], np.cumsum(values)))
        out[window - 1 :] = (csum[window:] - csum[:-window]) / window
    return out


def _metrics(closes: np.ndarray, config: RegimeConfig) -> dict[str, np.ndarray]:
    """PIT metric arrays aligned to the valid-close sequence.

    Entry ``i`` of every array depends only on ``closes[: i + 1]``.
    """
    n = len(closes)
    log_close = np.log(closes)

    sma_fast = _rolling_mean(closes, config.trend_fast)
    sma_slow = _rolling_mean(closes, config.trend_slow)

    # OLS slope of log close over the trailing trend_slow bars, %/bar.
    # Fixed regressor x = 0..trend_slow-1, so the slope is a fixed
    # weight vector convolved with log closes (trailing window only).
    slope = np.full(n, np.nan)
    w = config.trend_slow
    if n >= w:
        x = np.arange(w, dtype=float)
        weights = (x - x.mean()) / float(((x - x.mean()) ** 2).sum())
        slope[w - 1 :] = np.convolve(log_close, weights[::-1], mode="valid") * 100.0

    # Realized vol: stdev (ddof=1) of trailing vol_window log returns.
    realized_vol = np.full(n, np.nan)
    vw = config.vol_window
    if n > vw:
        log_ret = np.diff(log_close)  # log_ret[i-1] is the return into bar i
        csum = np.concatenate(([0.0], np.cumsum(log_ret)))
        csum2 = np.concatenate(([0.0], np.cumsum(log_ret**2)))
        sums = csum[vw:] - csum[:-vw]
        sums2 = csum2[vw:] - csum2[:-vw]
        var = (sums2 - sums**2 / vw) / (vw - 1)
        # Guard against tiny negative values from float cancellation
        # (e.g. a perfectly flat series): vol is then exactly 0.
        var = np.maximum(var, 0.0)
        realized_vol[vw:] = np.sqrt(var) * math.sqrt(config.periods_per_year)

    # Midrank percentile of each vol sample within the trailing
    # vol_lookback samples ending at (and including) that bar.
    vol_percentile = np.full(n, np.nan)
    vol_samples = np.zeros(n, dtype=int)
    for i in range(n):
        if np.isnan(realized_vol[i]):
            continue
        start = max(vw, i - config.vol_lookback + 1)
        window = realized_vol[start : i + 1]
        window = window[np.isfinite(window)]
        vol_samples[i] = len(window)
        below = int(np.count_nonzero(window < realized_vol[i]))
        equal = int(np.count_nonzero(window == realized_vol[i]))
        vol_percentile[i] = 100.0 * (below + 0.5 * equal) / len(window)

    return {
        "sma_fast": sma_fast,
        "sma_slow": sma_slow,
        "slope_pct_per_bar": slope,
        "realized_vol": realized_vol,
        "vol_percentile": vol_percentile,
        "vol_samples": vol_samples,
    }


def _classify_at(i: int, metrics: dict[str, np.ndarray], config: RegimeConfig) -> tuple[str, str]:
    """Regime + rationale for valid-close position ``i`` (PIT)."""
    bars_used = i + 1
    if bars_used < config.required_bars:
        return "unknown", (
            f"insufficient history: {bars_used} valid closes < "
            f"{config.required_bars} required (min_bars={config.min_bars}, "
            f"trend_slow={config.trend_slow}, vol_window+1={config.vol_window + 1})"
        )

    pct = float(metrics["vol_percentile"][i])
    vol = float(metrics["realized_vol"][i])
    sma_fast = float(metrics["sma_fast"][i])
    sma_slow = float(metrics["sma_slow"][i])
    slope = float(metrics["slope_pct_per_bar"][i])
    trend_note = (
        f"sma_fast={sma_fast:.4f}, sma_slow={sma_slow:.4f}, "
        f"slope={slope:+.4f}%/bar (sideways band "
        f"+/-{config.sideways_slope_threshold:.4f}%/bar)"
    )

    # Volatility precedence: risk state dominates trend (see docstring).
    if pct >= config.high_vol_percentile:
        return "high_volatility", (
            f"realized_vol={vol:.4f} at percentile {pct:.1f} >= "
            f"high_vol_percentile={config.high_vol_percentile:.1f} "
            f"(trailing {int(metrics['vol_samples'][i])} vol samples); {trend_note}"
        )
    if pct <= config.low_vol_percentile:
        return "low_volatility", (
            f"realized_vol={vol:.4f} at percentile {pct:.1f} <= "
            f"low_vol_percentile={config.low_vol_percentile:.1f} "
            f"(trailing {int(metrics['vol_samples'][i])} vol samples); {trend_note}"
        )
    if sma_fast > sma_slow and slope > config.sideways_slope_threshold:
        return "bull", (
            f"sma_fast > sma_slow and slope {slope:+.4f}%/bar > "
            f"+{config.sideways_slope_threshold:.4f}%/bar; "
            f"vol percentile {pct:.1f} inside "
            f"({config.low_vol_percentile:.1f}, {config.high_vol_percentile:.1f})"
        )
    if sma_fast < sma_slow and slope < -config.sideways_slope_threshold:
        return "bear", (
            f"sma_fast < sma_slow and slope {slope:+.4f}%/bar < "
            f"-{config.sideways_slope_threshold:.4f}%/bar; "
            f"vol percentile {pct:.1f} inside "
            f"({config.low_vol_percentile:.1f}, {config.high_vol_percentile:.1f})"
        )
    return "sideways", (
        f"no qualifying trend: {trend_note}; vol percentile {pct:.1f} inside "
        f"({config.low_vol_percentile:.1f}, {config.high_vol_percentile:.1f})"
    )


def _inputs_at(i: int, closes: np.ndarray, metrics: dict[str, np.ndarray]) -> dict:
    """Measured values at valid-close position ``i`` (None if warm-up)."""

    def value(name: str) -> float | None:
        v = float(metrics[name][i])
        return v if math.isfinite(v) else None

    return {
        "close": float(closes[i]),
        "sma_fast": value("sma_fast"),
        "sma_slow": value("sma_slow"),
        "slope_pct_per_bar": value("slope_pct_per_bar"),
        "realized_vol": value("realized_vol"),
        "vol_percentile": value("vol_percentile"),
        "vol_samples": int(metrics["vol_samples"][i]),
        "bars_used": i + 1,
    }


def classify_regime(bars: pd.DataFrame, config: RegimeConfig = RegimeConfig()) -> RegimeResult:
    """Classify the regime at the latest valid close in ``bars``.

    Uses only bars up to that close (point-in-time). Returns
    ``unknown`` — never raises — for empty frames, frames with no
    valid close, or insufficient history.
    """
    positions, closes = _valid_closes(bars)
    if len(closes) == 0:
        return RegimeResult(
            regime="unknown",
            as_of_index=-1,
            inputs={
                "close": None,
                "sma_fast": None,
                "sma_slow": None,
                "slope_pct_per_bar": None,
                "realized_vol": None,
                "vol_percentile": None,
                "vol_samples": 0,
                "bars_used": 0,
            },
            rationale="no valid closes (all NaN, infinite, or non-positive)",
        )
    metrics = _metrics(closes, config)
    i = len(closes) - 1
    regime, rationale = _classify_at(i, metrics, config)
    return RegimeResult(
        regime=regime,
        as_of_index=int(positions[i]),
        inputs=_inputs_at(i, closes, metrics),
        rationale=rationale,
    )


def classify_regime_series(
    bars: pd.DataFrame, config: RegimeConfig = RegimeConfig()
) -> pd.DataFrame:
    """Regime for every input bar, point-in-time.

    Returns a DataFrame with one row per input bar (same index as
    ``bars``) and columns ``regime``, ``sma_fast``, ``sma_slow``,
    ``realized_vol``, ``vol_percentile``, ``slope_pct_per_bar``.
    Warm-up rows and rows whose close is invalid are ``unknown`` with
    NaN metrics where not yet computable. Row ``t`` depends only on
    bars ``<= t``, so truncating or extending the frame never changes
    earlier rows.
    """
    positions, closes = _valid_closes(bars)
    out = pd.DataFrame(
        {
            "regime": pd.Series(["unknown"] * len(bars), index=bars.index, dtype=object),
            "sma_fast": np.nan,
            "sma_slow": np.nan,
            "realized_vol": np.nan,
            "vol_percentile": np.nan,
            "slope_pct_per_bar": np.nan,
        },
        index=bars.index,
    )
    if len(closes) == 0:
        return out
    metrics = _metrics(closes, config)
    regimes = [_classify_at(i, metrics, config)[0] for i in range(len(closes))]
    out.iloc[positions, out.columns.get_loc("regime")] = regimes
    for name in ("sma_fast", "sma_slow", "realized_vol", "vol_percentile", "slope_pct_per_bar"):
        out.iloc[positions, out.columns.get_loc(name)] = metrics[name]
    return out
