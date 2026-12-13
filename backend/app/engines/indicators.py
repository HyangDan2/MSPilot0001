"""Feature Engine indicators (WO-MSP-0002 Stage 03, WO §6.1).

Standard technical indicators computed from a bars DataFrame with columns
``open/high/low/close/volume/bar_start``, oldest first. Every series
function returns values aligned to ``bars.index`` with NaN during warm-up
or wherever the value is undefined — values are never fabricated.

Conventions (also recorded per-indicator in ``INDICATOR_SPECS``):

- ``warmup`` in the registry is the number of leading NaN bars before the
  first potentially valid value, at the reference/default parameters named
  in the definition (for parameterised indicators the general formula is
  given in the definition text).
- EMA is seeded with the SMA of the first ``period`` closes,
  ``k = 2 / (period + 1)``.
- RSI, ATR and ADX use Wilder smoothing.
- Bollinger Bands and Z-Score use the *sample* standard deviation
  (``ddof=1``), matching ``stddev20`` in ``features.py``.
- Flat series: RSI = 50.0 (no gains and no losses), all-gains RSI = 100,
  all-losses RSI = 0. ADX is NaN when there is no directional movement
  (+DI + -DI == 0) or no true range.
- NaN handling: rolling-window indicators are NaN while the window
  contains a NaN and recover once it leaves the window. Recursive
  indicators (EMA, RSI, ATR, ADX, OBV, MACD signal) do not recover after
  a NaN input contaminates their state; they stay NaN. VWAP recovers at
  the next session. Nothing is forward-filled or interpolated.
- ``bar_start`` session for VWAP is the Asia/Seoul (KST) calendar date;
  timezone-aware timestamps are converted to KST, naive timestamps are
  assumed to already be KST wall time.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

__all__ = [
    "INDICATOR_SPECS",
    "adx",
    "atr",
    "bollinger",
    "compute_indicators",
    "drawdown",
    "ema",
    "indicator_frame",
    "macd",
    "obv",
    "relative_strength",
    "relative_volume",
    "roc",
    "rolling_high",
    "rolling_low",
    "rsi",
    "sma",
    "volatility",
    "vwap_session",
    "zscore",
]

INDICATOR_SPECS: dict[str, dict] = {
    "sma": {
        "definition": (
            "SMA(period)[t] = mean(close[t-period+1..t]). "
            "Warmup = period-1 (19 at reference period=20)."
        ),
        "warmup": 19,
        "inputs": ("close",),
    },
    "ema": {
        "definition": (
            "EMA(period): k=2/(period+1); seeded at t=period-1 with "
            "SMA of close[0..period-1]; then EMA[t]=k*close[t]+(1-k)*EMA[t-1]. "
            "Warmup = period-1 (11 at reference period=12)."
        ),
        "warmup": 11,
        "inputs": ("close",),
    },
    "rsi": {
        "definition": (
            "RSI(period=14), Wilder: avg_gain/avg_loss seeded at t=period as the mean "
            "gain/loss of the first `period` close changes, then "
            "avg=(avg*(period-1)+current)/period. RSI=100-100/(1+avg_gain/avg_loss); "
            "flat (both averages 0) -> 50.0, avg_loss=0<avg_gain -> 100, "
            "avg_gain=0<avg_loss -> 0. Warmup = period."
        ),
        "warmup": 14,
        "inputs": ("close",),
    },
    "macd": {
        "definition": (
            "MACD(fast=12, slow=26, signal=9): macd=EMA(fast)-EMA(slow) (EMA seeded "
            "as above), valid from t=slow-1; signal=EMA(signal) of the macd line "
            "seeded with the SMA of its first `signal` values, valid from "
            "t=slow+signal-2 (33 by default); hist=macd-signal. Warmup (macd line) "
            "= slow-1 = 25."
        ),
        "warmup": 25,
        "inputs": ("close",),
    },
    "bollinger": {
        "definition": (
            "Bollinger(period=20, k=2): mid=SMA(period); sd=sample stdev of close "
            "over period (ddof=1); upper=mid+k*sd; lower=mid-k*sd; "
            "width=(upper-lower)/mid (NaN if mid=0); "
            "percent_b=(close-lower)/(upper-lower) (NaN if upper=lower). "
            "Warmup = period-1."
        ),
        "warmup": 19,
        "inputs": ("close",),
    },
    "atr": {
        "definition": (
            "ATR(period=14), Wilder: TR[t]=max(high-low, |high-close[t-1]|, "
            "|low-close[t-1]|) for t>=1; seeded at t=period as mean(TR[1..period]); "
            "then ATR=(ATR*(period-1)+TR)/period. Warmup = period."
        ),
        "warmup": 14,
        "inputs": ("high", "low", "close"),
    },
    "adx": {
        "definition": (
            "ADX(period=14), Wilder: +DM/-DM from high/low moves, TR as in ATR; "
            "Wilder-smoothed sums seeded at t=period as sum over t=1..period, then "
            "S=S-S/period+current. plus_di=100*smoothed(+DM)/smoothed(TR), "
            "minus_di likewise (NaN if smoothed TR=0), valid from t=period. "
            "DX=100*|plus_di-minus_di|/(plus_di+minus_di) (NaN if denominator 0, "
            "e.g. flat series). ADX seeded at t=2*period-1 as mean of the first "
            "`period` DX values, then ADX=(ADX*(period-1)+DX)/period. "
            "Warmup (adx) = 2*period-1 = 27."
        ),
        "warmup": 27,
        "inputs": ("high", "low", "close"),
    },
    "vwap_session": {
        "definition": (
            "Session VWAP: typical price=(high+low+close)/3; within each KST "
            "calendar date of bar_start, VWAP=sum(typical*volume)/sum(volume) "
            "cumulatively from the session start; resets each session; NaN while "
            "cumulative session volume is 0. Warmup = 0."
        ),
        "warmup": 0,
        "inputs": ("high", "low", "close", "volume", "bar_start"),
    },
    "obv": {
        "definition": (
            "OBV: obv[0]=0; for t>=1 obv[t]=obv[t-1]+volume[t] if close rises, "
            "-volume[t] if close falls, unchanged if close is flat. Warmup = 0."
        ),
        "warmup": 0,
        "inputs": ("close", "volume"),
    },
    "roc": {
        "definition": (
            "ROC(period=10) in percent: 100*(close[t]/close[t-period]-1); "
            "NaN if close[t-period]=0. Warmup = period."
        ),
        "warmup": 10,
        "inputs": ("close",),
    },
    "zscore": {
        "definition": (
            "Z-Score(period=20): (close[t]-SMA(period)[t]) / sample stdev of close "
            "over period (ddof=1); NaN if stdev=0. Warmup = period-1."
        ),
        "warmup": 19,
        "inputs": ("close",),
    },
    "relative_strength": {
        "definition": (
            "Relative Strength(period=20): relative return vs benchmark, "
            "(close[t]/close[t-period]) / (bench[t]/bench[t-period]) - 1, where "
            "bench is the benchmark close aligned on bar_start; 0 means the "
            "instrument matched the benchmark over the period. NaN if the "
            "benchmark is missing at either endpoint. Warmup = period."
        ),
        "warmup": 20,
        "inputs": ("close", "benchmark_close", "bar_start"),
    },
    "relative_volume": {
        "definition": (
            "Relative Volume(period=20): volume[t] / mean(volume[t-period..t-1]) "
            "— trailing mean of the prior `period` bars, excluding the current "
            "bar; NaN if that mean is 0. Warmup = period."
        ),
        "warmup": 20,
        "inputs": ("volume",),
    },
    "volatility": {
        "definition": (
            "Volatility(period=20, periods_per_year=252): sample stdev (ddof=1) of "
            "the last `period` log returns ln(close[t]/close[t-1]), annualised by "
            "sqrt(periods_per_year). Warmup = period."
        ),
        "warmup": 20,
        "inputs": ("close",),
    },
    "rolling_high": {
        "definition": ("Rolling High(period=20): max(high[t-period+1..t]). Warmup = period-1."),
        "warmup": 19,
        "inputs": ("high",),
    },
    "rolling_low": {
        "definition": ("Rolling Low(period=20): min(low[t-period+1..t]). Warmup = period-1."),
        "warmup": 19,
        "inputs": ("low",),
    },
    "drawdown": {
        "definition": (
            "Drawdown(period=60): current=close[t]/max(close[t-period+1..t])-1 "
            "(<=0), valid from t=period-1; max=min of `current` over the trailing "
            "`period` values of current (most negative, i.e. deepest), valid from "
            "t=2*period-2. Warmup (current) = period-1 = 59."
        ),
        "warmup": 59,
        "inputs": ("close",),
    },
}

# Exact output keys of compute_indicators / indicator_frame, in order.
_OUTPUT_KEYS = (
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
)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _check_period(period: int) -> int:
    period = int(period)
    if period < 1:
        raise ValueError(f"period must be >= 1, got {period}")
    return period


def _index(bars: pd.DataFrame | None) -> pd.Index:
    if bars is None:
        return pd.RangeIndex(0)
    return bars.index


def _col(bars: pd.DataFrame | None, name: str) -> pd.Series:
    """Numeric column as float Series; all-NaN if the column is absent."""
    idx = _index(bars)
    if bars is None or name not in bars.columns:
        return pd.Series(np.nan, index=idx, dtype=float)
    return pd.to_numeric(bars[name], errors="coerce").astype(float)


def _clean(series: pd.Series, name: str) -> pd.Series:
    out = series.astype(float).replace([np.inf, -np.inf], np.nan)
    out.name = name
    return out


def _ema_array(values: np.ndarray, period: int) -> np.ndarray:
    """EMA of a raw array, SMA-seeded at index period-1. NaN propagates."""
    n = len(values)
    out = np.full(n, np.nan)
    if n < period:
        return out
    k = 2.0 / (period + 1)
    out[period - 1] = np.mean(values[:period])
    for t in range(period, n):
        out[t] = k * values[t] + (1.0 - k) * out[t - 1]
    return out


def _timestamps(bars: pd.DataFrame | None) -> pd.Series:
    """bar_start as datetimes; NaT where missing/unparseable."""
    idx = _index(bars)
    if bars is None or "bar_start" not in bars.columns:
        return pd.Series(pd.NaT, index=idx, dtype="datetime64[ns]")
    raw = bars["bar_start"]
    ts = pd.to_datetime(raw, errors="coerce")
    if not isinstance(ts, pd.Series):  # DatetimeIndex
        ts = pd.Series(ts, index=idx)
    if ts.dtype == object:  # mixed tz offsets etc.
        ts = pd.to_datetime(raw, errors="coerce", utc=True)
        if not isinstance(ts, pd.Series):
            ts = pd.Series(ts, index=idx)
    return ts


def _session_keys(bars: pd.DataFrame | None) -> pd.Series:
    """KST calendar date (as naive midnight Timestamp) per bar; NaT if unknown."""
    ts = _timestamps(bars)
    if isinstance(ts.dtype, pd.DatetimeTZDtype):
        ts = ts.dt.tz_convert("Asia/Seoul").dt.tz_localize(None)
    # Naive timestamps are assumed to already be KST wall time.
    return ts.dt.floor("D")


def _align_keys(bars: pd.DataFrame | None) -> pd.Series:
    """Timestamps normalised for cross-frame alignment (aware -> UTC naive)."""
    ts = _timestamps(bars)
    if isinstance(ts.dtype, pd.DatetimeTZDtype):
        ts = ts.dt.tz_convert("UTC").dt.tz_localize(None)
    return ts


# --------------------------------------------------------------------------
# Series indicators
# --------------------------------------------------------------------------


def sma(bars: pd.DataFrame, period: int) -> pd.Series:
    """Simple moving average of close; see INDICATOR_SPECS['sma']."""
    period = _check_period(period)
    return _clean(_col(bars, "close").rolling(period).mean(), f"sma_{period}")


def ema(bars: pd.DataFrame, period: int) -> pd.Series:
    """Exponential moving average of close, SMA-seeded; see registry."""
    period = _check_period(period)
    values = _ema_array(_col(bars, "close").to_numpy(), period)
    return _clean(pd.Series(values, index=_index(bars)), f"ema_{period}")


def rsi(bars: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder RSI; flat series -> 50.0, all gains -> 100. See registry."""
    period = _check_period(period)
    close = _col(bars, "close").to_numpy()
    n = len(close)
    out = np.full(n, np.nan)
    if n > period:
        changes = np.diff(close)  # changes[t-1] is the change into bar t
        gains = np.where(changes > 0, changes, 0.0)
        losses = np.where(changes < 0, -changes, 0.0)
        # NaN change -> NaN gain/loss so the state is contaminated, not hidden.
        nan_change = np.isnan(changes)
        gains = np.where(nan_change, np.nan, gains)
        losses = np.where(nan_change, np.nan, losses)
        avg_gain = np.mean(gains[:period])
        avg_loss = np.mean(losses[:period])
        for t in range(period, n):
            if t > period:
                avg_gain = (avg_gain * (period - 1) + gains[t - 1]) / period
                avg_loss = (avg_loss * (period - 1) + losses[t - 1]) / period
            if np.isnan(avg_gain) or np.isnan(avg_loss):
                out[t] = np.nan
            elif avg_loss == 0.0:
                out[t] = 50.0 if avg_gain == 0.0 else 100.0
            else:
                out[t] = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return _clean(pd.Series(out, index=_index(bars)), f"rsi_{period}")


def macd(bars: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    """MACD line, signal line and histogram; see registry."""
    fast, slow, signal = _check_period(fast), _check_period(slow), _check_period(signal)
    close = _col(bars, "close").to_numpy()
    macd_line = _ema_array(close, fast) - _ema_array(close, slow)
    signal_line = np.full(len(close), np.nan)
    start = max(fast, slow) - 1  # first index where macd_line can be valid
    if len(close) > start:
        signal_line[start:] = _ema_array(macd_line[start:], signal)
    frame = pd.DataFrame(
        {"macd": macd_line, "signal": signal_line, "hist": macd_line - signal_line},
        index=_index(bars),
    )
    return frame.replace([np.inf, -np.inf], np.nan)


def bollinger(bars: pd.DataFrame, period: int = 20, k: float = 2.0) -> pd.DataFrame:
    """Bollinger Bands, sample stdev (ddof=1); see registry."""
    period = _check_period(period)
    close = _col(bars, "close")
    mid = close.rolling(period).mean()
    sd = close.rolling(period).std(ddof=1)
    upper = mid + k * sd
    lower = mid - k * sd
    width = (upper - lower) / mid.where(mid != 0)
    band = upper - lower
    percent_b = (close - lower) / band.where(band != 0)
    frame = pd.DataFrame(
        {
            "upper": upper,
            "mid": mid,
            "lower": lower,
            "width": width,
            "percent_b": percent_b,
        },
        index=_index(bars),
    )
    return frame.replace([np.inf, -np.inf], np.nan)


def _true_range(bars: pd.DataFrame) -> np.ndarray:
    """True range per bar; index 0 is NaN (no previous close)."""
    high = _col(bars, "high").to_numpy()
    low = _col(bars, "low").to_numpy()
    close = _col(bars, "close").to_numpy()
    n = len(close)
    tr = np.full(n, np.nan)
    if n > 1:
        prev_close = close[:-1]
        tr[1:] = np.maximum(
            high[1:] - low[1:],
            np.maximum(np.abs(high[1:] - prev_close), np.abs(low[1:] - prev_close)),
        )
    return tr


def atr(bars: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ATR; see registry."""
    period = _check_period(period)
    tr = _true_range(bars)
    n = len(tr)
    out = np.full(n, np.nan)
    if n > period:
        value = np.mean(tr[1 : period + 1])
        out[period] = value
        for t in range(period + 1, n):
            value = (value * (period - 1) + tr[t]) / period
            out[t] = value
    return _clean(pd.Series(out, index=_index(bars)), f"atr_{period}")


def adx(bars: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Wilder ADX with +DI/-DI; flat series -> NaN. See registry."""
    period = _check_period(period)
    high = _col(bars, "high").to_numpy()
    low = _col(bars, "low").to_numpy()
    tr = _true_range(bars)
    n = len(tr)
    plus_dm = np.zeros(n)
    minus_dm = np.zeros(n)
    if n > 1:
        up = high[1:] - high[:-1]
        down = low[:-1] - low[1:]
        plus_dm[1:] = np.where((up > down) & (up > 0), up, 0.0)
        minus_dm[1:] = np.where((down > up) & (down > 0), down, 0.0)
        nan_move = np.isnan(up) | np.isnan(down)
        plus_dm[1:] = np.where(nan_move, np.nan, plus_dm[1:])
        minus_dm[1:] = np.where(nan_move, np.nan, minus_dm[1:])

    plus_di = np.full(n, np.nan)
    minus_di = np.full(n, np.nan)
    dx = np.full(n, np.nan)
    adx_values = np.full(n, np.nan)
    if n > period:
        s_tr = np.sum(tr[1 : period + 1])
        s_plus = np.sum(plus_dm[1 : period + 1])
        s_minus = np.sum(minus_dm[1 : period + 1])
        for t in range(period, n):
            if t > period:
                s_tr = s_tr - s_tr / period + tr[t]
                s_plus = s_plus - s_plus / period + plus_dm[t]
                s_minus = s_minus - s_minus / period + minus_dm[t]
            if s_tr == 0 or np.isnan(s_tr):
                continue  # DI/DX undefined; NaN state propagates via s_* sums
            plus_di[t] = 100.0 * s_plus / s_tr
            minus_di[t] = 100.0 * s_minus / s_tr
            denom = plus_di[t] + minus_di[t]
            if denom != 0 and not np.isnan(denom):
                dx[t] = 100.0 * abs(plus_di[t] - minus_di[t]) / denom
        if n >= 2 * period:
            value = np.mean(dx[period : 2 * period])
            adx_values[2 * period - 1] = value
            for t in range(2 * period, n):
                value = (value * (period - 1) + dx[t]) / period
                adx_values[t] = value
    frame = pd.DataFrame(
        {"adx": adx_values, "plus_di": plus_di, "minus_di": minus_di},
        index=_index(bars),
    )
    return frame.replace([np.inf, -np.inf], np.nan)


def vwap_session(bars: pd.DataFrame) -> pd.Series:
    """Session (KST calendar date) VWAP; resets each session. See registry."""
    typical = (_col(bars, "high") + _col(bars, "low") + _col(bars, "close")) / 3.0
    volume = _col(bars, "volume")
    sessions = _session_keys(bars)
    pv = typical * volume
    # skipna=False: a NaN bar makes the rest of its session NaN (not hidden).
    cum_pv = pv.groupby(sessions, sort=False).cumsum(skipna=False)
    cum_vol = volume.groupby(sessions, sort=False).cumsum(skipna=False)
    out = cum_pv / cum_vol.where(cum_vol != 0)
    out = out.reindex(_index(bars))
    return _clean(out, "vwap_session")


def obv(bars: pd.DataFrame) -> pd.Series:
    """On-balance volume, starting at 0; see registry."""
    close = _col(bars, "close")
    volume = _col(bars, "volume")
    change = close.diff()
    increment = pd.Series(np.nan, index=_index(bars), dtype=float)
    increment = increment.mask(change > 0, volume).mask(change < 0, -volume)
    increment = increment.mask(change == 0, 0.0)
    if len(increment):
        increment.iloc[0] = 0.0
    return _clean(increment.cumsum(skipna=False), "obv")


def roc(bars: pd.DataFrame, period: int = 10) -> pd.Series:
    """Rate of change in percent; see registry."""
    period = _check_period(period)
    close = _col(bars, "close")
    base = close.shift(period)
    return _clean(100.0 * (close / base.where(base != 0) - 1.0), f"roc_{period}")


def zscore(bars: pd.DataFrame, period: int = 20) -> pd.Series:
    """Z-score of close vs its SMA, sample stdev (ddof=1); see registry."""
    period = _check_period(period)
    close = _col(bars, "close")
    mean = close.rolling(period).mean()
    sd = close.rolling(period).std(ddof=1)
    return _clean((close - mean) / sd.where(sd != 0), f"zscore_{period}")


def relative_strength(
    bars: pd.DataFrame, benchmark_bars: pd.DataFrame | None, period: int = 20
) -> pd.Series:
    """Relative return vs benchmark aligned on bar_start; see registry."""
    period = _check_period(period)
    idx = _index(bars)
    close = _col(bars, "close")
    if benchmark_bars is None or len(benchmark_bars) == 0:
        return _clean(pd.Series(np.nan, index=idx, dtype=float), "relative_strength")
    bench_close = _col(benchmark_bars, "close")
    bench = pd.Series(bench_close.to_numpy(), index=_align_keys(benchmark_bars).to_numpy())
    bench = bench[~bench.index.isna()]
    bench = bench[~bench.index.duplicated(keep="last")]
    aligned = bench.reindex(_align_keys(bars).to_numpy())
    aligned.index = idx
    instrument_ratio = close / close.shift(period).where(close.shift(period) != 0)
    bench_base = aligned.shift(period)
    bench_ratio = aligned / bench_base.where(bench_base != 0)
    out = instrument_ratio / bench_ratio.where(bench_ratio != 0) - 1.0
    return _clean(out, f"relative_strength_{period}")


def relative_volume(bars: pd.DataFrame, period: int = 20) -> pd.Series:
    """Volume vs mean of prior `period` bars (excluding current); see registry."""
    period = _check_period(period)
    volume = _col(bars, "volume")
    prior_mean = volume.shift(1).rolling(period).mean()
    return _clean(volume / prior_mean.where(prior_mean != 0), f"relative_volume_{period}")


def volatility(bars: pd.DataFrame, period: int = 20, periods_per_year: float = 252) -> pd.Series:
    """Annualised stdev of log returns; see registry."""
    period = _check_period(period)
    close = _col(bars, "close")
    valid = close.where(close > 0)
    log_returns = np.log(valid / valid.shift(1))
    out = log_returns.rolling(period).std(ddof=1) * np.sqrt(periods_per_year)
    return _clean(out, f"volatility_{period}")


def rolling_high(bars: pd.DataFrame, period: int = 20) -> pd.Series:
    """Rolling maximum of high; see registry."""
    period = _check_period(period)
    return _clean(_col(bars, "high").rolling(period).max(), f"rolling_high_{period}")


def rolling_low(bars: pd.DataFrame, period: int = 20) -> pd.Series:
    """Rolling minimum of low; see registry."""
    period = _check_period(period)
    return _clean(_col(bars, "low").rolling(period).min(), f"rolling_low_{period}")


def drawdown(bars: pd.DataFrame, period: int = 60) -> pd.DataFrame:
    """Current drawdown vs rolling peak and deepest within window; see registry."""
    period = _check_period(period)
    close = _col(bars, "close")
    peak = close.rolling(period).max()
    current = close / peak.where(peak != 0) - 1.0
    deepest = current.rolling(period).min()
    frame = pd.DataFrame({"current": current, "max": deepest}, index=_index(bars))
    return frame.replace([np.inf, -np.inf], np.nan)


# --------------------------------------------------------------------------
# Combined outputs
# --------------------------------------------------------------------------


def indicator_frame(
    bars: pd.DataFrame,
    benchmark_bars: pd.DataFrame | None = None,
    periods_per_year: float = 252,
) -> pd.DataFrame:
    """All standard indicators per bar, columns = compute_indicators keys.

    NaN during warm-up / when undefined. Never raises on short, flat or
    gappy input: a column that cannot be computed is all-NaN.
    """
    idx = _index(bars)
    nan_series = pd.Series(np.nan, index=idx, dtype=float)

    def safe(fn) -> pd.Series:
        try:
            result = fn()
            return result.reindex(idx).astype(float)
        except Exception:  # noqa: BLE001 - contract: never raise, yield NaN/None
            return nan_series.copy()

    macd_frame = _safe_frame(lambda: macd(bars), ("macd", "signal", "hist"), idx)
    bb_frame = _safe_frame(
        lambda: bollinger(bars), ("upper", "mid", "lower", "width", "percent_b"), idx
    )
    adx_frame = _safe_frame(lambda: adx(bars), ("adx", "plus_di", "minus_di"), idx)
    dd_frame = _safe_frame(lambda: drawdown(bars), ("current", "max"), idx)

    columns = {
        "sma_5": safe(lambda: sma(bars, 5)),
        "sma_20": safe(lambda: sma(bars, 20)),
        "sma_60": safe(lambda: sma(bars, 60)),
        "ema_12": safe(lambda: ema(bars, 12)),
        "ema_26": safe(lambda: ema(bars, 26)),
        "rsi_14": safe(lambda: rsi(bars, 14)),
        "macd": macd_frame["macd"],
        "macd_signal": macd_frame["signal"],
        "macd_hist": macd_frame["hist"],
        "bb_upper": bb_frame["upper"],
        "bb_mid": bb_frame["mid"],
        "bb_lower": bb_frame["lower"],
        "bb_width": bb_frame["width"],
        "bb_percent_b": bb_frame["percent_b"],
        "atr_14": safe(lambda: atr(bars, 14)),
        "adx_14": adx_frame["adx"],
        "plus_di": adx_frame["plus_di"],
        "minus_di": adx_frame["minus_di"],
        "vwap_session": safe(lambda: vwap_session(bars)),
        "obv": safe(lambda: obv(bars)),
        "roc_10": safe(lambda: roc(bars, 10)),
        "zscore_20": safe(lambda: zscore(bars, 20)),
        "relative_strength_20": safe(lambda: relative_strength(bars, benchmark_bars, 20)),
        "relative_volume_20": safe(lambda: relative_volume(bars, 20)),
        "volatility_20": safe(lambda: volatility(bars, 20, periods_per_year)),
        "rolling_high_20": safe(lambda: rolling_high(bars, 20)),
        "rolling_low_20": safe(lambda: rolling_low(bars, 20)),
        "drawdown_current": dd_frame["current"],
        "drawdown_max_60": dd_frame["max"],
    }
    frame = pd.DataFrame(columns, index=idx)
    return frame[list(_OUTPUT_KEYS)].replace([np.inf, -np.inf], np.nan)


def _safe_frame(fn, columns: tuple[str, ...], idx: pd.Index) -> pd.DataFrame:
    try:
        result = fn().reindex(idx)
        return result[list(columns)].astype(float)
    except Exception:  # noqa: BLE001 - contract: never raise, yield NaN/None
        return pd.DataFrame(np.nan, index=idx, columns=list(columns), dtype=float)


def compute_indicators(
    bars: pd.DataFrame,
    benchmark_bars: pd.DataFrame | None = None,
    periods_per_year: float = 252,
) -> dict[str, float | None]:
    """Latest value of every standard indicator; None when undefined.

    Never raises on short, flat or gappy input — undefined values are None.
    """
    result: dict[str, float | None] = {key: None for key in _OUTPUT_KEYS}
    try:
        frame = indicator_frame(bars, benchmark_bars, periods_per_year)
    except Exception:  # noqa: BLE001 - contract: never raise, yield NaN/None
        return result
    if len(frame) == 0:
        return result
    last = frame.iloc[-1]
    for key in _OUTPUT_KEYS:
        value = last[key]
        if value is not None and np.isfinite(value):
            result[key] = float(value)
    return result
