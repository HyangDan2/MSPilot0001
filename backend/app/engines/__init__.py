"""Engines — Data, Feature, Statistical, Regime, Strategy, Backtest, Ranking."""

from .backtest import BacktestEngine
from .collection import CollectionManager
from .data_engine import DataEngine
from .execution import CostModel, compute_metrics, simulate_fill
from .features import FeatureEngine
from .indicators import INDICATOR_SPECS, compute_indicators, indicator_frame
from .paper import PaperTradingEngine
from .portfolio_backtest import PortfolioBacktestEngine, PortfolioConfig
from .ranking import RankingEngine
from .regime import classify_regime, classify_regime_series
from .strategies import STRATEGIES, evaluate_strategy, strategy_ids_for_policy
from .strategy_library import LIBRARY

__all__ = [
    "INDICATOR_SPECS",
    "LIBRARY",
    "STRATEGIES",
    "BacktestEngine",
    "CollectionManager",
    "CostModel",
    "DataEngine",
    "FeatureEngine",
    "PaperTradingEngine",
    "PortfolioBacktestEngine",
    "PortfolioConfig",
    "RankingEngine",
    "classify_regime",
    "classify_regime_series",
    "compute_indicators",
    "compute_metrics",
    "evaluate_strategy",
    "indicator_frame",
    "simulate_fill",
    "strategy_ids_for_policy",
]
