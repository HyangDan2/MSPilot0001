"""Intraday strategy library (WO-MSP-0002 Stage 03, 12 strategies).

Deterministic rules over closed intraday bars and the latest indicator
values. A strategy whose required capability, auxiliary data, indicator,
or bar history is unavailable returns WITHHELD with an explicit reason;
nothing is force-activated on substitute data. Scores in [-100, 100]
rank signal strength from measured quantities and are never profit
probabilities. Profitability is UNVERIFIED (mock data only).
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
    session_groups,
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
        policy="intraday",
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


def _outcome(signal: str, score: float, rationale: str) -> StrategyOutcome:
    return StrategyOutcome(signal, clamp_score(score), rationale)


def _bars_ready(ctx: StrategyContext, minimum: int) -> str | None:
    """Return a withheld reason when bars are unusable, else None."""
    bars = ctx.bars
    if bars is None or len(bars) < minimum:
        have = 0 if bars is None else len(bars)
        return f"insufficient intraday bars: need >= {minimum}, have {have}"
    for column in ("open", "high", "low", "close", "volume", "bar_start"):
        if column not in bars:
            return f"intraday bars missing required column: {column}"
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


def _session_return(session: pd.DataFrame) -> float | None:
    opens = _col(session, "open")
    closes = _col(session, "close")
    if not opens or opens[0] == 0 or math.isnan(opens[0]) or math.isnan(closes[-1]):
        return None
    return closes[-1] / opens[0] - 1.0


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


def _last_bar_day(ctx: StrategyContext) -> date | None:
    if ctx.bars is None or len(ctx.bars) == 0 or "bar_start" not in ctx.bars:
        return None
    ts = pd.to_datetime(ctx.bars["bar_start"], utc=True).dt.tz_convert("Asia/Seoul")
    return ts.iloc[-1].date()


# -- 01 opening range breakout -------------------------------------------------


class OpeningRangeBreakout(LibraryStrategy):
    spec = _spec(
        "intraday_opening_range_breakout",
        "Opening Range Breakout",
        ("open", "high", "low", "close", "volume", "relative_volume_20"),
        ("intraday_bars",),
        {"range_bars": 6, "volume_confirm_multiple": 1.2},
        "BUY when the latest close breaks above the high of the first "
        "range_bars bars of the current session with relative volume at or "
        "above volume_confirm_multiple.",
        "SELL when the latest close breaks below the opening-range low "
        "(exit / short-avoidance); HOLD while price stays inside the range "
        "or a breakout lacks volume confirmation.",
        "False breakouts in the first session hour; wide opening ranges "
        "imply a distant invalidation level at the range low.",
        "WITHHELD without the intraday_bars capability, when the current "
        "session has no bar after the opening range, or when relative "
        "volume cannot be determined.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        range_bars = int(params["range_bars"])
        if reason := _bars_ready(ctx, range_bars + 1):
            return withheld(reason)
        sessions = session_groups(ctx.bars)
        if not sessions or len(sessions[-1]) <= range_bars:
            have = 0 if not sessions else len(sessions[-1])
            return withheld(
                f"insufficient current-session bars after opening range: "
                f"need > {range_bars}, have {have}"
            )
        session = sessions[-1]
        range_high = max(_col(session.iloc[:range_bars], "high"))
        range_low = min(_col(session.iloc[:range_bars], "low"))
        close = _last_close(ctx)
        relvol = _relative_volume(ctx)
        if relvol is None:
            return withheld("required indicator unavailable: relative_volume_20")
        confirm = float(params["volume_confirm_multiple"])
        if close > range_high and relvol >= confirm:
            breakout_pct = (close / range_high - 1.0) * 100.0
            return _outcome(
                "BUY",
                45.0 + breakout_pct * 10.0 + (relvol - confirm) * 10.0,
                f"close {close:.2f} above opening range high {range_high:.2f} "
                f"(+{breakout_pct:.2f}%), relative volume {relvol:.2f} >= {confirm:.2f}",
            )
        if close < range_low:
            breakdown_pct = (1.0 - close / range_low) * 100.0
            return _outcome(
                "SELL",
                -(45.0 + breakdown_pct * 10.0 + max(0.0, relvol - confirm) * 10.0),
                f"close {close:.2f} below opening range low {range_low:.2f} "
                f"(-{breakdown_pct:.2f}%), relative volume {relvol:.2f}",
            )
        return _outcome(
            "HOLD",
            0.0,
            f"close {close:.2f} inside/unconfirmed vs opening range "
            f"[{range_low:.2f}, {range_high:.2f}], relative volume {relvol:.2f} "
            f"(confirm >= {confirm:.2f})",
        )


# -- 02 relative volume surge ---------------------------------------------------


class RelativeVolumeSurge(LibraryStrategy):
    spec = _spec(
        "intraday_relative_volume_surge",
        "Relative Volume Surge",
        ("open", "close", "relative_volume_20"),
        ("intraday_bars",),
        {"surge_multiple": 2.0, "min_move_pct": 0.0},
        "BUY when relative_volume_20 is at or above surge_multiple and the "
        "close is up versus the current session open by more than "
        "min_move_pct percent.",
        "SELL on the mirror image (volume surge with the close down versus "
        "the session open); HOLD when volume is not surging or price is flat.",
        "Volume surges also occur at distribution tops and on news spikes "
        "that reverse; the session-open reference ignores intraday path.",
        "WITHHELD without intraday_bars, without current-session bars, or "
        "when relative_volume_20 is unavailable.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        relvol = _ind(ctx, "relative_volume_20")
        if relvol is None:
            return withheld("required indicator unavailable: relative_volume_20")
        sessions = session_groups(ctx.bars)
        if not sessions:
            return withheld("insufficient intraday bars: no sessions")
        session_open = _col(sessions[-1], "open")[0]
        close = _last_close(ctx)
        if session_open == 0 or math.isnan(session_open):
            return withheld("current session open unavailable")
        move_pct = (close / session_open - 1.0) * 100.0
        surge = float(params["surge_multiple"])
        min_move = float(params["min_move_pct"])
        if relvol >= surge and move_pct > min_move:
            return _outcome(
                "BUY",
                40.0 + (relvol - surge) * 15.0 + move_pct * 5.0,
                f"relative volume {relvol:.2f} >= {surge:.2f} with close "
                f"{close:.2f} up {move_pct:.2f}% vs session open {session_open:.2f}",
            )
        if relvol >= surge and move_pct < -min_move:
            return _outcome(
                "SELL",
                -(40.0 + (relvol - surge) * 15.0 + abs(move_pct) * 5.0),
                f"relative volume {relvol:.2f} >= {surge:.2f} with close "
                f"{close:.2f} down {move_pct:.2f}% vs session open {session_open:.2f}",
            )
        return _outcome(
            "HOLD",
            clamp_score(move_pct * 2.0) if relvol >= surge else 0.0,
            f"relative volume {relvol:.2f} (surge >= {surge:.2f}), move vs "
            f"session open {move_pct:.2f}%",
        )


# -- 03 VWAP pullback -----------------------------------------------------------


class VwapPullback(LibraryStrategy):
    spec = _spec(
        "intraday_vwap_pullback",
        "VWAP Pullback",
        ("close", "vwap_session"),
        ("intraday_bars",),
        {"pullback_band_pct": 0.3, "lookback_bars": 8},
        "BUY when price was extended above session VWAP, pulled back to "
        "within pullback_band_pct percent of VWAP within the last "
        "lookback_bars bars, and the latest close reclaims above VWAP and "
        "above the pullback close.",
        "SELL on the mirror image below VWAP; HOLD when no pullback/reclaim "
        "sequence is present in the lookback window.",
        "VWAP is a session average, not support; pullbacks in a reversing "
        "trend keep falling through it.",
        "WITHHELD without intraday_bars, when vwap_session is unavailable, "
        "or when the current session has too few bars for the sequence.",
        "Only the latest session VWAP is available, so recent closes are "
        "compared against the latest VWAP rather than the VWAP printed at "
        "each historical bar; this approximation is documented, not hidden.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        lookback = int(params["lookback_bars"])
        if reason := _bars_ready(ctx, 4):
            return withheld(reason)
        vwap = _ind(ctx, "vwap_session")
        if vwap is None or vwap <= 0:
            return withheld("required indicator unavailable: vwap_session")
        sessions = session_groups(ctx.bars)
        if not sessions or len(sessions[-1]) < 4:
            have = 0 if not sessions else len(sessions[-1])
            return withheld(
                f"insufficient current-session bars for VWAP pullback: need >= 4, have {have}"
            )
        closes = _col(sessions[-1], "close")
        window = closes[-(lookback + 1) :]
        band = float(params["pullback_band_pct"]) / 100.0
        close = closes[-1]
        prior = window[:-1]
        for direction, label in ((1, "BUY"), (-1, "SELL")):
            if direction * (close / vwap - 1.0) <= 0:
                continue
            for idx, pullback_close in enumerate(prior):
                if abs(pullback_close / vwap - 1.0) > band:
                    continue
                extended_before = any(direction * (c / vwap - 1.0) > band for c in prior[:idx])
                reclaimed = direction * (close - pullback_close) > 0
                if extended_before and reclaimed:
                    deviation_pct = (close / vwap - 1.0) * 100.0
                    return _outcome(
                        label,
                        direction * (40.0 + abs(deviation_pct) * 10.0),
                        f"pullback close {pullback_close:.2f} within "
                        f"{params['pullback_band_pct']}% of VWAP {vwap:.2f} after "
                        f"extension, latest close {close:.2f} "
                        f"({deviation_pct:+.2f}% vs VWAP) reclaimed",
                    )
        deviation_pct = (close / vwap - 1.0) * 100.0
        return _outcome(
            "HOLD",
            clamp_score(deviation_pct * 5.0),
            f"no VWAP pullback/reclaim sequence in last {lookback} bars; "
            f"close {close:.2f} is {deviation_pct:+.2f}% vs VWAP {vwap:.2f}",
        )


# -- 04 sector leadership -------------------------------------------------------


class SectorLeadership(LibraryStrategy):
    spec = _spec(
        "intraday_sector_leadership",
        "Sector Leadership",
        ("open", "close", "sector_session_return"),
        ("intraday_bars", "sector_bars"),
        {"excess_threshold_pct": 0.5},
        "BUY when the instrument session return and the sector session "
        "return are both positive and the instrument leads the sector by at "
        "least excess_threshold_pct percentage points.",
        "SELL on the mirror image (both negative, instrument lagging by the "
        "threshold); HOLD otherwise.",
        "Sector membership/composition is supplied by the caller; a stale "
        "or mismatched sector series invalidates the comparison.",
        "WITHHELD without intraday_bars or sector_bars capability/data, or "
        "when either session return cannot be computed.",
        "sector_bars is a data need, not a provider capability: no provider "
        "in the current contract serves sector bars, so this strategy is "
        "WITHHELD until sector bars are supplied as auxiliary data.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        if ctx.sector_bars is None or len(ctx.sector_bars) == 0:
            return withheld("required auxiliary data unavailable: sector_bars")
        sessions = session_groups(ctx.bars)
        sector_sessions = session_groups(ctx.sector_bars)
        if not sessions or not sector_sessions:
            return withheld("insufficient bars: no instrument/sector sessions")
        instrument_return = _session_return(sessions[-1])
        sector_return = _session_return(sector_sessions[-1])
        if instrument_return is None or sector_return is None:
            return withheld("session return unavailable for instrument or sector_bars")
        excess_pct = (instrument_return - sector_return) * 100.0
        threshold = float(params["excess_threshold_pct"])
        rationale = (
            f"instrument session return {instrument_return * 100:+.2f}%, sector "
            f"{sector_return * 100:+.2f}%, excess {excess_pct:+.2f}pp "
            f"(threshold {threshold:.2f}pp)"
        )
        if instrument_return > 0 and sector_return > 0 and excess_pct >= threshold:
            return _outcome("BUY", 40.0 + excess_pct * 10.0, rationale)
        if instrument_return < 0 and sector_return < 0 and excess_pct <= -threshold:
            return _outcome("SELL", -(40.0 + abs(excess_pct) * 10.0), rationale)
        return _outcome("HOLD", clamp_score(excess_pct * 5.0), rationale)


# -- 05 previous session high/low breakout --------------------------------------


class PreviousHighBreakout(LibraryStrategy):
    spec = _spec(
        "intraday_previous_high_breakout",
        "Previous Session High Breakout",
        ("high", "low", "close", "relative_volume_20"),
        ("intraday_bars",),
        {"volume_boost_multiple": 1.2},
        "BUY when the latest close breaks above the previous session high.",
        "SELL when the latest close breaks below the previous session low; "
        "HOLD while price remains inside the previous session range.",
        "Previous-session levels are widely watched and prone to stop-run "
        "false breaks; relative volume only boosts the score here.",
        "WITHHELD without intraday_bars or when fewer than two sessions of bars are available.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        sessions = session_groups(ctx.bars)
        if len(sessions) < 2:
            return withheld(
                f"insufficient sessions for previous-session levels: "
                f"need >= 2, have {len(sessions)}"
            )
        previous = sessions[-2]
        prev_high = max(_col(previous, "high"))
        prev_low = min(_col(previous, "low"))
        close = _last_close(ctx)
        relvol = _relative_volume(ctx)
        boost = (
            10.0 if relvol is not None and relvol >= float(params["volume_boost_multiple"]) else 0.0
        )
        relvol_text = "unavailable" if relvol is None else f"{relvol:.2f}"
        if close > prev_high:
            breakout_pct = (close / prev_high - 1.0) * 100.0
            return _outcome(
                "BUY",
                45.0 + breakout_pct * 10.0 + boost,
                f"close {close:.2f} above previous session high {prev_high:.2f} "
                f"(+{breakout_pct:.2f}%), relative volume {relvol_text}",
            )
        if close < prev_low:
            breakdown_pct = (1.0 - close / prev_low) * 100.0
            return _outcome(
                "SELL",
                -(45.0 + breakdown_pct * 10.0 + boost),
                f"close {close:.2f} below previous session low {prev_low:.2f} "
                f"(-{breakdown_pct:.2f}%), relative volume {relvol_text}",
            )
        return _outcome(
            "HOLD",
            0.0,
            f"close {close:.2f} inside previous session range "
            f"[{prev_low:.2f}, {prev_high:.2f}], relative volume {relvol_text}",
        )


# -- 06 gap continuation --------------------------------------------------------


class GapUpContinuation(LibraryStrategy):
    spec = _spec(
        "intraday_gap_up_continuation",
        "Gap Continuation",
        ("open", "close"),
        ("intraday_bars",),
        {"gap_threshold_pct": 1.0},
        "BUY when the session opens at least gap_threshold_pct percent above "
        "the previous session close and the latest close holds at or above "
        "the session open.",
        "SELL on the mirror image (gap down, close at or below the open); "
        "HOLD when there is no qualifying gap or the gap is not holding.",
        "Gap-and-go entries chase overnight news; a failed hold can reverse "
        "toward the previous close quickly.",
        "WITHHELD without intraday_bars or when fewer than two sessions of bars are available.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        sessions = session_groups(ctx.bars)
        if len(sessions) < 2:
            return withheld(
                f"insufficient sessions for gap measurement: need >= 2, have {len(sessions)}"
            )
        prev_close = _col(sessions[-2], "close")[-1]
        session_open = _col(sessions[-1], "open")[0]
        close = _last_close(ctx)
        if prev_close == 0 or math.isnan(prev_close) or math.isnan(session_open):
            return withheld("previous session close or session open unavailable")
        gap_pct = (session_open / prev_close - 1.0) * 100.0
        threshold = float(params["gap_threshold_pct"])
        rationale = (
            f"gap {gap_pct:+.2f}% (open {session_open:.2f} vs previous close "
            f"{prev_close:.2f}, threshold {threshold:.2f}%), close {close:.2f}"
        )
        if gap_pct >= threshold and close >= session_open:
            hold_pct = (close / session_open - 1.0) * 100.0
            return _outcome("BUY", 40.0 + gap_pct * 8.0 + hold_pct * 5.0, rationale)
        if gap_pct <= -threshold and close <= session_open:
            hold_pct = (1.0 - close / session_open) * 100.0
            return _outcome("SELL", -(40.0 + abs(gap_pct) * 8.0 + hold_pct * 5.0), rationale)
        return _outcome("HOLD", clamp_score(gap_pct * 3.0), rationale)


# -- 07 intraday range breakout -------------------------------------------------


def _true_ranges(ctx: StrategyContext) -> list[float]:
    highs, lows, closes = _col(ctx.bars, "high"), _col(ctx.bars, "low"), _col(ctx.bars, "close")
    ranges = []
    for i in range(1, len(closes)):
        ranges.append(
            max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        )
    return ranges


def _atr_expansion(ctx: StrategyContext, multiple: float) -> bool | None:
    """Recent true-range expansion; None when it cannot be measured."""
    ranges = _true_ranges(ctx)
    if len(ranges) >= 19:
        recent = sum(ranges[-5:]) / 5.0
        prior = sum(ranges[-19:-5]) / 14.0
        if prior > 0:
            return recent >= prior * multiple
    atr = _ind(ctx, "atr_14")
    if atr is not None and atr > 0:
        last_range = float(ctx.bars["high"].iloc[-1]) - float(ctx.bars["low"].iloc[-1])
        return last_range >= atr * multiple
    return None


class IntradayRangeBreakout(LibraryStrategy):
    spec = _spec(
        "intraday_range_breakout",
        "Intraday Range Breakout",
        ("high", "low", "close", "atr_14"),
        ("intraday_bars",),
        {"lookback_bars": 20, "atr_expansion_multiple": 1.0},
        "BUY when the latest close breaks the high of the prior "
        "lookback_bars bars (excluding the current bar) with true-range "
        "expansion at or above atr_expansion_multiple times the prior "
        "average true range.",
        "SELL on the mirror breakdown below the prior lookback low with "
        "expansion; HOLD inside the range or on an unexpanded breakout.",
        "Range breakouts without volatility expansion frequently revert; "
        "expansion after a long quiet range can also mark exhaustion.",
        "WITHHELD without intraday_bars, with fewer than lookback_bars + 1 "
        "bars, or when ATR expansion cannot be measured (no atr_14 and too "
        "few bars for true ranges).",
        "ATR expansion is measured from bar true ranges (mean of last 5 vs "
        "prior 14) when history allows, else the latest bar range versus "
        "the atr_14 indicator; the method used is not interchangeable.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        lookback = int(params["lookback_bars"])
        if reason := _bars_ready(ctx, lookback + 1):
            return withheld(reason)
        prior = ctx.bars.iloc[-(lookback + 1) : -1]
        prior_high = max(_col(prior, "high"))
        prior_low = min(_col(prior, "low"))
        close = _last_close(ctx)
        expansion = _atr_expansion(ctx, float(params["atr_expansion_multiple"]))
        if expansion is None:
            return withheld("required indicator unavailable: atr_14")
        rationale = (
            f"close {close:.2f} vs prior {lookback}-bar range "
            f"[{prior_low:.2f}, {prior_high:.2f}], ATR expansion "
            f"{'yes' if expansion else 'no'}"
        )
        if close > prior_high and expansion:
            return _outcome("BUY", 45.0 + (close / prior_high - 1.0) * 1000.0, rationale)
        if close < prior_low and expansion:
            return _outcome("SELL", -(45.0 + (1.0 - close / prior_low) * 1000.0), rationale)
        return _outcome("HOLD", 0.0, rationale)


# -- 08 flow-confirmed breakout -------------------------------------------------


class FlowConfirmedBreakout(LibraryStrategy):
    spec = _spec(
        "intraday_flow_confirmed_breakout",
        "Flow-Confirmed Breakout",
        ("high", "low", "close", "investor_flow"),
        ("intraday_bars", "investor_flow"),
        {"lookback_bars": 20, "flow_days": 3},
        "BUY when the close breaks the prior lookback_bars high and foreign "
        "+ institution net buying over the most recent flow_days reported "
        "days is positive.",
        "SELL when the close breaks the prior lookback low with negative "
        "foreign + institution net buying; HOLD on unconfirmed breakouts "
        "or inside the range.",
        "Investor flow is reported daily, so intraday confirmation lags the "
        "breakout and may reflect the previous session's positioning.",
        "WITHHELD without intraday_bars/investor_flow capability, without "
        "investor_flow records for foreign/institution classes, or with "
        "fewer than lookback_bars + 1 bars.",
        "Daily flow granularity limitation: no intraday investor-flow feed "
        "exists in the provider contract, so confirmation uses the most "
        "recent reported days, never same-session flow.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        lookback = int(params["lookback_bars"])
        if reason := _bars_ready(ctx, lookback + 1):
            return withheld(reason)
        if not ctx.investor_flow:
            return withheld("required auxiliary data unavailable: investor_flow")
        net_buy = _flow_net_buy(ctx.investor_flow, int(params["flow_days"]))
        if net_buy is None:
            return withheld("investor_flow has no foreign/institution net_buy_amount records")
        prior = ctx.bars.iloc[-(lookback + 1) : -1]
        prior_high = max(_col(prior, "high"))
        prior_low = min(_col(prior, "low"))
        close = _last_close(ctx)
        rationale = (
            f"close {close:.2f} vs prior {lookback}-bar range "
            f"[{prior_low:.2f}, {prior_high:.2f}], foreign+institution net "
            f"buying (last {params['flow_days']} reported days) {net_buy:,.0f}"
        )
        if close > prior_high and net_buy > 0:
            return _outcome("BUY", 45.0 + (close / prior_high - 1.0) * 1000.0, rationale)
        if close < prior_low and net_buy < 0:
            return _outcome("SELL", -(45.0 + (1.0 - close / prior_low) * 1000.0), rationale)
        return _outcome("HOLD", 0.0, rationale)


# -- 09 gap-down reversal -------------------------------------------------------


class GapDownReversal(LibraryStrategy):
    spec = _spec(
        "intraday_gap_down_reversal",
        "Gap-Down Reversal",
        ("open", "close", "vwap_session"),
        ("intraday_bars",),
        {"gap_threshold_pct": 1.0, "failed_reclaim_pct": 0.5},
        "BUY (reversal) when the session gaps down at least "
        "gap_threshold_pct percent versus the previous close and the latest "
        "close reclaims the session open and, when vwap_session is "
        "available, VWAP as well.",
        "SELL when the gap-down reclaim fails: close below the open by at "
        "least failed_reclaim_pct percent at the session's lowest close; "
        "HOLD otherwise, including when there is no qualifying gap down.",
        "Catching a falling gap risks continuation on genuine bad news; "
        "the reclaim requirement is the only confirmation.",
        "WITHHELD without intraday_bars or when fewer than two sessions of "
        "bars are available. vwap_session is optional confirmation, so its "
        "absence does not withhold.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        sessions = session_groups(ctx.bars)
        if len(sessions) < 2:
            return withheld(
                f"insufficient sessions for gap measurement: need >= 2, have {len(sessions)}"
            )
        prev_close = _col(sessions[-2], "close")[-1]
        session = sessions[-1]
        session_open = _col(session, "open")[0]
        session_closes = _col(session, "close")
        close = session_closes[-1]
        if prev_close == 0 or math.isnan(prev_close) or math.isnan(session_open):
            return withheld("previous session close or session open unavailable")
        gap_pct = (session_open / prev_close - 1.0) * 100.0
        threshold = float(params["gap_threshold_pct"])
        vwap = _ind(ctx, "vwap_session")
        vwap_text = "unavailable" if vwap is None else f"{vwap:.2f}"
        rationale = (
            f"gap {gap_pct:+.2f}% (open {session_open:.2f} vs previous close "
            f"{prev_close:.2f}), close {close:.2f}, VWAP {vwap_text}"
        )
        if gap_pct > -threshold:
            return _outcome("HOLD", 0.0, rationale + "; no qualifying gap down")
        reclaimed = close > session_open and (vwap is None or close >= vwap)
        if reclaimed:
            reclaim_pct = (close / session_open - 1.0) * 100.0
            return _outcome("BUY", 40.0 + abs(gap_pct) * 5.0 + reclaim_pct * 8.0, rationale)
        below_open_pct = (1.0 - close / session_open) * 100.0
        if below_open_pct >= float(params["failed_reclaim_pct"]) and close <= min(session_closes):
            return _outcome("SELL", -(40.0 + below_open_pct * 8.0), rationale + "; reclaim failed")
        return _outcome("HOLD", clamp_score(-below_open_pct * 5.0), rationale)


# -- 10 mean reversion ----------------------------------------------------------


class IntradayMeanReversion(LibraryStrategy):
    spec = _spec(
        "intraday_mean_reversion",
        "Intraday Mean Reversion",
        ("close", "zscore_20", "vwap_session"),
        ("intraday_bars",),
        {"entry_zscore": 2.0},
        "BUY when zscore_20 is at or below -entry_zscore (statistically "
        "oversold versus the trailing 20-bar mean).",
        "SELL when zscore_20 is at or above +entry_zscore; HOLD between "
        "the bands. VWAP deviation, when available, is cited as optional "
        "confirmation only.",
        "Mean reversion fights trends: a -2 z-score in a genuine repricing "
        "can extend to -4 without reverting intraday.",
        "WITHHELD without intraday_bars, without bars, or when zscore_20 is unavailable.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 1):
            return withheld(reason)
        zscore = _ind(ctx, "zscore_20")
        if zscore is None:
            return withheld("required indicator unavailable: zscore_20")
        entry = float(params["entry_zscore"])
        close = _last_close(ctx)
        vwap = _ind(ctx, "vwap_session")
        vwap_text = (
            "VWAP unavailable"
            if vwap is None or vwap == 0
            else f"close {(close / vwap - 1.0) * 100:+.2f}% vs VWAP {vwap:.2f}"
        )
        rationale = f"zscore_20 {zscore:+.2f} (entry |z| >= {entry:.2f}), {vwap_text}"
        if zscore <= -entry:
            return _outcome("BUY", 35.0 + (abs(zscore) - entry) * 25.0, rationale)
        if zscore >= entry:
            return _outcome("SELL", -(35.0 + (abs(zscore) - entry) * 25.0), rationale)
        return _outcome("HOLD", clamp_score(-zscore * 10.0), rationale)


# -- 11 disclosure momentum -----------------------------------------------------


class DisclosureMomentum(LibraryStrategy):
    spec = _spec(
        "intraday_disclosure_momentum",
        "Disclosure Momentum",
        ("open", "close", "relative_volume_20", "disclosures"),
        ("intraday_bars", "disclosures"),
        {"lookback_days": 5, "volume_confirm_multiple": 1.2, "reaction_pct": 0.0},
        "BUY when a disclosure was received within the last lookback_days "
        "calendar days (versus the last bar date) and the session reaction "
        "is positive: session return above reaction_pct percent with "
        "relative volume at or above volume_confirm_multiple.",
        "SELL when a recent disclosure meets a negative reaction (session "
        "return below -reaction_pct with confirming volume); HOLD when no "
        "disclosure is recent or the reaction is unconfirmed.",
        "Disclosure content is not parsed: routine filings and material "
        "events are treated alike, so reaction confirmation carries the "
        "signal and can still be noise.",
        "WITHHELD without intraday_bars/disclosures capability, without "
        "disclosure records, or when relative volume cannot be determined.",
        "News data is unavailable in the provider contract; only filed "
        "disclosures (receipt_date/report_name) are used, never news or "
        "sentiment substitutes.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        if reason := _bars_ready(ctx, 2):
            return withheld(reason)
        if not ctx.disclosures:
            return withheld("required auxiliary data unavailable: disclosures")
        last_day = _last_bar_day(ctx)
        if last_day is None:
            return withheld("last bar date unavailable for disclosure recency")
        recent = []
        for record in ctx.disclosures:
            receipt = _parse_day(record.get("receipt_date"))
            if receipt is None or receipt > last_day:
                continue
            age_days = (last_day - receipt).days
            if age_days <= int(params["lookback_days"]):
                recent.append((age_days, str(record.get("report_name") or "disclosure")))
        sessions = session_groups(ctx.bars)
        if not sessions:
            return withheld("insufficient intraday bars: no sessions")
        session_return = _session_return(sessions[-1])
        if session_return is None:
            return withheld("current session return unavailable")
        relvol = _relative_volume(ctx)
        if relvol is None:
            return withheld("required indicator unavailable: relative_volume_20")
        return_pct = session_return * 100.0
        if not recent:
            return _outcome(
                "HOLD",
                0.0,
                f"no disclosure within {params['lookback_days']} days of "
                f"{last_day.isoformat()}; session return {return_pct:+.2f}%, "
                f"relative volume {relvol:.2f}",
            )
        age_days, report_name = min(recent)
        confirm = float(params["volume_confirm_multiple"])
        reaction = float(params["reaction_pct"])
        rationale = (
            f"disclosure '{report_name}' {age_days} day(s) ago, session "
            f"return {return_pct:+.2f}%, relative volume {relvol:.2f} "
            f"(confirm >= {confirm:.2f})"
        )
        if return_pct > reaction and relvol >= confirm:
            return _outcome("BUY", 40.0 + return_pct * 6.0 + (relvol - confirm) * 10.0, rationale)
        if return_pct < -reaction and relvol >= confirm:
            return _outcome(
                "SELL", -(40.0 + abs(return_pct) * 6.0 + (relvol - confirm) * 10.0), rationale
            )
        return _outcome("HOLD", clamp_score(return_pct * 3.0), rationale)


# -- 12 order flow imbalance ----------------------------------------------------


def order_flow_imbalance(bid_volume: float, ask_volume: float) -> float:
    """Pure order-book imbalance in [-1, 1]: (bid - ask) / (bid + ask).

    Raises ValueError for negative volumes or a zero total, where the
    imbalance is undefined rather than neutral.
    """
    bid, ask = float(bid_volume), float(ask_volume)
    if bid < 0 or ask < 0:
        raise ValueError("bid_volume and ask_volume must be non-negative")
    total = bid + ask
    if total <= 0:
        raise ValueError("order_flow_imbalance undefined for zero total volume")
    return (bid - ask) / total


class OrderFlowImbalance(LibraryStrategy):
    spec = _spec(
        "intraday_order_flow_imbalance",
        "Order Flow Imbalance",
        ("bid_volume", "ask_volume"),
        ("intraday_bars", "order_book"),
        {"imbalance_threshold": 0.3},
        "BUY when order_flow_imbalance(bid_volume, ask_volume) is at or "
        "above imbalance_threshold; bid/ask volumes are read from params "
        "or features if an order-book feed ever supplies them.",
        "SELL when imbalance is at or below -imbalance_threshold; HOLD between the thresholds.",
        "Displayed book volume can be spoofed or cancelled; a single "
        "snapshot imbalance is not executed order flow.",
        "WITHHELD without the order_book capability, or when bid_volume / "
        "ask_volume are not supplied even if the capability is claimed.",
        "No provider in the current contract offers order_book data, so "
        "this strategy is WITHHELD in practice; only the deterministic "
        "imbalance calculation is implemented and unit-tested.",
    )

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        params = self.params(ctx)
        bid = params.get("bid_volume", (ctx.features or {}).get("bid_volume"))
        ask = params.get("ask_volume", (ctx.features or {}).get("ask_volume"))
        if bid is None or ask is None:
            return withheld(
                "required order_book data unavailable: bid_volume/ask_volume not supplied"
            )
        try:
            imbalance = order_flow_imbalance(float(bid), float(ask))
        except (TypeError, ValueError) as exc:
            return withheld(f"order_book data unusable: {exc}")
        threshold = float(params["imbalance_threshold"])
        rationale = (
            f"order flow imbalance {imbalance:+.3f} from bid_volume {float(bid):,.0f} / "
            f"ask_volume {float(ask):,.0f} (threshold {threshold:.2f})"
        )
        if imbalance >= threshold:
            return _outcome("BUY", 30.0 + imbalance * 60.0, rationale)
        if imbalance <= -threshold:
            return _outcome("SELL", -(30.0 + abs(imbalance) * 60.0), rationale)
        return _outcome("HOLD", clamp_score(imbalance * 50.0), rationale)


INTRADAY_STRATEGIES: tuple[LibraryStrategy, ...] = (
    OpeningRangeBreakout(),
    RelativeVolumeSurge(),
    VwapPullback(),
    SectorLeadership(),
    PreviousHighBreakout(),
    GapUpContinuation(),
    IntradayRangeBreakout(),
    FlowConfirmedBreakout(),
    GapDownReversal(),
    IntradayMeanReversion(),
    DisclosureMomentum(),
    OrderFlowImbalance(),
)

__all__ = [
    "INTRADAY_STRATEGIES",
    "DisclosureMomentum",
    "FlowConfirmedBreakout",
    "GapDownReversal",
    "GapUpContinuation",
    "IntradayMeanReversion",
    "IntradayRangeBreakout",
    "OpeningRangeBreakout",
    "OrderFlowImbalance",
    "PreviousHighBreakout",
    "RelativeVolumeSurge",
    "SectorLeadership",
    "VwapPullback",
    "order_flow_imbalance",
]
