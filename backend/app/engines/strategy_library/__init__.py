"""Strategy Library registry (WO-MSP-0002 Stage 03, §6.4).

24 deterministic strategies: 12 intraday + 12 swing. Each strategy is
implementation-complete against the contract in :mod:`.base`; strategies
whose required capability or auxiliary data is unavailable return
WITHHELD at evaluation time rather than being force-activated.
Profitability is UNVERIFIED (mock data only; Stage 04/05 validation
pending).
"""

from __future__ import annotations

from .base import (
    LibraryStrategy,
    StrategyContext,
    StrategyOutcome,
    StrategySpec,
)
from .intraday import INTRADAY_STRATEGIES, order_flow_imbalance
from .swing import SWING_STRATEGIES

ALL_STRATEGIES: tuple[LibraryStrategy, ...] = INTRADAY_STRATEGIES + SWING_STRATEGIES

LIBRARY: dict[str, LibraryStrategy] = {s.strategy_id: s for s in ALL_STRATEGIES}

INTRADAY_IDS: tuple[str, ...] = tuple(s.strategy_id for s in INTRADAY_STRATEGIES)
SWING_IDS: tuple[str, ...] = tuple(s.strategy_id for s in SWING_STRATEGIES)


def get_library_strategy(strategy_id: str) -> LibraryStrategy:
    """Return the registered strategy instance; KeyError when unknown."""
    try:
        return LIBRARY[strategy_id]
    except KeyError:
        raise KeyError(f"unknown strategy_id: {strategy_id}") from None


def catalog() -> list[dict]:
    """Serializable spec catalog for all 24 strategies, intraday first."""
    return [strategy.spec.to_dict() for strategy in ALL_STRATEGIES]


__all__ = [
    "ALL_STRATEGIES",
    "INTRADAY_IDS",
    "INTRADAY_STRATEGIES",
    "LIBRARY",
    "SWING_IDS",
    "SWING_STRATEGIES",
    "LibraryStrategy",
    "StrategyContext",
    "StrategyOutcome",
    "StrategySpec",
    "catalog",
    "get_library_strategy",
    "order_flow_imbalance",
]
