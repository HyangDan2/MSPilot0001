"""Swing strategy library (WO-MSP-0002 Stage 03, 12 strategies).

Deterministic rules over closed daily bars, latest indicator values, and
point-in-time auxiliary data (benchmark/sector bars, investor flow,
financials). A strategy whose required capability, auxiliary data,
indicator, or bar history is unavailable returns WITHHELD with an
explicit reason; nothing is force-activated on substitute data. Scores
in [-100, 100] rank signal strength from measured quantities and are
never profit probabilities. Profitability is UNVERIFIED (mock data only).
"""

from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd

from .base import (
    LibraryStrategy,
    StrategyContext,
    StrategyOutcome,
    StrategySpec,
    clamp_score,
    withheld,
)

SIGNAL_CONTRACT = (
    "BUY = long entry signal; SELL = exit / short-avoidance signal; "
    "HOLD = no action on current data; WITHHELD = required capability, "
    "auxiliary data, indicator, or bar history unavailable, so no signal "
    "is issued. Score in [-100, 100] ranks signal strength from measured "
    "quantities (positive leans long, negative leans short/exit); it is "
    "not a profit probability."
)


def _spec(
    strategy_id: str,
    name: str,
    required_features: tuple[str, ...],
    required_capabilities: tuple[str, ...],
    default_params: dict,
    entry_rules: str,
    exit_rules: str,
    risk_conditions: str,
    withheld_conditions: str,
    limitations: str = "",
) -> StrategySpec:
    return StrategySpec(
        strategy_id=strategy_id,
        version="1.0.0",
        name=name,
        policy="swing",
        required_features=required_features,
        required_capabilities=required_capabilities,
        default_params=default_params,
        signal_contract=SIGNAL_CONTRACT,
        entry_rules=entry_rules,
        exit_rules=exit_rules,
        risk_conditions=risk_conditions,
        withheld_conditions=withheld_conditions,
        limitations=limitations,
    )


# -- shared helpers -----------------------------------------------------------


def _ind(ctx: StrategyContext, key: str) -> float | None:
    value = (ctx.indicators or {}).get(key)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _require_indicators(ctx: StrategyContext, keys: tuple[str, ...]) -> dict | StrategyOutcome:
    values = {}
    for key in keys:
        value = _ind(ctx, key)
        if value is None:
            return withheld(f"required indicator unavailable: {key}")
        values[key] = value
    return values


def _outcome(signal: str, score: float, rationale: str) -> StrategyOutcome:
    return StrategyOutcome(signal, clamp_score(score), rationale)


def _bars_ready(ctx: StrategyContext, minimum: int) -> str | None:
    bars = ctx.bars
    if bars is None or len(bars) < minimum:
        have = 0 if bars is None else len(bars)
        return f"insufficient historical bars: need >= {minimum}, have {have}"
    for column in ("open", "high", "low", "close", "volume", "bar_start"):
        if column not in bars:
            return f"historical bars missing required column: {column}"
    return None


def _col(frame: pd.DataFrame, name: str) -> list[float]:
    return [float(v) for v in pd.to_numeric(frame[name], errors="coerce")]


def _last_close(ctx: StrategyContext) -> float:
    return float(ctx.bars["close"].iloc[-1])


def _relative_volume(ctx: StrategyContext, lookback: int = 20) -> float | None:
    """relative_volume_20 indicator, else last volume / mean prior volume."""
    value = _ind(ctx, "relative_volume_20")
    if value is not None:
        return value
    volumes = _col(ctx.bars, "volume")
    prior = [v for v in volumes[:-1] if not math.isnan(v)][-lookback:]
    if not prior or math.isnan(volumes[-1]):
        return None
    mean_prior = sum(prior) / len(prior)
    if mean_prior <= 0:
        return None
    return volumes[-1] / mean_prior


def _flow_net_buy(flow: list[dict], flow_days: int) -> float | None:
    """Foreign + institution net buying over the most recent flow_days days."""
    records = []
    for record in flow or []:
        investor_class = str(record.get("investor_class") or "").lower()
        if not any(
            token in investor_class for token in ("foreign", "institution", "외국인", "기관")
        ):
            continue
        amount = record.get("net_buy_amount")
        if amount is None:
            continue
        try:
            records.append((str(record.get("day") or ""), float(amount)))
        except (TypeError, ValueError):
            continue
    if not records:
        return None
    days = sorted({day for day, _ in records})[-flow_days:]
    return sum(amount for day, amount in records if day in days)


def _parse_day(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
        except ValueError:
            continue
    try:
        return pd.to_datetime(text).date()
    except (ValueError, TypeError):
        return None


def _bar_days(ctx: StrategyContext) -> list[date]:
    ts = pd.to_datetime(ctx.bars["bar_start"], utc=True).dt.tz_convert("Asia/Seoul")
    return [stamp.date() for stamp in ts]


def _is_operating_income(record: dict) -> bool:
    """Operating-income account matching.

    Matches account_name containing "operating income" / "operatingincome"
    (English DART/mock names) or "영업이익" (Korean DART names), or an
    account_id containing "OperatingIncomeLoss" when supplied.
    """
    name = str(record.get("account_name") or "").lower().replace(" ", "")
    if "operatingincome" in name or "영업이익" in name:
        return True
    account_id = str(record.get("account_id") or "").lower().replace("_", "")
    return "operatingincomeloss" in account_id


def _operating_income_pair(financials: list[dict]) -> tuple[dict, dict] | None:
    """(latest, prior-year same-report) operating income records, or None.

    The latest record is chosen by fiscal_year then available_ts; the
    prior record must share its report_code (when both carry one) and be
    exactly one fiscal year earlier, so growth is year-over-year for the
    same reporting period.
    """
    records = []
    for record in financials or []:
        if not _is_operating_income(record):
            continue
        try:
            amount = float(record.get("amount"))
            fiscal_year = int(record.get("fiscal_year"))
        except (TypeError, ValueError):
            continue
        if math.isnan(amount):
            continue
        records.append({**record, "_amount": amount, "_fiscal_year": fiscal_year})
    if not records:
        return None
    records.sort(key=lambda r: (r["_fiscal_year"], str(r.get("available_ts") or "")))
    latest = records[-1]
    priors = [
        r
        for r in records
        if r["_fiscal_year"] == latest["_fiscal_year"] - 1
        and (
            not latest.get("report_code")
            or not r.get("report_code")
            or str(r["report_code"]) == str(latest["report_code"])
        )
    ]
    if not priors:
        return None
    return latest, priors[-1]


def _earnings_growth(financials: list[dict]) -> tuple[float, dict, dict] | StrategyOutcome:
    pair = _operating_income_pair(financials)
    if pair is None:
        return withheld(
            "operating income history unavailable: need latest and prior-year "
            "(same report_code) operating income records in financials"
        )
    latest, prior = pair
    if prior["_amount"] == 0:
        return withheld("operating income growth undefined: prior-year amount is zero")
    growth = (latest["_amount"] - prior["_amount"]) / abs(prior["_amount"])
    return growth, latest, prior


# -- 01 relative strength momentum ----------------------------------------------


class RelativeStrengthMomentum(LibraryStrategy):
    spec = _spec(
        "swing_relative_strength_momentum",
        "Relative Strength Momentum",
        ("close", "relative_strength_20", "sma_20", "sma_60", "benchmark_bars"),
        ("historical_bars", "index_bars"),
        {"rs_threshold": 0.0},
        "BUY when relative_strength_20 versus the benchmark exceeds "
        "rs_threshold and the trend is up (sma_20 above sma_60).",
        "SELL on the mirror image (relative strength below -rs_threshold "
        "with sma_20 below sma_60); HOLD when strength and trend disagree.",
        "Relative strength is backward-looking; leadership rotates and a "
        "strong 20-day reading can precede mean reversion.",
        "WITHHELD without historical_bars/index_bars capability, without "
        "benchmark_bars data, or when relative_strength_20/sma_20/sma_60 "
        "is unavailable.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 1):
            return withheld(reason)
        if ctx.benchmark_bars is None or len(ctx.benchmark_bars) == 0:
            return withheld("required auxiliary data unavailable: benchmark_bars")
        indicators = _require_indicators(ctx, ("relative_strength_20", "sma_20", "sma_60"))
        if isinstance(indicators, StrategyOutcome):
            return indicators
        rs = indicators["relative_strength_20"]
        sma_20, sma_60 = indicators["sma_20"], indicators["sma_60"]
        threshold = float(params["rs_threshold"])
        benchmark_close = float(ctx.benchmark_bars["close"].iloc[-1])
        rationale = (
            f"relative_strength_20 {rs:+.4f} (threshold {threshold:+.4f}), "
            f"sma_20 {sma_20:.2f} vs sma_60 {sma_60:.2f}, benchmark close "
            f"{benchmark_close:.2f}, close {_last_close(ctx):.2f}"
        )
        if rs > threshold and sma_20 > sma_60:
            return _outcome("BUY", 40.0 + rs * 200.0 + (sma_20 / sma_60 - 1.0) * 500.0, rationale)
        if rs < -threshold and sma_20 < sma_60:
            return _outcome(
                "SELL", -(40.0 + abs(rs) * 200.0 + (1.0 - sma_20 / sma_60) * 500.0), rationale
            )
        return _outcome("HOLD", clamp_score(rs * 100.0), rationale)


# -- 02 trend pullback ----------------------------------------------------------


class TrendPullback(LibraryStrategy):
    spec = _spec(
        "swing_trend_pullback",
        "Trend Pullback",
        ("close", "sma_20", "sma_60", "rsi_14"),
        ("historical_bars",),
        {"pullback_band_pct": 2.0, "rsi_low": 40.0, "rsi_high": 60.0},
        "BUY in an uptrend (sma_20 above sma_60) when the close pulls back "
        "to within pullback_band_pct percent of sma_20, rsi_14 is in the "
        "[rsi_low, rsi_high] recovery zone, and the latest close bounces "
        "above the previous close.",
        "SELL on the mirror image in a downtrend (rally to sma_20, RSI in "
        "zone, close rolling over); HOLD outside the pullback zone.",
        "Pullbacks in a trend that is actually reversing keep falling; the "
        "bounce confirmation is a single bar.",
        "WITHHELD without historical_bars, with fewer than 2 bars, or when "
        "sma_20/sma_60/rsi_14 is unavailable.",
        "Only the latest RSI is available, so RSI recovery is proxied by "
        "RSI in the recovery zone plus a latest-close bounce, not by an "
        "RSI series turning up.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        indicators = _require_indicators(ctx, ("sma_20", "sma_60", "rsi_14"))
        if isinstance(indicators, StrategyOutcome):
            return indicators
        sma_20, sma_60, rsi = indicators["sma_20"], indicators["sma_60"], indicators["rsi_14"]
        closes = _col(ctx.bars, "close")
        close, prev_close = closes[-1], closes[-2]
        band = float(params["pullback_band_pct"]) / 100.0
        distance = close / sma_20 - 1.0 if sma_20 else math.inf
        in_zone = abs(distance) <= band
        rsi_in_zone = float(params["rsi_low"]) <= rsi <= float(params["rsi_high"])
        rationale = (
            f"close {close:.2f} is {distance * 100:+.2f}% vs sma_20 {sma_20:.2f} "
            f"(band {params['pullback_band_pct']}%), sma_60 {sma_60:.2f}, "
            f"rsi_14 {rsi:.1f}, previous close {prev_close:.2f}"
        )
        if sma_20 > sma_60 and in_zone and rsi_in_zone and close > prev_close:
            return _outcome("BUY", 45.0 + (sma_20 / sma_60 - 1.0) * 500.0, rationale)
        if sma_20 < sma_60 and in_zone and rsi_in_zone and close < prev_close:
            return _outcome("SELL", -(45.0 + (1.0 - sma_20 / sma_60) * 500.0), rationale)
        return _outcome("HOLD", 0.0, rationale)


# -- 03 new high breakout -------------------------------------------------------


class NewHighBreakout(LibraryStrategy):
    spec = _spec(
        "swing_new_high_breakout",
        "New High Breakout",
        ("high", "low", "close", "relative_volume_20"),
        ("historical_bars",),
        {"lookback_bars": 60, "volume_confirm_multiple": 1.2},
        "BUY when the close is at or above the highest high of the prior "
        "lookback_bars bars with relative volume at or above "
        "volume_confirm_multiple.",
        "SELL on the mirror breakdown at or below the prior lookback low "
        "with confirming volume; HOLD inside the range or unconfirmed.",
        "New highs after extended runs are prone to bull traps; volume "
        "confirmation reduces but does not remove that risk.",
        "WITHHELD without historical_bars, with fewer than lookback_bars + 1 "
        "bars, or when relative volume cannot be determined.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        lookback = int(params["lookback_bars"])
        if reason := _bars_ready(ctx, lookback + 1):
            return withheld(reason)
        relvol = _relative_volume(ctx)
        if relvol is None:
            return withheld("required indicator unavailable: relative_volume_20")
        prior = ctx.bars.iloc[-(lookback + 1) : -1]
        prior_high = max(_col(prior, "high"))
        prior_low = min(_col(prior, "low"))
        close = _last_close(ctx)
        confirm = float(params["volume_confirm_multiple"])
        rationale = (
            f"close {close:.2f} vs prior {lookback}-bar range "
            f"[{prior_low:.2f}, {prior_high:.2f}], relative volume {relvol:.2f} "
            f"(confirm >= {confirm:.2f})"
        )
        if close >= prior_high and relvol >= confirm:
            return _outcome(
                "BUY",
                45.0 + (close / prior_high - 1.0) * 1000.0 + (relvol - confirm) * 8.0,
                rationale,
            )
        if close <= prior_low and relvol >= confirm:
            return _outcome(
                "SELL",
                -(45.0 + (1.0 - close / prior_low) * 1000.0 + (relvol - confirm) * 8.0),
                rationale,
            )
        return _outcome("HOLD", 0.0, rationale)


# -- 04 volatility contraction --------------------------------------------------


class VolatilityContraction(LibraryStrategy):
    spec = _spec(
        "swing_volatility_contraction",
        "Volatility Contraction Breakout",
        ("close", "bb_upper", "bb_lower", "bb_width"),
        ("historical_bars",),
        {"bb_period": 20, "width_lookback": 60, "contraction_percentile": 20.0},
        "BUY when Bollinger width was contracted (pre-breakout width at or "
        "below the contraction_percentile of its trailing width_lookback "
        "distribution) and the close breaks above bb_upper.",
        "SELL on the mirror breakdown below bb_lower after contraction; "
        "HOLD when width was not contracted or price stays in the bands.",
        "Contraction predicts expansion, not direction; breakouts from "
        "tight bases still fail and can reverse through the base.",
        "WITHHELD without historical_bars, with too few bars to build the "
        "width distribution, or when bb_upper/bb_lower is unavailable.",
        "Width series is computed from bars as 4 * stdev(close, bb_period) "
        "/ sma(close, bb_period) (k=2 bands); the pre-breakout bar's width "
        "is ranked with a strict-less-than percentile so flat bases rank "
        "at the bottom instead of tying upward.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        period = int(params["bb_period"])
        minimum = period + 20
        if reason := _bars_ready(ctx, minimum):
            return withheld(reason)
        indicators = _require_indicators(ctx, ("bb_upper", "bb_lower"))
        if isinstance(indicators, StrategyOutcome):
            return indicators
        closes = pd.Series(_col(ctx.bars, "close"), dtype=float)
        rolling_mean = closes.rolling(period).mean()
        rolling_std = closes.rolling(period).std(ddof=1)
        widths = (4.0 * rolling_std / rolling_mean).dropna().tolist()
        if len(widths) < 21:
            return withheld(
                f"insufficient bars for Bollinger width distribution: "
                f"need >= 21 widths, have {len(widths)}"
            )
        trailing = widths[-(int(params["width_lookback"]) + 1) : -1]
        pre_breakout_width = widths[-2]
        percentile = 100.0 * sum(1 for w in trailing if w < pre_breakout_width) / len(trailing)
        contracted = percentile <= float(params["contraction_percentile"])
        close = _last_close(ctx)
        bb_upper, bb_lower = indicators["bb_upper"], indicators["bb_lower"]
        rationale = (
            f"pre-breakout bb_width {pre_breakout_width:.4f} at percentile "
            f"{percentile:.1f} of trailing {len(trailing)} widths "
            f"(contraction <= {params['contraction_percentile']}), close "
            f"{close:.2f} vs bands [{bb_lower:.2f}, {bb_upper:.2f}]"
        )
        if contracted and close > bb_upper:
            return _outcome(
                "BUY",
                45.0
                + (close / bb_upper - 1.0) * 1000.0
                + (float(params["contraction_percentile"]) - percentile) * 0.5,
                rationale,
            )
        if contracted and close < bb_lower:
            return _outcome(
                "SELL",
                -(
                    45.0
                    + (1.0 - close / bb_lower) * 1000.0
                    + (float(params["contraction_percentile"]) - percentile) * 0.5
                ),
                rationale,
            )
        return _outcome("HOLD", 0.0, rationale)


# -- 05 moving-average breakout -------------------------------------------------


class MaBreakout(LibraryStrategy):
    spec = _spec(
        "swing_ma_breakout",
        "Moving Average Breakout",
        ("close", "sma_20", "sma_60"),
        ("historical_bars",),
        {"slope_lookback_bars": 5},
        "BUY when the close crosses above sma_60 (previous close at or "
        "below the previous sma_60) while sma_20 is rising versus "
        "slope_lookback_bars ago.",
        "SELL on the mirror cross below sma_60 with sma_20 falling; HOLD "
        "when there is no fresh cross or the slope disagrees.",
        "Moving-average crosses whipsaw in sideways markets; the slope "
        "filter only partially mitigates that.",
        "WITHHELD without historical_bars, with too few bars for the "
        "sma_20 slope, or when sma_20/sma_60 is unavailable.",
        "Previous sma_60 is computed from bars when at least 61 bars are "
        "available; with fewer bars the latest sma_60 is used for both "
        "sides of the cross, which is an approximation.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        slope_lookback = int(params["slope_lookback_bars"])
        if reason := _bars_ready(ctx, 20 + slope_lookback):
            return withheld(reason)
        indicators = _require_indicators(ctx, ("sma_20", "sma_60"))
        if isinstance(indicators, StrategyOutcome):
            return indicators
        closes = _col(ctx.bars, "close")
        close, prev_close = closes[-1], closes[-2]
        sma_20_now = indicators["sma_20"]
        sma_60_now = indicators["sma_60"]
        sma_20_then = sum(closes[-(20 + slope_lookback) : -slope_lookback]) / 20.0
        if len(closes) >= 61:
            sma_60_prev = sum(closes[-61:-1]) / 60.0
        else:
            sma_60_prev = sma_60_now
        rising = sma_20_now > sma_20_then
        falling = sma_20_now < sma_20_then
        rationale = (
            f"close {close:.2f} (prev {prev_close:.2f}) vs sma_60 {sma_60_now:.2f} "
            f"(prev {sma_60_prev:.2f}), sma_20 {sma_20_now:.2f} vs "
            f"{sma_20_then:.2f} {slope_lookback} bars ago"
        )
        if prev_close <= sma_60_prev and close > sma_60_now and rising:
            return _outcome("BUY", 45.0 + (close / sma_60_now - 1.0) * 800.0, rationale)
        if prev_close >= sma_60_prev and close < sma_60_now and falling:
            return _outcome("SELL", -(45.0 + (1.0 - close / sma_60_now) * 800.0), rationale)
        return _outcome("HOLD", 0.0, rationale)


# -- 06 institutional accumulation ----------------------------------------------


class InstitutionalAccumulation(LibraryStrategy):
    spec = _spec(
        "swing_institutional_accumulation",
        "Institutional Accumulation",
        ("close", "zscore_20", "investor_flow"),
        ("historical_bars", "investor_flow"),
        {"flow_days": 10, "max_zscore": 2.0},
        "BUY when cumulative foreign + institution net buying over the "
        "most recent flow_days reported days is positive and price is not "
        "extended (zscore_20 below max_zscore).",
        "SELL on the mirror distribution pattern (negative cumulative net "
        "buying, zscore_20 above -max_zscore); HOLD when flow and extension "
        "disagree, including buying into an already extended price.",
        "Reported flow is daily and can reflect index/hedging trades, not "
        "only directional accumulation.",
        "WITHHELD without historical_bars/investor_flow capability, "
        "without foreign/institution investor_flow records, or when "
        "zscore_20 is unavailable.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 1):
            return withheld(reason)
        if not ctx.investor_flow:
            return withheld("required auxiliary data unavailable: investor_flow")
        net_buy = _flow_net_buy(ctx.investor_flow, int(params["flow_days"]))
        if net_buy is None:
            return withheld("investor_flow has no foreign/institution net_buy_amount records")
        zscore = _ind(ctx, "zscore_20")
        if zscore is None:
            return withheld("required indicator unavailable: zscore_20")
        max_z = float(params["max_zscore"])
        rationale = (
            f"foreign+institution net buying (last {params['flow_days']} "
            f"reported days) {net_buy:,.0f}, zscore_20 {zscore:+.2f} "
            f"(extension limit {max_z:.2f}), close {_last_close(ctx):.2f}"
        )
        magnitude = min(35.0, math.log10(abs(net_buy) + 1.0) * 4.0)
        if net_buy > 0 and zscore < max_z:
            return _outcome("BUY", 35.0 + magnitude - max(0.0, zscore) * 5.0, rationale)
        if net_buy < 0 and zscore > -max_z:
            return _outcome("SELL", -(35.0 + magnitude - max(0.0, -zscore) * 5.0), rationale)
        return _outcome("HOLD", 0.0, rationale)


# -- 07 sector rotation ---------------------------------------------------------


def _lookback_return(closes: list[float], lookback: int) -> float | None:
    if len(closes) < lookback + 1 or closes[-lookback - 1] == 0:
        return None
    return closes[-1] / closes[-lookback - 1] - 1.0


class SectorRotation(LibraryStrategy):
    spec = _spec(
        "swing_sector_rotation",
        "Sector Rotation",
        ("close", "sector_bars", "benchmark_bars"),
        ("historical_bars", "sector_bars"),
        {"lookback_bars": 20, "excess_threshold_pct": 1.0},
        "BUY when the sector's lookback_bars return beats the benchmark "
        "(or the instrument, when no benchmark bars are supplied) by at "
        "least excess_threshold_pct percentage points and the instrument's "
        "own lookback return is positive (trend alignment).",
        "SELL on the mirror image (sector lagging by the threshold with a "
        "negative instrument return); HOLD otherwise.",
        "Rotation signals lag turning points; sector composition supplied "
        "by the caller may not match the instrument's true peer group.",
        "WITHHELD without historical_bars/sector_bars capability/data, or "
        "with fewer than lookback_bars + 1 instrument or sector bars.",
        "sector_bars is a data need, not a provider capability: no provider "
        "in the current contract serves sector bars, so this strategy is "
        "WITHHELD until sector bars are supplied as auxiliary data. A "
        "benchmark series shorter than the lookback is ignored and the "
        "instrument is used as the comparison leg, as documented.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        lookback = int(params["lookback_bars"])
        if reason := _bars_ready(ctx, lookback + 1):
            return withheld(reason)
        if ctx.sector_bars is None or len(ctx.sector_bars) == 0:
            return withheld("required auxiliary data unavailable: sector_bars")
        instrument_return = _lookback_return(_col(ctx.bars, "close"), lookback)
        sector_return = _lookback_return(_col(ctx.sector_bars, "close"), lookback)
        if instrument_return is None or sector_return is None:
            return withheld(
                f"insufficient bars for {lookback}-bar sector rotation returns: "
                f"sector_bars have {len(ctx.sector_bars)}"
            )
        comparison_return = instrument_return
        comparison_name = "instrument"
        if ctx.benchmark_bars is not None and len(ctx.benchmark_bars) >= lookback + 1:
            benchmark_return = _lookback_return(_col(ctx.benchmark_bars, "close"), lookback)
            if benchmark_return is not None:
                comparison_return = benchmark_return
                comparison_name = "benchmark"
        excess_pct = (sector_return - comparison_return) * 100.0
        threshold = float(params["excess_threshold_pct"])
        rationale = (
            f"sector {lookback}-bar return {sector_return * 100:+.2f}%, "
            f"{comparison_name} {comparison_return * 100:+.2f}%, excess "
            f"{excess_pct:+.2f}pp (threshold {threshold:.2f}pp), instrument "
            f"return {instrument_return * 100:+.2f}%"
        )
        if excess_pct >= threshold and instrument_return > 0:
            return _outcome("BUY", 40.0 + excess_pct * 6.0, rationale)
        if excess_pct <= -threshold and instrument_return < 0:
            return _outcome("SELL", -(40.0 + abs(excess_pct) * 6.0), rationale)
        return _outcome("HOLD", clamp_score(excess_pct * 4.0), rationale)


# -- 08 swing range breakout ----------------------------------------------------


class SwingRangeBreakout(LibraryStrategy):
    spec = _spec(
        "swing_range_breakout",
        "Swing Range Breakout",
        ("high", "low", "close", "relative_volume_20"),
        ("historical_bars",),
        {"lookback_bars": 20, "volume_confirm_multiple": 1.2},
        "BUY when the close breaks the high of the prior lookback_bars bars "
        "(excluding the current bar) with relative volume at or above "
        "volume_confirm_multiple.",
        "SELL on the mirror breakdown below the prior lookback low with "
        "confirming volume; HOLD inside the range or unconfirmed.",
        "Twenty-bar ranges break falsely in choppy markets; volume "
        "confirmation is required but not sufficient.",
        "WITHHELD without historical_bars, with fewer than lookback_bars + 1 "
        "bars, or when relative volume cannot be determined.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        lookback = int(params["lookback_bars"])
        if reason := _bars_ready(ctx, lookback + 1):
            return withheld(reason)
        relvol = _relative_volume(ctx)
        if relvol is None:
            return withheld("required indicator unavailable: relative_volume_20")
        prior = ctx.bars.iloc[-(lookback + 1) : -1]
        prior_high = max(_col(prior, "high"))
        prior_low = min(_col(prior, "low"))
        close = _last_close(ctx)
        confirm = float(params["volume_confirm_multiple"])
        rationale = (
            f"close {close:.2f} vs prior {lookback}-bar range "
            f"[{prior_low:.2f}, {prior_high:.2f}], relative volume {relvol:.2f} "
            f"(confirm >= {confirm:.2f})"
        )
        if close > prior_high and relvol >= confirm:
            return _outcome(
                "BUY",
                45.0 + (close / prior_high - 1.0) * 1000.0 + (relvol - confirm) * 8.0,
                rationale,
            )
        if close < prior_low and relvol >= confirm:
            return _outcome(
                "SELL",
                -(45.0 + (1.0 - close / prior_low) * 1000.0 + (relvol - confirm) * 8.0),
                rationale,
            )
        return _outcome("HOLD", 0.0, rationale)


# -- 09 oversold reversal -------------------------------------------------------


class OversoldReversal(LibraryStrategy):
    spec = _spec(
        "swing_oversold_reversal",
        "Oversold Reversal",
        ("open", "close", "rsi_14"),
        ("historical_bars",),
        {"oversold_rsi": 30.0, "overbought_rsi": 70.0},
        "BUY when rsi_14 is at or below oversold_rsi and the latest bar is "
        "a bullish reversal bar (close above open and above the previous "
        "close).",
        "SELL when rsi_14 is at or above overbought_rsi with a bearish "
        "reversal bar (close below open and below the previous close); "
        "HOLD otherwise, including extremes without a reversal bar.",
        "RSI can stay oversold through a downtrend; one reversal bar is "
        "weak confirmation and entries can be early.",
        "WITHHELD without historical_bars, with fewer than 2 bars, or when rsi_14 is unavailable.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        rsi = _ind(ctx, "rsi_14")
        if rsi is None:
            return withheld("required indicator unavailable: rsi_14")
        opens, closes = _col(ctx.bars, "open"), _col(ctx.bars, "close")
        open_, close, prev_close = opens[-1], closes[-1], closes[-2]
        rationale = (
            f"rsi_14 {rsi:.1f} (oversold <= {params['oversold_rsi']}, overbought "
            f">= {params['overbought_rsi']}), open {open_:.2f}, close {close:.2f}, "
            f"previous close {prev_close:.2f}"
        )
        if rsi <= float(params["oversold_rsi"]) and close > open_ and close > prev_close:
            return _outcome("BUY", 40.0 + (float(params["oversold_rsi"]) - rsi) * 1.5, rationale)
        if rsi >= float(params["overbought_rsi"]) and close < open_ and close < prev_close:
            return _outcome(
                "SELL", -(40.0 + (rsi - float(params["overbought_rsi"])) * 1.5), rationale
            )
        return _outcome("HOLD", clamp_score((50.0 - rsi) * 0.5), rationale)


# -- 10 earnings momentum -------------------------------------------------------


class EarningsMomentum(LibraryStrategy):
    spec = _spec(
        "swing_earnings_momentum",
        "Earnings Momentum",
        ("close", "financials"),
        ("historical_bars", "fundamentals"),
        {"growth_threshold": 0.10},
        "BUY when latest operating income grows year-over-year (same "
        "report_code, prior fiscal year) by more than growth_threshold "
        "(fraction, default 10%).",
        "SELL when operating income shrinks year-over-year by more than "
        "growth_threshold; HOLD for growth inside the threshold band.",
        "Operating income can include one-off items and restatements; "
        "growth alone says nothing about valuation or guidance.",
        "WITHHELD without historical_bars/fundamentals capability, without "
        "financials, or without a latest + prior-year operating income "
        "pair (including a zero prior-year amount).",
        "Operating-income matching: account_name containing 'operating "
        "income'/'operatingincome' or '영업이익', or account_id containing "
        "'OperatingIncomeLoss'. Records are paired by fiscal_year and "
        "report_code so quarters compare with the same quarter a year ago.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 1):
            return withheld(reason)
        if not ctx.financials:
            return withheld("required auxiliary data unavailable: financials")
        result = _earnings_growth(ctx.financials)
        if isinstance(result, StrategyOutcome):
            return result
        growth, latest, prior = result
        threshold = float(params["growth_threshold"])
        rationale = (
            f"operating income FY{latest['_fiscal_year']} {latest['_amount']:,.0f} vs "
            f"FY{prior['_fiscal_year']} {prior['_amount']:,.0f} "
            f"(report_code {latest.get('report_code')}), YoY growth "
            f"{growth * 100:+.1f}% (threshold {threshold * 100:.1f}%)"
        )
        if growth > threshold:
            return _outcome("BUY", 40.0 + growth * 120.0, rationale)
        if growth < -threshold:
            return _outcome("SELL", -(40.0 + abs(growth) * 120.0), rationale)
        return _outcome("HOLD", clamp_score(growth * 100.0), rationale)


# -- 11 post-earnings drift -----------------------------------------------------


class PostEarningsDrift(LibraryStrategy):
    spec = _spec(
        "swing_post_earnings_drift",
        "Post-Earnings Drift",
        ("close", "financials"),
        ("historical_bars", "fundamentals"),
        {"min_days_since_filing": 1, "max_days_since_filing": 60, "growth_threshold": 0.0},
        "BUY when the latest operating-income filing became available "
        "between min_days_since_filing and max_days_since_filing calendar "
        "days before the last bar, operating income grew year-over-year by "
        "more than growth_threshold, and price has drifted up since the "
        "first bar on/after the filing date.",
        "SELL on the mirror image (negative growth, negative drift, inside "
        "the window); HOLD outside the window or when growth and drift "
        "disagree.",
        "Drift is measured from daily closes around the filing date, so "
        "the initial announcement jump is included in the drift leg.",
        "WITHHELD without historical_bars/fundamentals capability, without "
        "financials carrying available_ts, without an operating-income "
        "growth pair, or when the filing is after the last bar / no bar "
        "exists on or after the filing date.",
        "available_ts is the point-in-time filing availability timestamp; "
        "records without it cannot anchor a drift window and are not "
        "substituted with period-end dates.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        if not ctx.financials:
            return withheld("required auxiliary data unavailable: financials")
        result = _earnings_growth(ctx.financials)
        if isinstance(result, StrategyOutcome):
            return result
        growth, latest, _prior = result
        filing_day = _parse_day(latest.get("available_ts"))
        if filing_day is None:
            return withheld("latest operating income record has no available_ts for drift window")
        bar_days = _bar_days(ctx)
        last_day = bar_days[-1]
        if filing_day > last_day:
            return withheld(
                f"filing available_ts {filing_day.isoformat()} is after last bar "
                f"{last_day.isoformat()}"
            )
        days_since = (last_day - filing_day).days
        closes = _col(ctx.bars, "close")
        anchor_close = None
        for day, close in zip(bar_days, closes, strict=True):
            if day >= filing_day:
                anchor_close = close
                break
        if anchor_close is None or anchor_close == 0:
            return withheld("no bar on or after filing available_ts for drift measurement")
        drift = closes[-1] / anchor_close - 1.0
        threshold = float(params["growth_threshold"])
        rationale = (
            f"filing {filing_day.isoformat()} ({days_since} day(s) before last "
            f"bar, window {params['min_days_since_filing']}-"
            f"{params['max_days_since_filing']}), operating income YoY "
            f"{growth * 100:+.1f}%, price drift since filing {drift * 100:+.2f}% "
            f"({anchor_close:.2f} -> {closes[-1]:.2f})"
        )
        in_window = (
            int(params["min_days_since_filing"])
            <= days_since
            <= int(params["max_days_since_filing"])
        )
        if in_window and growth > threshold and drift > 0:
            return _outcome("BUY", 40.0 + growth * 80.0 + drift * 300.0, rationale)
        if in_window and growth < -threshold and drift < 0:
            return _outcome("SELL", -(40.0 + abs(growth) * 80.0 + abs(drift) * 300.0), rationale)
        return _outcome("HOLD", clamp_score(drift * 200.0), rationale)


# -- 12 quantified wave (deterministic pivot structure) -------------------------


def _pivots(
    highs: list[float], lows: list[float], window: int
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Strict fractal pivots: extreme versus window bars on both sides."""
    pivot_highs: list[tuple[int, float]] = []
    pivot_lows: list[tuple[int, float]] = []
    for i in range(window, len(highs) - window):
        if all(highs[i] > highs[j] for j in range(i - window, i + window + 1) if j != i):
            pivot_highs.append((i, highs[i]))
        if all(lows[i] < lows[j] for j in range(i - window, i + window + 1) if j != i):
            pivot_lows.append((i, lows[i]))
    return pivot_highs, pivot_lows


class QuantifiedWave(LibraryStrategy):
    spec = _spec(
        "swing_quantified_wave",
        "Quantified Wave (Pivot Structure)",
        ("high", "low", "close"),
        ("historical_bars",),
        {"pivot_window": 5},
        "BUY when the deterministic pivot structure is an uptrend (last two "
        "pivot highs higher-high, last two pivot lows higher-low) and the "
        "close breaks above the last pivot high.",
        "SELL when the structure is a downtrend (lower-high + lower-low) "
        "and the close breaks below the last pivot low; HOLD when the "
        "structure is mixed or the breakout has not occurred.",
        "Pivot structure is backward-looking and the last pivot is only "
        "confirmed pivot_window bars later, so entries lag the turn.",
        "WITHHELD without historical_bars or when fewer than two pivot "
        "highs and two pivot lows can be identified.",
        "Subjective Elliott-wave interpretation is NOT implemented: no wave "
        "counts, degrees, or Fibonacci targets. Only the deterministic "
        "fractal-pivot sequence (strict extreme versus pivot_window bars "
        "on both sides) and its HH/HL versus LH/LL classification are used.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        window = int(params["pivot_window"])
        if reason := _bars_ready(ctx, 2 * window + 5):
            return withheld(reason)
        highs, lows = _col(ctx.bars, "high"), _col(ctx.bars, "low")
        pivot_highs, pivot_lows = _pivots(highs, lows, window)
        if len(pivot_highs) < 2 or len(pivot_lows) < 2:
            return withheld(
                f"insufficient pivot structure: need >= 2 pivot highs and 2 "
                f"pivot lows, have {len(pivot_highs)} and {len(pivot_lows)}"
            )
        (_, prev_high), (_, last_high) = pivot_highs[-2], pivot_highs[-1]
        (_, prev_low), (_, last_low) = pivot_lows[-2], pivot_lows[-1]
        close = _last_close(ctx)
        higher_high, higher_low = last_high > prev_high, last_low > prev_low
        lower_high, lower_low = last_high < prev_high, last_low < prev_low
        structure = (
            f"pivot highs {prev_high:.2f} -> {last_high:.2f} "
            f"({'HH' if higher_high else 'LH' if lower_high else 'flat'}), "
            f"pivot lows {prev_low:.2f} -> {last_low:.2f} "
            f"({'HL' if higher_low else 'LL' if lower_low else 'flat'}), "
            f"close {close:.2f}"
        )
        if higher_high and higher_low and close > last_high:
            return _outcome("BUY", 45.0 + (close / last_high - 1.0) * 800.0, structure)
        if lower_high and lower_low and close < last_low:
            return _outcome("SELL", -(45.0 + (1.0 - close / last_low) * 800.0), structure)
        return _outcome("HOLD", 0.0, structure)


SWING_STRATEGIES: tuple[LibraryStrategy, ...] = (
    RelativeStrengthMomentum(),
    TrendPullback(),
    NewHighBreakout(),
    VolatilityContraction(),
    MaBreakout(),
    InstitutionalAccumulation(),
    SectorRotation(),
    SwingRangeBreakout(),
    OversoldReversal(),
    EarningsMomentum(),
    PostEarningsDrift(),
    QuantifiedWave(),
)

__all__ = [
    "SWING_STRATEGIES",
    "EarningsMomentum",
    "InstitutionalAccumulation",
    "MaBreakout",
    "NewHighBreakout",
    "OversoldReversal",
    "PostEarningsDrift",
    "QuantifiedWave",
    "RelativeStrengthMomentum",
    "SectorRotation",
    "SwingRangeBreakout",
    "TrendPullback",
    "VolatilityContraction",
]
