"""Feature Engine (TASK-03/04) — point-in-time features from closed bars.

Features are computed only from bars whose ``available_ts`` is at or
before the decision time. A bar's close is never used for a decision on
the same bar: features for decision time ``t`` use bars with
``bar_start + interval <= t`` (i.e. fully closed bars).
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd


class InsufficientData(Exception):
    """Not enough closed bars to compute the requested features."""


SPEC_VERSION = "features-1.0.0"


def compute_features(
    bars: pd.DataFrame, decision_at, ma_short: int = 20, ma_long: int = 60
) -> dict:
    """Compute features from a chronological bar frame (oldest first).

    ``bars`` must already be point-in-time filtered (only closed bars with
    ``available_ts <= decision_at``). Returns a dict of feature values.
    """
    if bars is None or len(bars) < ma_long:
        raise InsufficientData(
            f"need at least {ma_long} closed bars, got {0 if bars is None else len(bars)}"
        )
    close = pd.to_numeric(bars["close"], errors="coerce").astype(float)
    volume = pd.to_numeric(bars["volume"], errors="coerce").astype(float)

    std_window = min(20, ma_long)
    ma_s = close.rolling(ma_short).mean()
    ma_l = close.rolling(ma_long).mean()
    ret_1 = close.pct_change(1)
    ret_5 = close.pct_change(min(5, ma_long - 1))
    ret_20 = close.pct_change(min(20, ma_long - 1))
    std20 = close.rolling(std_window).std()
    vol_ma20 = volume.rolling(std_window).mean()

    i = len(close) - 1
    if np.isnan(ma_l.iloc[i]) or np.isnan(std20.iloc[i]) or std20.iloc[i] == 0:
        raise InsufficientData("feature window contains NaN or zero stddev")

    ma_dev = (close.iloc[i] - ma_l.iloc[i]) / ma_l.iloc[i]
    z = (close.iloc[i] - ma_l.iloc[i]) / std20.iloc[i]
    vol_chg = (volume.iloc[i] - vol_ma20.iloc[i]) / vol_ma20.iloc[i] if vol_ma20.iloc[i] else 0.0
    trend = 1 if ma_s.iloc[i] > ma_l.iloc[i] else (-1 if ma_s.iloc[i] < ma_l.iloc[i] else 0)

    return {
        "close": float(close.iloc[i]),
        "ma_short": float(ma_s.iloc[i]),
        "ma_long": float(ma_l.iloc[i]),
        "ma_deviation": float(ma_dev),
        "z_score": float(z),
        "stddev20": float(std20.iloc[i]),
        "return_1": float(ret_1.iloc[i]) if not np.isnan(ret_1.iloc[i]) else 0.0,
        "return_5": float(ret_5.iloc[i]) if not np.isnan(ret_5.iloc[i]) else 0.0,
        "return_20": float(ret_20.iloc[i]) if not np.isnan(ret_20.iloc[i]) else 0.0,
        "volume_change": float(vol_chg),
        "trend": int(trend),
        "bars_used": len(bars),
        "decision_at": str(decision_at),
        "spec_version": SPEC_VERSION,
    }


class FeatureEngine:
    """Computes and stores features for one instrument at one decision time."""

    def __init__(self, store, data_engine) -> None:
        self.store = store
        self.data_engine = data_engine

    def features_as_of(
        self,
        instrument_id: str,
        interval: str,
        decision_at,
        dataset_id: str,
        ma_short: int = 20,
        ma_long: int = 60,
        provider: str | None = None,
        scope_dataset_id: str | None = None,
        engine: str = "feature",
    ) -> dict:
        bars = self.data_engine.bars_as_of(
            instrument_id,
            interval,
            decision_at,
            provider=provider,
            dataset_id=scope_dataset_id,
        )
        feats = compute_features(bars, decision_at, ma_short, ma_long)
        input_available = bars["available_ts"].max()
        self.store.execute_duck(
            """INSERT OR REPLACE INTO features
               (dataset_id, engine, instrument_id, decision_at, spec_version,
                feature_json, input_available_ts)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                dataset_id,
                engine,
                instrument_id,
                decision_at,
                SPEC_VERSION,
                json.dumps(feats, ensure_ascii=False),
                input_available,
            ],
        )
        return feats
