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
from .strategy_library import LIBRARY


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
    policy: ExecutionPolicy | None = None,
    *,
    provider: str = "",
    capabilities: frozenset[str] | set[str] | None = None,
    benchmark_bars=None,
    sector_bars=None,
    investor_flow: list[dict] | None = None,
    disclosures: list[dict] | None = None,
    financials: list[dict] | None = None,
    features_override: dict | None = None,
    indicators_override: dict | None = None,
) -> StrategyResult:
    """Evaluate one strategy on already point-in-time-filtered bars.

    Legacy baseline strategies (momentum / mean_reversion) and the
    Stage 03 Strategy Library (24 modules) share this entry point and
    the Stage 01 event path. Every result carries dataset / provider /
    data-kind / revision / experiment / strategy-version identity.
    """
    policy = policy or POLICIES["swing"]
    identity = _signal_identity(strategy_id, dataset_id, provider, bars, params, policy)
    if strategy_id in LIBRARY:
        return _evaluate_library(
            strategy_id,
            bars,
            decision_at,
            dataset_id,
            instrument_id,
            params,
            policy,
            identity,
            capabilities=capabilities,
            benchmark_bars=benchmark_bars,
            sector_bars=sector_bars,
            investor_flow=investor_flow,
            disclosures=disclosures,
            financials=financials,
            features_override=features_override,
            indicators_override=indicators_override,
        )
    strategy = STRATEGIES.get(strategy_id)
    if strategy is None:
        raise ValueError(f"unknown strategy: {strategy_id}")
    merged = {**policy.strategy_params.get(strategy_id, {}), **(params or {})}
    if features_override is not None:
        feats = features_override
    else:
        try:
            feats = compute_features(
                bars, decision_at, ma_short=policy.ma_short, ma_long=policy.ma_long
            )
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
                policy=policy.name,
                **identity,
            )
    signal, score, rationale = strategy.evaluate(feats, merged)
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
        policy=policy.name,
        **identity,
    )


def _signal_identity(strategy_id, dataset_id, provider, bars, params, policy) -> dict:
    """Mock/Live isolation identity for one evaluation (§3.4)."""
    import hashlib
    import json as _json

    revision = 0
    if bars is not None and len(bars) and "revision" in getattr(bars, "columns", []):
        try:
            revision = int(bars["revision"].max())
        except Exception:  # noqa: BLE001 — identity must never break evaluation
            revision = 0
    version = (
        LIBRARY[strategy_id].version
        if strategy_id in LIBRARY
        else STRATEGIES[strategy_id].version
        if strategy_id in STRATEGIES
        else ""
    )
    experiment_id = hashlib.sha256(
        _json.dumps(
            {
                "strategy": strategy_id,
                "version": version,
                "dataset": dataset_id,
                "provider": provider,
                "policy": policy.name,
                "params": params or {},
            },
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()[:16]
    return {
        "provider": provider,
        "data_kind": "mock" if provider == "mock" else ("live" if provider else ""),
        "revision": revision,
        "experiment_id": experiment_id,
    }


def _evaluate_library(
    strategy_id,
    bars,
    decision_at,
    dataset_id,
    instrument_id,
    params,
    policy,
    identity,
    *,
    capabilities,
    benchmark_bars,
    sector_bars,
    investor_flow,
    disclosures,
    financials,
    features_override=None,
    indicators_override=None,
) -> StrategyResult:
    from .indicators import compute_indicators
    from .strategy_library.base import StrategyContext

    strategy = LIBRARY[strategy_id]
    merged = {**policy.strategy_params.get(strategy_id, {}), **(params or {})}
    if features_override is not None:
        feats = features_override
    else:
        try:
            feats = compute_features(
                bars, decision_at, ma_short=policy.ma_short, ma_long=policy.ma_long
            )
        except InsufficientData:
            feats = {}
    periods_per_year = 252 if policy.interval == "1d" else 252 * 78
    ctx = StrategyContext(
        bars=bars,
        features=feats,
        indicators=indicators_override
        if indicators_override is not None
        else compute_indicators(
            bars, benchmark_bars=benchmark_bars, periods_per_year=periods_per_year
        ),
        benchmark_bars=benchmark_bars,
        sector_bars=sector_bars,
        investor_flow=investor_flow,
        disclosures=disclosures,
        financials=financials,
        capabilities=frozenset(capabilities or ()),
        policy=policy.name,
        params=merged,
    )
    outcome = strategy.evaluate(ctx)
    return StrategyResult(
        instrument_id=instrument_id,
        strategy_id=strategy_id,
        strategy_version=strategy.version,
        evaluated_at=decision_at,
        dataset_id=dataset_id,
        signal=outcome.signal,
        score=outcome.score,
        rationale=outcome.rationale,
        withheld_reason=outcome.withheld_reason,
        features={**feats, "indicators": ctx.indicators},
        policy=policy.name,
        **identity,
    )


def strategy_ids_for_policy(policy_name: str) -> list[str]:
    """Legacy baselines run under both policies; library strategies run
    under their declared policy only (intraday/swing separation, F08)."""
    from .strategy_library import INTRADAY_IDS, SWING_IDS

    library = INTRADAY_IDS if policy_name == "intraday" else SWING_IDS
    return [*STRATEGIES, *library]


# -- Execution policies (WO-MSP-0002 F08) ----------------------------------
# Intraday and Swing are independent execution policies: different bar
# interval, feature windows, strategy parameters, decision cadence, and
# holding rule. They share strategy *modules* but never share policy state.
from dataclasses import dataclass as _dataclass


@_dataclass(frozen=True)
class ExecutionPolicy:
    name: str  # intraday / swing
    interval: str  # bar interval decisions are made on
    ma_short: int
    ma_long: int
    strategy_params: dict  # strategy_id -> param overrides
    force_exit_session_end: bool  # intraday: no overnight holding
    description: str


POLICIES: dict[str, ExecutionPolicy] = {
    "swing": ExecutionPolicy(
        name="swing",
        interval="1d",
        ma_short=20,
        ma_long=60,
        strategy_params={},
        force_exit_session_end=False,
        description="Daily bars, MA20/60 features, positions may hold overnight.",
    ),
    "intraday": ExecutionPolicy(
        name="intraday",
        interval="5m",
        ma_short=5,
        ma_long=20,
        strategy_params={
            "momentum": {"ma_short": 5, "ma_long": 20},
            "mean_reversion": {"ma_long": 20, "z_buy": -1.5, "z_sell": 1.5},
        },
        force_exit_session_end=True,
        description="5-minute bars, MA5/20 features, tighter mean-reversion "
        "band, positions force-closed at session end (no overnight).",
    ),
}


def get_policy(name: str | None) -> ExecutionPolicy:
    policy = POLICIES.get(name or "swing")
    if policy is None:
        raise ValueError(f"unknown execution policy: {name!r} (use intraday|swing)")
    return policy
