"""Baseline Analysis Engine (TASK-04) — Strategy A and Strategy B only.

Strategies are modular and versioned: each has an id, a version, and a
parameter dict. Evaluation returns a signal, a score, and a rationale.
**A score is a ranking signal in [-100, 100]; it is never a profit
probability.** When observations are insufficient the engine withholds
the recommendation (signal WITHHELD) and records the reason.
"""

from __future__ import annotations

from typing import ClassVar

from ..models import StrategyResult
from .features import InsufficientData, compute_features


def _clamp_score(x: float) -> float:
    return max(-100.0, min(100.0, x))


class Strategy:
    strategy_id: str = "base"
    version: str = "1.0.0"
    default_params: ClassVar[dict] = {}

    def evaluate(self, features: dict, params: dict | None = None) -> tuple[str, float, str]:
        raise NotImplementedError


class MomentumStrategy(Strategy):
    """Strategy A — Momentum v1.

    BUY when the short MA is above the long MA (uptrend), the 20-bar
    relative return is positive, and volume is expanding. SELL on the
    mirror conditions. Score combines trend, return, and volume change.
    """

    strategy_id = "momentum"
    version = "1.0.0"
    default_params: ClassVar[dict] = {
        "ma_short": 20,
        "ma_long": 60,
        "return_threshold": 0.0,
        "volume_threshold": 0.0,
    }

    def evaluate(self, features: dict, params: dict | None = None) -> tuple[str, float, str]:
        p = {**self.default_params, **(params or {})}
        trend = features["trend"]
        ret20 = features["return_20"]
        vol_chg = features["volume_change"]
        score = _clamp_score(40 * trend + 400 * ret20 + 20 * vol_chg)
        if trend > 0 and ret20 > p["return_threshold"] and vol_chg > p["volume_threshold"]:
            signal = "BUY"
            why = (
                f"uptrend (MA{p['ma_short']}>MA{p['ma_long']}), "
                f"20-bar return {ret20:+.2%}, volume change {vol_chg:+.2%}"
            )
        elif trend < 0 and ret20 < -p["return_threshold"] and vol_chg < -p["volume_threshold"]:
            signal = "SELL"
            why = (
                f"downtrend (MA{p['ma_short']}<MA{p['ma_long']}), "
                f"20-bar return {ret20:+.2%}, volume change {vol_chg:+.2%}"
            )
        else:
            signal = "HOLD"
            why = (
                f"no momentum confirmation (trend {trend:+d}, "
                f"20-bar return {ret20:+.2%}, volume change {vol_chg:+.2%})"
            )
        return signal, score, why


class MeanReversionStrategy(Strategy):
    """Strategy B — Mean Reversion v1.

    BUY when price is far below its 60-bar mean (Z-score <= -2),
    SELL when far above (Z-score >= +2). Score is driven by -Z so that
    oversold reads positive. HOLD inside the band.
    """

    strategy_id = "mean_reversion"
    version = "1.0.0"
    default_params: ClassVar[dict] = {"ma_long": 60, "z_buy": -2.0, "z_sell": 2.0}

    def evaluate(self, features: dict, params: dict | None = None) -> tuple[str, float, str]:
        p = {**self.default_params, **(params or {})}
        z = features["z_score"]
        ma_dev = features["ma_deviation"]
        score = _clamp_score(-25 * z)
        if z <= p["z_buy"]:
            signal = "BUY"
            why = f"oversold: Z={z:+.2f} (<= {p['z_buy']}), MA deviation {ma_dev:+.2%}"
        elif z >= p["z_sell"]:
            signal = "SELL"
            why = f"overbought: Z={z:+.2f} (>= {p['z_sell']}), MA deviation {ma_dev:+.2%}"
        else:
            signal = "HOLD"
            why = f"inside band: Z={z:+.2f}, MA deviation {ma_dev:+.2%}"
        return signal, score, why


STRATEGIES: dict[str, Strategy] = {
    "momentum": MomentumStrategy(),
    "mean_reversion": MeanReversionStrategy(),
}


def evaluate_strategy(
    strategy_id: str,
    bars,
    decision_at,
    dataset_id: str,
    instrument_id: str,
    params: dict | None = None,
) -> StrategyResult:
    """Evaluate one strategy on already point-in-time-filtered bars."""
    strategy = STRATEGIES.get(strategy_id)
    if strategy is None:
        raise ValueError(f"unknown strategy: {strategy_id}")
    try:
        feats = compute_features(bars, decision_at)
    except InsufficientData as exc:
        return StrategyResult(
            instrument_id=instrument_id,
            strategy_id=strategy_id,
            strategy_version=strategy.version,
            evaluated_at=decision_at,
            dataset_id=dataset_id,
            signal="WITHHELD",
            score=0.0,
            rationale="insufficient closed bars for feature computation",
            withheld_reason=str(exc),
            features={},
        )
    signal, score, rationale = strategy.evaluate(feats, params)
    return StrategyResult(
        instrument_id=instrument_id,
        strategy_id=strategy_id,
        strategy_version=strategy.version,
        evaluated_at=decision_at,
        dataset_id=dataset_id,
        signal=signal,
        score=score,
        rationale=rationale,
        features=feats,
    )
