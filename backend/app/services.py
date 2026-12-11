"""Service orchestration — wires stores, engines, runtime, and providers.

One :class:`AppServices` per process. Job functions run on the single
managed background worker (never on the API request path) and report
progress through the Job Manager.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

from .config import Settings, load_settings
from .engines import BacktestEngine, DataEngine, FeatureEngine, RankingEngine
from .engines.strategies import STRATEGIES, evaluate_strategy
from .models import MOCK_UNIVERSE
from .providers import build_provider
from .runtime import Dispatcher, JobManager, build_scheduler
from .store import Store

CODE_VERSION = "mspilot-0.1.0"


class AppServices:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        self.store = Store(self.settings)
        self.dispatcher = Dispatcher(self.store)
        self.jobs = JobManager(self.store, self.dispatcher)
        self.data_engine = DataEngine(self.store)
        self.feature_engine = FeatureEngine(self.store, self.data_engine)
        self.backtest_engine = BacktestEngine(self.store)
        self.ranking_engine = RankingEngine()
        self.scheduler = build_scheduler(self.collect_today)
        self.started_at = datetime.now(UTC)

    # -- lifecycle ---------------------------------------------------------
    def startup(self) -> dict:
        interrupted = self.jobs.recover_interrupted()
        if not self.scheduler.running:
            self.scheduler.start()
        return {"interrupted_jobs_recovered": interrupted}

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self.jobs.executor.shutdown(wait=False, cancel_futures=True)
        self.store.close()

    # -- collection ---------------------------------------------------------
    def collect_today(self) -> None:
        """Scheduled daily collection (16:00 KST, weekdays)."""
        today_kst = datetime.now(timezone(timedelta(hours=9))).date()
        self.collect_day(today_kst)

    def collect_day(self, day: date, provider_name: str | None = None) -> dict:
        provider = build_provider(provider_name or self.settings.default_provider, self.settings)
        dataset_id = (
            f"mock-{day.isoformat()}"
            if provider.name == "mock"
            else f"{provider.name}-{day.isoformat()}"
        )
        stats = {
            "dataset_id": dataset_id,
            "provider": provider.name,
            "day": day.isoformat(),
            "batches": [],
        }
        for instrument in provider.list_instruments():
            for interval in ("1m", "5m", "1d"):
                result = self.data_engine.ingest_day(
                    provider, instrument, interval, day, dataset_id
                )
                stats["batches"].append(result)
                self.dispatcher.emit(
                    "market.data.received",
                    {
                        "provider": provider.name,
                        "instrument_id": instrument.instrument_id,
                        "interval": interval,
                        "day": day.isoformat(),
                        "rows_inserted": result["rows_inserted"],
                    },
                )
                self.dispatcher.emit(
                    "market.bar.closed",
                    {
                        "instrument_id": instrument.instrument_id,
                        "interval": interval,
                        "day": day.isoformat(),
                    },
                )
        self.dispatcher.emit(
            "market.session.closed",
            {"day": day.isoformat(), "provider": provider.name, "dataset_id": dataset_id},
        )
        return stats

    # -- job functions (run on the worker) ----------------------------------
    def job_collect(
        self, job_id: str, cancel_flag, day: str, provider_name: str | None = None
    ) -> dict:
        target_day = date.fromisoformat(day)
        provider = build_provider(provider_name or self.settings.default_provider, self.settings)
        instruments = provider.list_instruments()
        total = len(instruments) * 3
        done = 0
        dataset_id = f"mock-{day}" if provider.name == "mock" else f"{provider.name}-{day}"
        stats = {"dataset_id": dataset_id, "provider": provider.name, "day": day, "batches": []}
        for instrument in instruments:
            if cancel_flag.is_set():
                return {**stats, "cancelled": True}
            for interval in ("1m", "5m", "1d"):
                result = self.data_engine.ingest_day(
                    provider, instrument, interval, target_day, dataset_id
                )
                stats["batches"].append(result)
                done += 1
                self.jobs.progress(job_id, int(done / total * 100))
                self.dispatcher.emit(
                    "market.data.received",
                    {
                        "provider": provider.name,
                        "instrument_id": instrument.instrument_id,
                        "interval": interval,
                        "day": day,
                        "rows_inserted": result["rows_inserted"],
                    },
                )
                self.dispatcher.emit(
                    "market.bar.closed",
                    {"instrument_id": instrument.instrument_id, "interval": interval, "day": day},
                )
        self.dispatcher.emit(
            "market.session.closed",
            {"day": day, "provider": provider.name, "dataset_id": dataset_id},
        )
        return stats

    def job_evaluate(
        self,
        job_id: str,
        cancel_flag,
        strategy_id: str,
        interval: str,
        decision_at: str,
        dataset_id: str,
    ) -> dict:
        decision = datetime.fromisoformat(decision_at)
        if decision.tzinfo is None:
            decision = decision.replace(tzinfo=UTC)
        results = []
        instruments = MOCK_UNIVERSE
        for idx, instrument in enumerate(instruments):
            if cancel_flag.is_set():
                return {"cancelled": True, "results": results}
            bars = self.data_engine.bars_as_of(instrument.instrument_id, interval, decision)
            result = evaluate_strategy(
                strategy_id, bars, decision, dataset_id, instrument.instrument_id
            )
            results.append(result)
            self.store.execute_duck(
                """INSERT OR REPLACE INTO signals
                   (dataset_id, engine, strategy_id, strategy_version, instrument_id,
                    decision_at, signal, score, rationale, withheld_reason)
                   VALUES (?, 'strategy', ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    dataset_id,
                    strategy_id,
                    result.strategy_version,
                    instrument.instrument_id,
                    decision,
                    result.signal,
                    result.score,
                    result.rationale,
                    result.withheld_reason,
                ],
            )
            self.dispatcher.emit(
                "feature.updated",
                {
                    "instrument_id": instrument.instrument_id,
                    "decision_at": decision_at,
                    "dataset_id": dataset_id,
                },
            )
            self.dispatcher.emit(
                "strategy.evaluated",
                {
                    "strategy_id": strategy_id,
                    "instrument_id": instrument.instrument_id,
                    "signal": result.signal,
                    "score": round(result.score, 2),
                },
            )
            self.jobs.progress(job_id, int((idx + 1) / len(instruments) * 90))
        ranking = self.ranking_engine.rank(results)
        self.dispatcher.emit("ranking.updated", {"strategy_id": strategy_id, "top": ranking[:5]})
        return {
            "strategy_id": strategy_id,
            "decision_at": decision_at,
            "results": [self._result_dict(r) for r in results],
            "ranking": ranking,
        }

    def job_backtest(
        self,
        job_id: str,
        cancel_flag,
        strategy_id: str,
        instrument_id: str,
        start: str,
        end: str,
        fee_rate: float,
        slippage_bp: float,
        seed: int,
        dataset_id: str,
    ) -> dict:
        bars = self.store.query_bars_df(
            """SELECT * FROM price_bars
               WHERE instrument_id = ? AND interval = '1d'
                 AND bar_start >= ? AND bar_start <= ?
               ORDER BY bar_start""",
            [instrument_id, start, end],
        )
        if cancel_flag.is_set():
            return {"cancelled": True}
        if len(bars) < 61:
            raise ValueError(
                f"backtest needs at least 61 daily bars for {instrument_id} "
                f"in {start}..{end}, got {len(bars)} — collect more days first"
            )
        self.jobs.progress(job_id, 50)
        return self.backtest_engine.run(
            strategy_id,
            instrument_id,
            bars,
            dataset_id,
            seed=seed,
            fee_rate=fee_rate,
            slippage_bp=slippage_bp,
        )

    @staticmethod
    def _result_dict(r) -> dict:
        return {
            "instrument_id": r.instrument_id,
            "strategy_id": r.strategy_id,
            "strategy_version": r.strategy_version,
            "evaluated_at": str(r.evaluated_at),
            "dataset_id": r.dataset_id,
            "signal": r.signal,
            "score": round(r.score, 2),
            "rationale": r.rationale,
            "withheld_reason": r.withheld_reason,
        }

    # -- read helpers ---------------------------------------------------------
    def provider_status(self) -> list[dict]:
        out = []
        for name in ("mock", "kis", "kiwoom", "krx", "dart"):
            out.append(build_provider(name, self.settings).status())
        return out

    def strategies(self) -> list[dict]:
        return [
            {
                "strategy_id": s.strategy_id,
                "version": s.version,
                "name": "Momentum" if s.strategy_id == "momentum" else "Mean Reversion",
                "params": s.default_params,
            }
            for s in STRATEGIES.values()
        ]
