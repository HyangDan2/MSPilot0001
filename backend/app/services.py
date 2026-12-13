"""Service orchestration — wires stores, engines, runtime, and providers.

One :class:`AppServices` per process. Job functions run on the single
managed background worker (never on the API request path) and report
progress through the Job Manager.

Event pipeline (WO-MSP-0002 F03): ``market.bar.closed`` actually drives
Feature → Strategy evaluation, and ``market.session.closed`` drives
Ranking. Duplicate bar-closed events are suppressed by persisted dedup
keys, so re-collection never duplicates downstream compute.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta, timezone

from .config import Settings, load_settings
from .engines import (
    BacktestEngine,
    CollectionManager,
    DataEngine,
    FeatureEngine,
    PaperTradingEngine,
    PortfolioBacktestEngine,
    RankingEngine,
)
from .engines.strategies import (
    POLICIES,
    STRATEGIES,
    evaluate_strategy,
    get_policy,
    strategy_ids_for_policy,
)
from .models import Instrument
from .providers import build_provider
from .runtime import Dispatcher, JobManager, build_scheduler
from .store import Store

logger = logging.getLogger(__name__)
from . import __version__ as _APP_VERSION

CODE_VERSION = f"mspilot-{_APP_VERSION}"
KST = timezone(timedelta(hours=9))


class AppServices:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        self.store = Store(self.settings)
        self.dispatcher = Dispatcher(self.store)
        self.jobs = JobManager(self.store, self.dispatcher)
        self.data_engine = DataEngine(self.store)
        self.collection = CollectionManager(self.store, self.data_engine, self.dispatcher)
        self.feature_engine = FeatureEngine(self.store, self.data_engine)
        self.backtest_engine = BacktestEngine(self.store)
        self.portfolio_backtest = PortfolioBacktestEngine(self.store)
        self.paper = PaperTradingEngine(self.store)
        self.ranking_engine = RankingEngine()
        from .engines.alpha_service import AlphaService

        self.alpha = AlphaService(self.store)
        from .settings_service import SettingsService

        self.settings_service = SettingsService(self.store, self.settings)
        self.scheduler = build_scheduler(self._scheduled_collect, self.store)
        self.started_at = datetime.now(UTC)
        # F03: wire the event pipeline.
        self.dispatcher.subscribe(self._on_event)

    # -- lifecycle ---------------------------------------------------------
    def effective_settings(self) -> Settings:
        """Base env settings merged with Settings-UI overrides (Stage 06)."""
        return self.settings_service.effective_settings()

    def startup(self) -> dict:
        interrupted = self.jobs.recover_interrupted()
        if not self.scheduler.running:
            self.scheduler.start()
        return {"interrupted_jobs_recovered": interrupted}

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self.jobs.executor.shutdown(wait=False, cancel_futures=True)
        bridge = getattr(self, "_sse_bridge", None)
        if bridge is not None:
            bridge.close()
        self.store.close()

    # -- universe (F04: provider/store-owned, never hardcoded in core) -----
    def universe(self, provider_name: str | None = None) -> list[Instrument]:
        provider = build_provider(
            provider_name or self.effective_settings().default_provider,
            self.effective_settings(),
        )
        instruments = provider.list_instruments()
        if instruments:
            return instruments
        return [
            Instrument(
                r["instrument_id"],
                r["isin"],
                r["ticker"],
                r["name"],
                exchange=r["exchange"],
                market=r["market"],
                sector=r["sector"],
            )
            for r in self.store.list_instruments()
        ]

    # -- collection ----------------------------------------------------------
    def _scheduled_collect(self, target: str = "mock") -> None:
        today_kst = datetime.now(KST).date()
        if today_kst.weekday() < 5:
            self.collect_day(today_kst, target or None)

    def collect_today(self) -> None:
        self._scheduled_collect(self.settings_service.active_provider())

    def _collect(
        self, day, provider_name, cancel_flag=None, job_id=None, intervals=("1m", "5m", "1d")
    ):
        provider = build_provider(
            provider_name or self.effective_settings().default_provider,
            self.effective_settings(),
        )
        dataset_id = (
            f"mock-{day.isoformat()}"
            if provider.name == "mock"
            else f"{provider.name}-{day.isoformat()}"
        )
        instruments = provider.list_instruments()
        total = max(1, len(instruments) * len(intervals))
        done = 0
        stats = {
            "dataset_id": dataset_id,
            "provider": provider.name,
            "day": day.isoformat(),
            "batches": [],
        }
        for instrument in instruments:
            if cancel_flag is not None and cancel_flag.is_set():
                return {**stats, "cancelled": True}
            for interval in intervals:
                result = self.data_engine.ingest_day(
                    provider, instrument, interval, day, dataset_id
                )
                stats["batches"].append(result)
                done += 1
                if job_id:
                    self.jobs.progress(job_id, int(done / total * 100))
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
                decision_at = result.get("last_available_ts")
                self.dispatcher.emit(
                    "market.bar.closed",
                    {
                        "provider": provider.name,
                        "dataset_id": dataset_id,
                        "instrument_id": instrument.instrument_id,
                        "interval": interval,
                        "day": day.isoformat(),
                        "decision_at": decision_at,
                    },
                    dedup_key=(
                        f"bar.closed|{provider.name}|{dataset_id}|"
                        f"{instrument.instrument_id}|{interval}|{decision_at}"
                    ),
                )
        self.dispatcher.emit(
            "market.session.closed",
            {"day": day.isoformat(), "provider": provider.name, "dataset_id": dataset_id},
            dedup_key=f"session.closed|{provider.name}|{dataset_id}|{day.isoformat()}",
        )
        return stats

    def collect_day(
        self,
        day: date,
        provider_name: str | None = None,
        intervals: tuple[str, ...] = ("1m", "5m", "1d"),
    ) -> dict:
        return self._collect(day, provider_name, intervals=intervals)

    # -- event pipeline (F03) --------------------------------------------------
    def _on_event(self, event_type: str, payload: dict) -> None:
        if event_type == "market.bar.closed":
            self._pipeline_bar_closed(payload)
        elif event_type == "market.session.closed":
            self._pipeline_session_closed(payload)
        elif event_type == "collection.trigger":
            # Event-driven collection (Stage 02): an external/session
            # event requests incremental collection on the worker.
            provider_name = payload.get("provider") or self.settings_service.active_provider()
            dataset_id = payload.get("dataset_id") or f"{provider_name}-incremental"
            self.jobs.submit(
                "incremental_collection",
                provider_name,
                dataset_id,
                self.job_incremental,
                provider_name,
                dataset_id,
                tuple(payload.get("intervals") or ("1d",)),
            )

    def _pipeline_bar_closed(self, payload: dict) -> None:
        interval = payload.get("interval")
        decision_raw = payload.get("decision_at")
        if not interval or not decision_raw:
            return
        # Policy is selected by interval: 1d -> swing, intraday bars -> intraday.
        policy = POLICIES["swing"] if interval == "1d" else POLICIES["intraday"]
        if interval != policy.interval:
            return  # e.g. 1m bars feed the 5m intraday policy, not a second run
        decision = datetime.fromisoformat(str(decision_raw))
        if decision.tzinfo is None:
            decision = decision.replace(tzinfo=UTC)
        instrument_id = payload["instrument_id"]
        dataset_id = payload.get("dataset_id", "")
        provider = payload.get("provider")
        # Provider-scoped history (collection dataset ids are per-day
        # batches; analysis scope is the provider — see F06 isolation
        # params on the query APIs for dataset-scoped reads).
        bars = self.data_engine.bars_as_of(
            instrument_id,
            interval,
            decision,
            limit=policy.ma_long + 40,
            provider=provider,
        )
        aux = self._strategy_aux(instrument_id, interval, decision, provider)
        # Compute features/indicators once per bar-closed event, shared by
        # all strategies under the policy (Stage 03 library included).
        from .engines.features import InsufficientData, compute_features
        from .engines.indicators import compute_indicators

        try:
            shared_features = compute_features(
                bars, decision, ma_short=policy.ma_short, ma_long=policy.ma_long
            )
        except InsufficientData:
            shared_features = {}
        shared_indicators = compute_indicators(
            bars,
            benchmark_bars=aux["benchmark_bars"],
            periods_per_year=252 if interval == "1d" else 252 * 78,
        )
        # Feature step persisted once per bar-closed event (shared inputs).
        if shared_features:
            import json as _json

            self.store.execute_duck(
                """INSERT OR REPLACE INTO features
                   (dataset_id, engine, instrument_id, decision_at, spec_version,
                    feature_json, input_available_ts)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [
                    dataset_id,
                    f"feature:{policy.name}",
                    instrument_id,
                    decision,
                    shared_features.get("spec_version", ""),
                    _json.dumps(
                        {**shared_features, "indicators": shared_indicators},
                        ensure_ascii=False,
                    ),
                    bars["available_ts"].max() if len(bars) else decision,
                ],
            )
        results = [
            evaluate_strategy(
                strategy_id,
                bars,
                decision,
                dataset_id,
                instrument_id,
                policy=policy,
                provider=provider or "",
                features_override=shared_features or None,
                indicators_override=shared_indicators,
                **aux,
            )
            for strategy_id in strategy_ids_for_policy(policy.name)
        ]
        self._persist_signals(results, policy.name)
        for result in results:
            self.dispatcher.emit(
                "strategy.evaluated",
                {
                    "strategy_id": result.strategy_id,
                    "instrument_id": instrument_id,
                    "signal": result.signal,
                    "score": round(result.score, 2),
                    "policy": policy.name,
                    "dataset_id": dataset_id,
                },
            )
        self.dispatcher.emit(
            "feature.updated",
            {
                "instrument_id": instrument_id,
                "decision_at": str(decision),
                "dataset_id": dataset_id,
                "policy": policy.name,
            },
        )

    def _pipeline_session_closed(self, payload: dict) -> None:
        dataset_id = payload.get("dataset_id", "")
        for policy in POLICIES.values():
            for strategy_id in strategy_ids_for_policy(policy.name):
                rows = self.store.query_bars(
                    """SELECT instrument_id, strategy_id, strategy_version, signal,
                              score, rationale, decision_at, dataset_id
                       FROM signals
                       WHERE strategy_id = ? AND policy = ? AND dataset_id = ?
                         AND decision_at = (
                           SELECT MAX(decision_at) FROM signals
                           WHERE strategy_id = ? AND policy = ? AND dataset_id = ?)
                       ORDER BY score DESC""",
                    [strategy_id, policy.name, dataset_id, strategy_id, policy.name, dataset_id],
                )
                if rows:
                    self.dispatcher.emit(
                        "ranking.updated",
                        {
                            "strategy_id": strategy_id,
                            "policy": policy.name,
                            "dataset_id": dataset_id,
                            "top": [
                                {"instrument_id": r[0], "signal": r[3], "score": round(r[4], 2)}
                                for r in rows[:5]
                            ],
                        },
                    )
        self._alpha_on_session_closed(payload)
        self._paper_on_session_closed(payload)

    def _alpha_on_session_closed(self, payload: dict) -> None:
        """Stage 04: after ranking, alpha-rank the latest signals when a
        recommended model exists for this provider/interval. Failures
        are logged and never break the event pipeline."""
        provider = payload.get("provider") or self.settings_service.active_provider()
        dataset_id = payload.get("dataset_id", "")
        for policy in POLICIES.values():
            try:
                model_id = self.alpha.recommended_model_id(provider, policy.interval)
                if not model_id:
                    continue
                result = self.alpha.predict_ranking(model_id, dataset_id=dataset_id or None)
                self.dispatcher.emit(
                    "alpha.updated",
                    {
                        "model_id": model_id,
                        "policy": policy.name,
                        "provider": provider,
                        "data_kind": result["data_kind"],
                        "dataset_id": dataset_id,
                        "candidates": len(result["candidates"]),
                        "active": sum(1 for c in result["candidates"] if not c["abstain"]),
                        "top": [
                            {
                                "instrument_id": c["instrument_id"],
                                "rank": c["rank"],
                                "net_expected_return": c["net_expected_return"],
                            }
                            for c in result["candidates"][:5]
                        ],
                    },
                )
            except Exception:
                logger.exception("alpha session-closed hook failed (%s)", policy.name)

    def _persist_signals(self, results, policy_name: str) -> None:
        """Batch-persist signals (one DuckDB executemany per event)."""
        if not results:
            return
        self.store.insert_signals(
            [
                {
                    "dataset_id": r.dataset_id,
                    "engine": "strategy",
                    "strategy_id": r.strategy_id,
                    "strategy_version": r.strategy_version,
                    "instrument_id": r.instrument_id,
                    "decision_at": r.evaluated_at,
                    "signal": r.signal,
                    "score": r.score,
                    "rationale": r.rationale,
                    "withheld_reason": r.withheld_reason,
                    "policy": policy_name,
                    "provider": r.provider,
                    "data_kind": r.data_kind,
                    "revision": r.revision,
                    "experiment_id": r.experiment_id,
                }
                for r in results
            ]
        )

    def _persist_signal(self, result, policy_name: str) -> None:
        self._persist_signals([result], policy_name)

    # -- Stage 03 strategy-library context -----------------------------------
    def _capabilities(self, provider_name: str | None) -> frozenset[str]:
        """Supported provider capabilities (capability gating, §6.4).

        ``sector_bars`` / ``order_book`` are data needs no provider
        declares, so strategies requiring them stay WITHHELD with an
        explicit reason until such data exists.
        """
        cache = getattr(self, "_capability_cache", None)
        if cache is None:
            cache = self._capability_cache = {}
        name = provider_name or self.settings_service.active_provider()
        if name not in cache:
            try:
                status = build_provider(name, self.effective_settings()).status()
                cache[name] = frozenset(
                    c["capability"] for c in status["capabilities"] if c["supported"]
                )
            except Exception:
                logger.exception("capability lookup failed for %s", name)
                cache[name] = frozenset()
        return cache[name]

    def _strategy_aux(self, instrument_id, interval, decision, provider) -> dict:
        """Point-in-time auxiliary data for library strategies.

        Benchmark index bars, investor flow, disclosures, and financials
        are read from the store with ``available_ts <= decision`` only.
        Sector bars are not collected by any provider yet, so
        ``sector_bars`` stays None and sector strategies withhold.
        """
        import pandas as pd

        aux: dict = {
            "capabilities": self._capabilities(provider),
            "benchmark_bars": None,
            "sector_bars": None,
            "investor_flow": None,
            "disclosures": None,
            "financials": None,
        }
        try:
            rows = self.store.query_bars(
                """SELECT bar_start, open, high, low, close, volume FROM index_bars
                   WHERE index_code = '0001' AND interval = ?
                     AND available_ts <= ? ORDER BY bar_start""",
                [interval, decision],
            )
            if rows:
                aux["benchmark_bars"] = pd.DataFrame(
                    rows, columns=["bar_start", "open", "high", "low", "close", "volume"]
                )
            flow = self.store.query_bars(
                """SELECT day, investor_class, net_buy_amount FROM investor_flows
                   WHERE instrument_id = ? AND available_ts <= ?
                   ORDER BY day DESC LIMIT 120""",
                [instrument_id, decision],
            )
            if flow:
                aux["investor_flow"] = [
                    {
                        "day": str(r[0]),
                        "investor_class": r[1],
                        "net_buy_amount": float(r[2]) if r[2] is not None else None,
                    }
                    for r in reversed(flow)
                ]
            disc = self.store.query_bars(
                """SELECT receipt_date, report_name, available_ts FROM disclosures
                   WHERE instrument_id = ? AND available_ts <= ?
                   ORDER BY receipt_date DESC LIMIT 50""",
                [instrument_id, decision],
            )
            if disc:
                aux["disclosures"] = [
                    {
                        "receipt_date": str(r[0]),
                        "report_name": r[1],
                        "available_ts": str(r[2]) if r[2] else None,
                    }
                    for r in disc
                ]
            fin = self.store.query_bars(
                """SELECT fiscal_year, report_code, account_id, account_name,
                          amount, period_end, available_ts
                   FROM financial_statements
                   WHERE instrument_id = ? AND available_ts <= ?
                   ORDER BY available_ts DESC LIMIT 200""",
                [instrument_id, decision],
            )
            if fin:
                aux["financials"] = [
                    {
                        "fiscal_year": r[0],
                        "report_code": r[1],
                        "account_id": r[2],
                        "account_name": r[3],
                        "amount": float(r[4]) if r[4] is not None else None,
                        "period_end": str(r[5]),
                        "available_ts": str(r[6]) if r[6] else None,
                    }
                    for r in fin
                ]
        except Exception:
            logger.exception("strategy aux load failed for %s", instrument_id)
        return aux

    # -- job functions ---------------------------------------------------------
    def job_collect(self, job_id, cancel_flag, day: str, provider_name=None) -> dict:
        return self._collect(date.fromisoformat(day), provider_name, cancel_flag, job_id)

    def job_evaluate(
        self,
        job_id,
        cancel_flag,
        strategy_id,
        interval,
        decision_at,
        dataset_id,
        provider_name=None,
        policy_name=None,
    ) -> dict:
        decision = datetime.fromisoformat(decision_at)
        if decision.tzinfo is None:
            decision = decision.replace(tzinfo=UTC)
        policy = (
            get_policy(policy_name)
            if policy_name
            else (POLICIES["swing"] if interval == "1d" else POLICIES["intraday"])
        )
        results = []
        instruments = self.universe(provider_name)
        for idx, instrument in enumerate(instruments):
            if cancel_flag.is_set():
                return {"cancelled": True, "results": results}
            bars = self.data_engine.bars_as_of(
                instrument.instrument_id, interval, decision, provider=provider_name
            )
            result = evaluate_strategy(
                strategy_id,
                bars,
                decision,
                dataset_id,
                instrument.instrument_id,
                policy=policy,
                provider=provider_name or self.settings_service.active_provider(),
                **self._strategy_aux(
                    instrument.instrument_id,
                    interval,
                    decision,
                    provider_name or self.settings_service.active_provider(),
                ),
            )
            results.append(result)
            self._persist_signal(result, policy.name)
            self.dispatcher.emit(
                "feature.updated",
                {
                    "instrument_id": instrument.instrument_id,
                    "decision_at": decision_at,
                    "dataset_id": dataset_id,
                    "policy": policy.name,
                },
            )
            self.dispatcher.emit(
                "strategy.evaluated",
                {
                    "strategy_id": strategy_id,
                    "instrument_id": instrument.instrument_id,
                    "signal": result.signal,
                    "score": round(result.score, 2),
                    "policy": policy.name,
                },
            )
            self.jobs.progress(job_id, int((idx + 1) / max(1, len(instruments)) * 90))
        ranking = self.ranking_engine.rank(results)
        self.dispatcher.emit(
            "ranking.updated",
            {"strategy_id": strategy_id, "policy": policy.name, "top": ranking[:5]},
        )
        return {
            "strategy_id": strategy_id,
            "policy": policy.name,
            "decision_at": decision_at,
            "results": [self._result_dict(r) for r in results],
            "ranking": ranking,
        }

    def job_backtest(
        self,
        job_id,
        cancel_flag,
        strategy_id,
        instrument_id,
        start,
        end,
        fee_rate,
        slippage_bp,
        seed,
        dataset_id,
        initial_capital: float = 10_000_000.0,
        params: dict | None = None,
        policy_name: str = "swing",
    ) -> dict:
        policy = get_policy(policy_name)
        # F01: only the specified fixed dataset is loaded; unknown datasets
        # error out instead of silently scanning all stored bars.
        bars = self.data_engine.dataset_bars(dataset_id, instrument_id, policy.interval, start, end)
        if cancel_flag.is_set():
            return {"cancelled": True}
        if len(bars) < policy.ma_long + 1:
            raise ValueError(
                f"backtest needs at least {policy.ma_long + 1} {policy.interval} bars "
                f"for {instrument_id} in fixed dataset {dataset_id!r} "
                f"({start}..{end}), got {len(bars)}"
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
            initial_capital=initial_capital,
            params=params,
            policy=policy,
            cancel_flag=cancel_flag,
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
            "provider": r.provider,
            "data_kind": r.data_kind,
            "revision": r.revision,
            "experiment_id": r.experiment_id,
            "policy": r.policy,
        }

    def _paper_on_session_closed(self, payload: dict) -> None:
        """Stage 05: fill pending paper orders on the latest bars and,
        for accounts with auto-trade explicitly enabled, create orders
        from the alpha ranking (abstention respected). Failures are
        logged and never break the event pipeline. Paper only — no
        real order API exists."""
        provider = payload.get("provider") or self.settings_service.active_provider()
        try:
            accounts = [a for a in self.paper.list_accounts() if a["provider"] == provider]
        except Exception:
            logger.exception("paper account lookup failed")
            return
        for account in accounts:
            try:
                result = self.paper.process_latest_bars(account["account_id"], "1d")
                if result["fills"]:
                    self.dispatcher.emit(
                        "paper.filled",
                        {
                            "account_id": account["account_id"],
                            "provider": provider,
                            "data_kind": account["data_kind"],
                            "fills": len(result["fills"]),
                        },
                    )
                if account["auto_trade_enabled"] and account["status"] == "active":
                    model_id = self.alpha.recommended_model_id(provider, "1d")
                    if model_id:
                        ranking = self.alpha.predict_ranking(
                            model_id, dataset_id=payload.get("dataset_id") or None
                        )
                        applied = self.paper.apply_alpha_candidates(
                            account["account_id"], ranking["candidates"]
                        )
                        if applied["created"]:
                            self.dispatcher.emit(
                                "paper.orders_created",
                                {
                                    "account_id": account["account_id"],
                                    "provider": provider,
                                    "data_kind": account["data_kind"],
                                    "orders": len(applied["created"]),
                                },
                            )
            except Exception:
                logger.exception("paper session-closed hook failed (%s)", account["account_id"])

    # -- Stage 05 portfolio backtest jobs -------------------------------------
    def _portfolio_inputs(self, instrument_ids, dataset_id, policy, start, end):
        frames = {}
        for iid in instrument_ids:
            bars = self.data_engine.dataset_bars(dataset_id, iid, policy.interval, start, end)
            if len(bars):
                frames[iid] = bars
        if not frames:
            raise ValueError(
                f"no bars in fixed dataset {dataset_id!r} for {instrument_ids} ({start}..{end})"
            )
        actions: dict[str, list[dict]] = {}
        for iid in frames:
            rows = self.store.query_bars(
                """SELECT action_type, effective_date, ratio, cash_amount
                   FROM corporate_actions WHERE instrument_id = ?""",
                [iid],
            )
            if rows:
                actions[iid] = [
                    {
                        "action_type": r[0],
                        "effective_date": str(r[1]),
                        "ratio": float(r[2]) if r[2] is not None else None,
                        "cash_amount": float(r[3]) if r[3] is not None else None,
                    }
                    for r in rows
                ]
        provider = "mock"
        for df in frames.values():
            if "provider" in df.columns and len(df):
                provider = str(df["provider"].iloc[0])
                break
        return frames, actions, provider

    def job_portfolio_backtest(
        self,
        job_id,
        cancel_flag,
        strategy_id,
        instrument_ids,
        start,
        end,
        dataset_id,
        policy_name="swing",
        config_dict=None,
    ) -> dict:
        from .engines import PortfolioConfig
        from .engines.execution import CostModel

        policy = get_policy(policy_name)
        cfg = dict(config_dict or {})
        cost = CostModel.from_dict(cfg.pop("cost", None))
        config = PortfolioConfig(cost=cost, **cfg)
        frames, actions, provider = self._portfolio_inputs(
            instrument_ids, dataset_id, policy, start, end
        )
        if cancel_flag.is_set():
            return {"cancelled": True}
        self.jobs.progress(job_id, 50)
        return self.portfolio_backtest.run(
            strategy_id,
            frames,
            dataset_id,
            provider=provider,
            policy=policy,
            config=config,
            corporate_actions=actions,
            cancel_flag=cancel_flag,
        )

    def job_backtest_compare(
        self,
        job_id,
        cancel_flag,
        strategy_ids,
        instrument_ids,
        start,
        end,
        dataset_id,
        policy_name="swing",
        config_dict=None,
    ) -> dict:
        from .engines import PortfolioConfig
        from .engines.execution import CostModel

        policy = get_policy(policy_name)
        cfg = dict(config_dict or {})
        cost = CostModel.from_dict(cfg.pop("cost", None))
        config = PortfolioConfig(cost=cost, **cfg)
        frames, actions, provider = self._portfolio_inputs(
            instrument_ids, dataset_id, policy, start, end
        )
        if cancel_flag.is_set():
            return {"cancelled": True}
        self.jobs.progress(job_id, 50)
        return self.portfolio_backtest.compare(
            strategy_ids,
            frames,
            dataset_id,
            provider=provider,
            policy=policy,
            config=config,
            corporate_actions=actions,
            cancel_flag=cancel_flag,
        )

    def list_backtest_runs(self, limit: int = 50) -> list[dict]:
        rows = self.store.meta_query(
            """SELECT run_id, strategy_id, strategy_version, dataset_id, seed,
                      created_at, provider, data_kind, revision, experiment_id,
                      policy, kind, result_json
               FROM experiment_runs ORDER BY created_at DESC LIMIT ?""",
            (limit,),
        )
        import json as _json

        out = []
        for r in rows:
            d = dict(r)
            result = _json.loads(d.pop("result_json") or "{}")
            d["final_equity"] = result.get("final_equity")
            d["metrics"] = result.get("metrics") or {
                k: result.get(k)
                for k in (
                    "cumulative_return",
                    "win_rate",
                    "profit_factor",
                    "max_drawdown",
                    "trade_count",
                    "trading_costs",
                )
            }
            d["data_kind"] = d.get("data_kind") or result.get("data_kind", "mock")
            out.append(d)
        return out

    def get_backtest_run(self, run_id: str) -> dict | None:
        rows = self.store.meta_query("SELECT * FROM experiment_runs WHERE run_id = ?", (run_id,))
        if not rows:
            return None
        import json as _json

        d = dict(rows[0])
        result = _json.loads(d.pop("result_json") or "{}")
        d.pop("config_json", None)
        trades = self.store.query_bars(
            """SELECT instrument_id, side, entry_ts, entry_price, exit_ts,
                      exit_price, quantity, fee, slippage, pnl, return_pct,
                      tax, exit_reason, dividend_income
               FROM backtest_trades WHERE run_id = ? ORDER BY trade_id""",
            [run_id],
        )
        equity = self.store.query_bars(
            "SELECT ts, equity, cash, exposure FROM backtest_equity WHERE run_id = ? ORDER BY ts",
            [run_id],
        )
        return {
            **d,
            "result": result,
            "trades": [
                {
                    "instrument_id": t[0],
                    "side": t[1],
                    "entry_ts": str(t[2]),
                    "entry_price": float(t[3]),
                    "exit_ts": str(t[4]),
                    "exit_price": float(t[5]),
                    "quantity": t[6],
                    "fee": float(t[7]),
                    "slippage": float(t[8]),
                    "pnl": float(t[9]),
                    "return_pct": t[10],
                    "tax": float(t[11]) if t[11] is not None else None,
                    "exit_reason": t[12],
                    "dividend_income": float(t[13]) if t[13] is not None else None,
                }
                for t in trades
            ],
            "equity_curve": [
                {
                    "ts": str(e[0]),
                    "equity": float(e[1]),
                    "cash": float(e[2]) if e[2] is not None else None,
                    "exposure": e[3],
                }
                for e in equity
            ],
        }

    # -- Stage 02 data platform jobs ------------------------------------------
    def _provider_and_universe(self, provider_name, instrument_ids=None):
        provider = build_provider(
            provider_name or self.effective_settings().default_provider,
            self.effective_settings(),
        )
        instruments = provider.list_instruments() or self.universe(provider.name)
        if instrument_ids:
            wanted = set(instrument_ids)
            instruments = [i for i in instruments if i.instrument_id in wanted]
        return provider, instruments

    def job_backfill(
        self,
        job_id,
        cancel_flag,
        provider_name,
        start,
        end,
        dataset_id,
        intervals=("1d",),
        instrument_ids=None,
    ) -> dict:
        provider, instruments = self._provider_and_universe(provider_name, instrument_ids)
        return self.collection.backfill(
            provider,
            instruments,
            tuple(intervals),
            date.fromisoformat(start),
            date.fromisoformat(end),
            dataset_id,
            cancel_flag=cancel_flag,
            progress_cb=lambda pct: self.jobs.progress(job_id, pct),
        )

    def job_incremental(
        self, job_id, cancel_flag, provider_name, dataset_id, intervals=("1d",), instrument_ids=None
    ) -> dict:
        provider, instruments = self._provider_and_universe(provider_name, instrument_ids)
        return self.collection.incremental(
            provider,
            instruments,
            tuple(intervals),
            dataset_id,
            cancel_flag=cancel_flag,
            progress_cb=lambda pct: self.jobs.progress(job_id, pct),
        )

    def job_collect_master(self, job_id, cancel_flag, provider_name, dataset_id) -> dict:
        provider = build_provider(
            provider_name or self.effective_settings().default_provider,
            self.effective_settings(),
        )
        return self.collection.collect_master(provider, dataset_id)

    def job_collect_aux(
        self, job_id, cancel_flag, provider_name, start, end, dataset_id, instrument_ids=None
    ) -> dict:
        provider, instruments = self._provider_and_universe(provider_name, instrument_ids)
        return self.collection.collect_aux(
            provider,
            instruments,
            dataset_id,
            date.fromisoformat(start),
            date.fromisoformat(end),
        )

    def job_retention(self, job_id, cancel_flag, dry_run=False) -> dict:
        return self.collection.apply_retention(self.settings, dry_run=dry_run)

    def job_snapshot(self, job_id, cancel_flag, dataset_id, provider_name=None) -> dict:
        provider_name = provider_name or self.settings_service.active_provider()
        sql = (
            "SELECT * FROM price_bars WHERE provider = "
            f"'{provider_name}' ORDER BY instrument_id, interval, bar_start, revision"
        )
        return self.data_engine.snapshot_dataset(
            dataset_id,
            "mock" if provider_name == "mock" else "live",
            sql,
            CODE_VERSION,
            self.settings.mock_seed,
            provider=provider_name,
        )

    def job_alpha_train(
        self,
        job_id,
        cancel_flag,
        provider_name="mock",
        interval="1d",
        horizon=5,
        target_pct=0.03,
        stop_pct=0.02,
        strategy_id=None,
        dataset_id=None,
    ) -> dict:
        if cancel_flag.is_set():
            return {"cancelled": True}
        return self.alpha.train(
            provider=provider_name or self.settings_service.active_provider(),
            interval=interval,
            horizon=horizon,
            target_pct=target_pct,
            stop_pct=stop_pct,
            strategy_id=strategy_id,
            dataset_id=dataset_id,
            progress=lambda pct: self.jobs.progress(job_id, pct),
        )

    # -- read helpers ------------------------------------------------------------
    def provider_status(self) -> list[dict]:
        """Configuration-state status only — NEVER a network probe.

        External auth calls happen solely via the explicit Settings
        connection test (Stage 06); health polling must not issue
        tokens. Mock health is local and safe to include.
        """
        out = []
        for name in ("mock", "kis", "kiwoom", "krx", "dart"):
            view = self.settings_service.provider_view(name)
            provider = build_provider(name, self.effective_settings())
            status = provider.status()
            status["enabled"] = view["enabled"]
            status["health"] = view["health"]
            out.append(status)
        return out

    def strategies(self) -> list[dict]:
        from .engines.strategy_library import catalog

        legacy = [
            {
                "strategy_id": s.strategy_id,
                "version": s.version,
                "name": "Momentum" if s.strategy_id == "momentum" else "Mean Reversion",
                "params": s.default_params,
                "policies": [p.name for p in POLICIES.values()],
                "policy": "both",
                "profitability_status": "UNVERIFIED (mock data only)",
            }
            for s in STRATEGIES.values()
        ]
        return [*legacy, *catalog()]
