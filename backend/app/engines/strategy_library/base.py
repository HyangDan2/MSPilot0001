"""Strategy Library contract (WO-MSP-0002 Stage 03, §6.4).

Every library strategy is an independent module exposing one
:class:`LibraryStrategy` subclass with a complete :class:`StrategySpec`:
id/version, required features, required provider capabilities,
parameters, signal contract, entry/exit rules, risk conditions, and
withheld conditions.

Signal contract: ``BUY`` / ``SELL`` / ``HOLD`` / ``WITHHELD`` with a
ranking score in [-100, 100]. **A score is never a profit probability**
(probability estimation is Stage 04). A strategy whose required
capability or auxiliary data is unavailable returns WITHHELD with an
explicit reason — it is never force-activated on substitute data.
Implementation-complete is distinct from profitability-verified;
profitability on Mock data is UNVERIFIED.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import pandas as pd

SIGNALS = ("BUY", "SELL", "HOLD", "WITHHELD")


def clamp_score(x: float) -> float:
    return max(-100.0, min(100.0, float(x)))


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    version: str
    name: str
    policy: str  # "intraday" | "swing"
    required_features: tuple[str, ...]
    required_capabilities: tuple[str, ...]  # provider Capability values / data needs
    default_params: dict
    signal_contract: str
    entry_rules: str
    exit_rules: str
    risk_conditions: str
    withheld_conditions: str
    limitations: str = ""
    profitability_status: str = "UNVERIFIED (mock data only; Stage 04/05 validation pending)"

    def to_dict(self) -> dict:
        return {
            "strategy_id": self.strategy_id,
            "version": self.version,
            "name": self.name,
            "policy": self.policy,
            "required_features": list(self.required_features),
            "required_capabilities": list(self.required_capabilities),
            "params": dict(self.default_params),
            "signal_contract": self.signal_contract,
            "entry_rules": self.entry_rules,
            "exit_rules": self.exit_rules,
            "risk_conditions": self.risk_conditions,
            "withheld_conditions": self.withheld_conditions,
            "limitations": self.limitations,
            "profitability_status": self.profitability_status,
        }


@dataclass
class StrategyContext:
    """Point-in-time inputs for one evaluation. Bars are closed bars only,
    oldest first, with open/high/low/close/volume/bar_start columns."""

    bars: pd.DataFrame
    features: dict = field(default_factory=dict)
    indicators: dict = field(default_factory=dict)  # latest values, None = unavailable
    benchmark_bars: pd.DataFrame | None = None
    sector_bars: pd.DataFrame | None = None
    investor_flow: list[dict] | None = None  # daily net-buy records, PIT-filtered
    disclosures: list[dict] | None = None  # PIT-filtered disclosure records
    financials: list[dict] | None = None  # PIT-filtered financial records
    capabilities: frozenset[str] = frozenset()  # available provider capabilities
    policy: str = "swing"
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class StrategyOutcome:
    signal: str
    score: float
    rationale: str
    withheld_reason: str | None = None


def withheld(reason: str) -> StrategyOutcome:
    return StrategyOutcome("WITHHELD", 0.0, f"withheld: {reason}", reason)


class LibraryStrategy:
    spec: ClassVar[StrategySpec]

    @property
    def strategy_id(self) -> str:
        return self.spec.strategy_id

    @property
    def version(self) -> str:
        return self.spec.version

    @property
    def default_params(self) -> dict:
        return dict(self.spec.default_params)

    def params(self, ctx: StrategyContext) -> dict:
        return {**self.spec.default_params, **(ctx.params or {})}

    def missing_capabilities(self, ctx: StrategyContext) -> list[str]:
        return [c for c in self.spec.required_capabilities if c not in ctx.capabilities]

    def evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        missing = self.missing_capabilities(ctx)
        if missing:
            return withheld("required capability unavailable: " + ", ".join(missing))
        return self._evaluate(ctx)

    def _evaluate(self, ctx: StrategyContext) -> StrategyOutcome:
        raise NotImplementedError


# -- shared bar helpers -------------------------------------------------------


def closes(ctx: StrategyContext) -> pd.Series:
    return pd.to_numeric(ctx.bars["close"], errors="coerce").astype(float)


def session_groups(bars: pd.DataFrame) -> list[pd.DataFrame]:
    """Group intraday bars by KST calendar date of bar_start (oldest first)."""
    if bars is None or len(bars) == 0 or "bar_start" not in bars:
        return []
    ts = pd.to_datetime(bars["bar_start"], utc=True).dt.tz_convert("Asia/Seoul")
    return [g for _, g in bars.groupby(ts.dt.date, sort=True)]
