"""Alpha service layer (Stage 04) — store integration for the Alpha
Engine: dataset assembly, model registry, prediction persistence.

Point-in-time discipline for training data: each bar contributes its
**first-print** revision (the revision with the earliest
``available_ts`` for that bar). Later revisions are never used for
features or labels, so revision information published after a
decision cannot leak into training. The maximum revision actually
used is recorded on the model and on every prediction.

Survivorship: the training universe is every instrument with stored
bars for the provider/interval, including delisted instruments when
their bars exist. Universe composition (listed vs delisted counts)
is recorded in the training result; where the mock universe contains
no delisted names that limit is stated, not hidden.

Mock/Live isolation: a model trained on mock data only ever predicts
on mock data (provider + data_kind match enforced); predictions carry
dataset/provider/data-kind/revision/experiment/strategy-version/
model-version identity.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime

import pandas as pd

from .alpha import (
    ALPHA_ENGINE_VERSION,
    AlphaConfig,
    AlphaPredictor,
    LabelSpec,
    assemble_dataset,
    build_features,
    rank_candidates,
    train_and_evaluate,
    walk_forward_evaluate,
)

logger = logging.getLogger(__name__)

_INTERVAL_PERIODS_PER_YEAR = {"1d": 252, "1w": 52, "5m": 252 * 78, "1m": 252 * 390}


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


class AlphaService:
    def __init__(self, store) -> None:
        self.store = store

    # -- dataset assembly ---------------------------------------------------
    def _first_print_bars(
        self, provider: str, interval: str, instrument_id: str | None = None
    ) -> pd.DataFrame:
        sql = """SELECT * FROM (
                   SELECT *, ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, bar_start
                       ORDER BY available_ts ASC, revision ASC) AS _rn
                   FROM price_bars
                   WHERE provider = ? AND interval = ?
                     AND available_ts IS NOT NULL"""
        params: list = [provider, interval]
        if instrument_id:
            sql += " AND instrument_id = ?"
            params.append(instrument_id)
        sql += ") WHERE _rn = 1 ORDER BY instrument_id, bar_start"
        return self.store.query_bars_df(sql, params)

    def _strategy_score_features(
        self, provider: str, strategy_id: str, bars_by_instrument: dict
    ) -> tuple[dict[str, pd.DataFrame], float]:
        """Latest strategy score known at each bar (PIT join on signals).

        Returns per-instrument extra-feature frames and coverage
        fraction; caller drops the feature below 80% coverage.
        """
        rows = self.store.query_bars(
            """SELECT instrument_id, decision_at, score FROM signals
               WHERE strategy_id = ? AND provider = ? AND signal != 'WITHHELD'
               ORDER BY instrument_id, decision_at""",
            [strategy_id, provider],
        )
        signals = pd.DataFrame(rows, columns=["instrument_id", "decision_at", "score"])
        extra: dict[str, pd.DataFrame] = {}
        covered = total = 0
        for instrument_id, bars in bars_by_instrument.items():
            frame = pd.DataFrame({"strategy_score": [None] * len(bars)}, dtype=float)
            sub = signals[signals["instrument_id"] == instrument_id] if len(signals) else signals
            if len(sub):
                left = pd.DataFrame(
                    {
                        "bar_start": pd.to_datetime(bars["bar_start"], utc=True).astype(
                            "datetime64[ns, UTC]"
                        )
                    }
                ).sort_values("bar_start")
                right = pd.DataFrame(
                    {
                        "decision_at": pd.to_datetime(sub["decision_at"], utc=True).astype(
                            "datetime64[ns, UTC]"
                        ),
                        "score": sub["score"].astype(float),
                    }
                ).sort_values("decision_at")
                merged = pd.merge_asof(
                    left,
                    right,
                    left_on="bar_start",
                    right_on="decision_at",
                    direction="backward",
                )
                frame["strategy_score"] = merged["score"].to_numpy() / 100.0
            extra[instrument_id] = frame
            covered += int(frame["strategy_score"].notna().sum())
            total += len(bars)
        return extra, (covered / total if total else 0.0)

    def build_training_dataset(
        self,
        provider: str,
        interval: str,
        label_spec: LabelSpec,
        strategy_id: str | None = None,
    ) -> tuple[object, dict]:
        bars = self._first_print_bars(provider, interval)
        if len(bars) == 0:
            raise ValueError(f"no stored {interval} bars for provider {provider!r}")
        bars_by_instrument = {
            str(iid): group.reset_index(drop=True) for iid, group in bars.groupby("instrument_id")
        }
        extra = None
        strategy_feature = {"strategy_id": strategy_id, "included": False, "coverage": None}
        if strategy_id:
            extra, coverage = self._strategy_score_features(
                provider, strategy_id, bars_by_instrument
            )
            strategy_feature["coverage"] = coverage
            if coverage >= 0.8:
                strategy_feature["included"] = True
            else:
                extra = None
                strategy_feature["reason"] = "signal coverage below 80%; feature dropped"
        dataset = assemble_dataset(
            bars_by_instrument,
            label_spec,
            periods_per_year=_INTERVAL_PERIODS_PER_YEAR.get(interval, 252),
            extra_features=extra,
        )
        master = {r["instrument_id"]: r for r in self.store.list_instruments()}
        delisted = [iid for iid in bars_by_instrument if master.get(iid, {}).get("delisted_date")]
        provenance = {
            "provider": provider,
            "data_kind": "mock" if provider == "mock" else "live",
            "interval": interval,
            "instruments": len(bars_by_instrument),
            "delisted_instruments_included": delisted,
            "survivorship_note": (
                "universe = all instruments with stored bars incl. delisted; "
                + (
                    "no delisted instruments exist in this universe, so "
                    "survivorship bias cannot be measured on it"
                    if not delisted
                    else f"{len(delisted)} delisted instruments included"
                )
            ),
            "revision_policy": "first-print revision per bar (PIT); later revisions excluded",
            "revision_max_used": int(bars["revision"].max()),
            "dataset_ids_in_scope": sorted({str(d) for d in bars["dataset_id"].unique()})[:20],
            "strategy_feature": strategy_feature,
            "samples": len(dataset),
            "dropped": dataset.dropped,
        }
        return dataset, provenance

    # -- training + registry --------------------------------------------------
    def train(
        self,
        provider: str = "mock",
        interval: str = "1d",
        horizon: int = 5,
        target_pct: float = 0.03,
        stop_pct: float = 0.02,
        strategy_id: str | None = None,
        dataset_id: str | None = None,
        config: AlphaConfig | None = None,
        progress=None,
    ) -> dict:
        config = config or AlphaConfig()
        label_spec = LabelSpec(horizon=horizon, target_pct=target_pct, stop_pct=stop_pct)
        dataset, provenance = self.build_training_dataset(
            provider, interval, label_spec, strategy_id=strategy_id
        )
        if progress:
            progress(20)
        evaluation = train_and_evaluate(dataset, config=config)
        if progress:
            progress(70)
        try:
            walk_forward = walk_forward_evaluate(
                dataset,
                config=config,
                algorithm=evaluation["recommended_algorithm"] or "logistic_regression",
            )
        except ValueError as exc:
            walk_forward = {"status": "not_run", "reason": str(exc)}
        if progress:
            progress(90)
        experiment_id = hashlib.sha256(
            json.dumps(
                {
                    "provider": provider,
                    "interval": interval,
                    "label": label_spec.to_dict(),
                    "strategy_id": strategy_id,
                    "config": config.to_dict(),
                    "samples": len(dataset),
                    "revision_max": provenance["revision_max_used"],
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()[:16]
        train_dataset_id = dataset_id or f"alpha-train-{provider}-{interval}-{experiment_id}"
        registered = []
        for algorithm, result in evaluation["models"].items():
            version = self._next_version(algorithm, interval, strategy_id)
            model_id = f"alpha-{algorithm}-{interval}-v{version}"
            metrics = {
                **result["metrics"],
                "split": evaluation["split"],
                "feature_selection": evaluation["feature_selection"],
                "walk_forward": walk_forward
                if algorithm == evaluation["recommended_algorithm"]
                else None,
                "provenance": provenance,
                "predictive_power": "UNVERIFIED (mock)" if provider == "mock" else "UNVERIFIED",
            }
            self.store.meta_execute(
                """INSERT OR REPLACE INTO alpha_models
                   (model_id, algorithm, model_version, status, interval, strategy_id,
                    dataset_id, provider, data_kind, revision_max, experiment_id,
                    label_spec_json, config_json, selected_features_json,
                    metrics_json, artifact_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    model_id,
                    algorithm,
                    f"{ALPHA_ENGINE_VERSION}+{version}",
                    "recommended"
                    if algorithm == evaluation["recommended_algorithm"]
                    else "candidate",
                    interval,
                    strategy_id or "",
                    train_dataset_id,
                    provider,
                    provenance["data_kind"],
                    provenance["revision_max_used"],
                    experiment_id,
                    json.dumps(label_spec.to_dict()),
                    json.dumps(config.to_dict()),
                    json.dumps(result["artifact"]["selected_features"]),
                    json.dumps(metrics, default=str),
                    json.dumps(result["artifact"]),
                    _utcnow(),
                ),
            )
            registered.append(
                {
                    "model_id": model_id,
                    "algorithm": algorithm,
                    "model_version": f"{ALPHA_ENGINE_VERSION}+{version}",
                    "status": "recommended"
                    if algorithm == evaluation["recommended_algorithm"]
                    else "candidate",
                    "holdout_brier": result["metrics"].get("brier"),
                    "holdout_auc": result["metrics"].get("auc_score"),
                    "coverage": result["metrics"].get("coverage"),
                }
            )
        return {
            "experiment_id": experiment_id,
            "dataset_id": train_dataset_id,
            "provider": provider,
            "data_kind": provenance["data_kind"],
            "interval": interval,
            "strategy_id": strategy_id,
            "label_spec": label_spec.to_dict(),
            "provenance": provenance,
            "split": evaluation["split"],
            "feature_selection": evaluation["feature_selection"],
            "calibration_available": evaluation["calibration_available"],
            "recommended_algorithm": evaluation["recommended_algorithm"],
            "selection_note": evaluation["selection_note"],
            "walk_forward": walk_forward,
            "models": registered,
            "predictive_power": "UNVERIFIED",
        }

    def _next_version(self, algorithm: str, interval: str, strategy_id: str | None) -> int:
        rows = self.store.meta_query(
            "SELECT COUNT(*) FROM alpha_models WHERE algorithm = ? AND interval = ? "
            "AND strategy_id = ?",
            (algorithm, interval, strategy_id or ""),
        )
        return int(rows[0][0]) + 1

    def list_models(self) -> list[dict]:
        rows = self.store.meta_query(
            """SELECT model_id, algorithm, model_version, status, interval,
                      strategy_id, dataset_id, provider, data_kind, revision_max,
                      experiment_id, label_spec_json, selected_features_json,
                      metrics_json, created_at
               FROM alpha_models ORDER BY created_at DESC, model_id"""
        )
        out = []
        for r in rows:
            metrics = json.loads(r[13])
            out.append(
                {
                    "model_id": r[0],
                    "algorithm": r[1],
                    "model_version": r[2],
                    "status": r[3],
                    "interval": r[4],
                    "strategy_id": r[5] or None,
                    "dataset_id": r[6],
                    "provider": r[7],
                    "data_kind": r[8],
                    "revision_max": r[9],
                    "experiment_id": r[10],
                    "label_spec": json.loads(r[11]),
                    "selected_features": json.loads(r[12]),
                    "holdout": {
                        k: metrics.get(k)
                        for k in (
                            "n",
                            "base_rate",
                            "auc_score",
                            "brier",
                            "log_loss",
                            "ece",
                            "coverage",
                            "abstention_rate",
                            "calibrated",
                            "deterministic_refit",
                            "fit_seconds",
                            "inference_seconds_per_1000",
                        )
                    },
                    "predictive_power": metrics.get("predictive_power", "UNVERIFIED"),
                    "created_at": r[14],
                }
            )
        return out

    def get_model(self, model_id: str) -> dict | None:
        rows = self.store.meta_query("SELECT * FROM alpha_models WHERE model_id = ?", (model_id,))
        if not rows:
            return None
        cols = [
            d[0] for d in self.store.meta.execute("SELECT * FROM alpha_models LIMIT 0").description
        ]
        row = dict(zip(cols, rows[0], strict=True))
        artifact = json.loads(row.pop("artifact_json"))
        return {
            **row,
            "label_spec": json.loads(row.pop("label_spec_json")),
            "config": json.loads(row.pop("config_json")),
            "selected_features": json.loads(row.pop("selected_features_json")),
            "metrics": json.loads(row.pop("metrics_json")),
            "artifact_summary": {
                "engine_version": artifact.get("engine_version"),
                "calibration_method": (artifact.get("calibrator") or {}).get("method"),
                "has_target_calibrator": artifact.get("target_calibrator") is not None,
                "has_conditional_stats": artifact.get("conditional_stats") is not None,
            },
        }

    def _load_predictor(self, model_id: str) -> tuple[AlphaPredictor, dict]:
        rows = self.store.meta_query(
            """SELECT model_id, algorithm, model_version, interval, strategy_id,
                      dataset_id, provider, data_kind, revision_max, experiment_id,
                      artifact_json FROM alpha_models WHERE model_id = ?""",
            (model_id,),
        )
        if not rows:
            raise ValueError(f"unknown alpha model: {model_id}")
        r = rows[0]
        meta = {
            "model_id": r[0],
            "algorithm": r[1],
            "model_version": r[2],
            "interval": r[3],
            "strategy_id": r[4] or None,
            "dataset_id": r[5],
            "provider": r[6],
            "data_kind": r[7],
            "revision_max": r[8],
            "experiment_id": r[9],
        }
        return AlphaPredictor(json.loads(r[10])), meta

    def recommended_model_id(self, provider: str, interval: str) -> str | None:
        rows = self.store.meta_query(
            """SELECT model_id FROM alpha_models
               WHERE provider = ? AND interval = ? AND status = 'recommended'
               ORDER BY created_at DESC LIMIT 1""",
            (provider, interval),
        )
        return rows[0][0] if rows else None

    # -- prediction / ranking ---------------------------------------------------
    def predict_ranking(
        self,
        model_id: str,
        strategy_id: str | None = None,
        dataset_id: str | None = None,
        persist: bool = True,
    ) -> dict:
        """Alpha candidates for instruments with the latest strategy signals.

        Features are computed from first-print bars up to each
        instrument's latest bar; the decision time is that bar's
        ``available_ts``. A mock-trained model refuses live scope and
        vice versa (provider match enforced by construction: bars and
        signals are read for the model's own provider only).
        """
        predictor, meta = self._load_predictor(model_id)
        provider, interval = meta["provider"], meta["interval"]
        strategy_id = strategy_id or meta["strategy_id"] or "momentum"
        signal_rows = self.store.query_bars(
            """SELECT instrument_id, strategy_version, signal, score, decision_at,
                      dataset_id, revision, experiment_id
               FROM signals
               WHERE strategy_id = ? AND provider = ? AND signal != 'WITHHELD'
                 AND decision_at = (
                   SELECT MAX(decision_at) FROM signals
                   WHERE strategy_id = ? AND provider = ?)
               ORDER BY score DESC""",
            [strategy_id, provider, strategy_id, provider],
        )
        candidates = []
        feature_rows = []
        contexts = []
        for row in signal_rows:
            instrument_id = row[0]
            bars = self._first_print_bars(provider, interval, instrument_id)
            if len(bars) == 0:
                continue
            feats = build_features(
                bars, periods_per_year=_INTERVAL_PERIODS_PER_YEAR.get(interval, 252)
            )
            latest = feats.iloc[-1].to_dict()
            if "strategy_score" in predictor.selected_features:
                latest["strategy_score"] = float(row[3]) / 100.0
            feature_rows.append({k: (None if pd.isna(v) else float(v)) for k, v in latest.items()})
            contexts.append(
                {
                    "instrument_id": instrument_id,
                    "strategy_id": strategy_id,
                    "strategy_version": row[1],
                    "strategy_signal": row[2],
                    "strategy_score": float(row[3]),
                    "decision_at": bars["available_ts"].iloc[-1],
                    "signal_dataset_id": row[5],
                    "signal_revision": int(row[6] or 0),
                    "signal_experiment_id": row[7],
                    "bar_revision_max": int(bars["revision"].max()),
                }
            )
        evaluated = predictor.predict_candidates(feature_rows) if feature_rows else []
        for ctx, cand in zip(contexts, evaluated, strict=True):
            candidates.append({**ctx, **cand})
        ranked = rank_candidates(candidates)
        if persist and ranked:
            self._persist_predictions(meta, ranked, dataset_id)
        return {
            "model_id": meta["model_id"],
            "model_version": meta["model_version"],
            "algorithm": meta["algorithm"],
            "provider": provider,
            "data_kind": meta["data_kind"],
            "interval": interval,
            "strategy_id": strategy_id,
            "dataset_id": dataset_id or meta["dataset_id"],
            "experiment_id": meta["experiment_id"],
            "predictive_power": "UNVERIFIED",
            "note": (
                "score is a ranking signal; profit_probability exists only "
                "from calibration on held-out data; abstained candidates "
                "are no-trade judgments with named reasons"
            ),
            "candidates": [{**c, "decision_at": str(c["decision_at"])} for c in ranked],
        }

    def _persist_predictions(self, meta: dict, ranked: list[dict], dataset_id) -> None:
        rows = []
        for c in ranked:
            rows.append(
                [
                    meta["model_id"],
                    meta["model_version"],
                    meta["algorithm"],
                    c["instrument_id"],
                    c["decision_at"],
                    meta["interval"],
                    c["strategy_id"],
                    c["strategy_version"],
                    dataset_id or meta["dataset_id"],
                    meta["provider"],
                    meta["data_kind"],
                    max(meta["revision_max"] or 0, c["bar_revision_max"]),
                    meta["experiment_id"],
                    c["score"],
                    c["profit_probability"],
                    c["target_hit_probability"],
                    c["expected_avg_profit"],
                    c["expected_avg_loss"],
                    c["gross_expected_return"],
                    c["trading_cost"],
                    c["net_expected_return"],
                    c["risk_std"],
                    c["risk_downside_q10"],
                    c["bin_support"],
                    bool(c["abstain"]),
                    c["abstain_reason"],
                    c["rank"],
                ]
            )
        self.store.executemany_duck(
            """INSERT OR REPLACE INTO alpha_predictions VALUES
               (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
