"""Ranking Engine — ranks instruments by score per strategy version.

Ranking is computed only after strategy evaluation completes
(``strategy.evaluated`` -> ``ranking.updated``). Scores are ranking
signals; the ranking never implies a probability of profit.
"""

from __future__ import annotations

from ..models import StrategyResult


class RankingEngine:
    def rank(self, results: list[StrategyResult]) -> list[dict]:
        ranked = sorted(
            (r for r in results if r.signal != "WITHHELD"),
            key=lambda r: r.score,
            reverse=True,
        )
        return [
            {
                "rank": i + 1,
                "instrument_id": r.instrument_id,
                "strategy_id": r.strategy_id,
                "strategy_version": r.strategy_version,
                "signal": r.signal,
                "score": round(r.score, 2),
                "rationale": r.rationale,
                "evaluated_at": str(r.evaluated_at),
                "dataset_id": r.dataset_id,
            }
            for i, r in enumerate(ranked)
        ]
