"""Alpha Engine (WO-MSP-0002 Stage 04, B0.4) — probability estimation,
calibration, expected return / risk, ranking, and abstention.

Contract discipline (master order §6.5, VALIDATION_POLICY.md):

* A raw model **score** is never a probability. ``profit_probability``
  and ``target_hit_probability`` exist only after a calibrator fitted
  on a held-out calibration split maps scores to frequencies; without
  calibration evidence they are ``None`` and every candidate abstains.
* Signal score, profit probability, target-hit probability, expected
  average profit, expected average loss, trading cost, and net
  expected return are separate fields, never conflated.
* Validation is chronological: train / calibration / holdout split by
  decision time with purging (train samples whose label window reaches
  into the next split are removed) and an embargo gap. Walk-forward
  folds repeat the same discipline. Features are point-in-time
  (bar ``i`` features use bars ``<= i`` only); labels use future bars
  and never enter features.
* Baselines are simple and verifiable, implemented in numpy (no
  sklearn in this environment, no DL/GPU): empirical frequency
  (constant base rate — the null model), logistic regression
  (Statistical Engine IRLS), CART decision tree, gradient boosting
  (log-loss). All deterministic under a fixed seed.
* Mock data verifies algorithm function and numerical correctness
  only. Real-market predictive power is UNVERIFIED until Live
  Integration; metrics computed on mock data are labelled as such by
  the caller via data-kind identity on every output.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

ALPHA_ENGINE_VERSION = "alpha-1.0.0"

# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LabelSpec:
    """Forward-looking label definition over ``horizon`` bars.

    ``profit_label``: forward close-to-close return > 0.
    ``target_hit``: triple-barrier — high reaches ``+target_pct``
    before low reaches ``-stop_pct`` within the horizon. If both
    barriers are touched in the same bar the outcome is counted as
    stop-first (conservative; intrabar order is unknowable from bars).
    """

    horizon: int = 5
    target_pct: float = 0.03
    stop_pct: float = 0.02

    def to_dict(self) -> dict:
        return {
            "horizon": self.horizon,
            "target_pct": self.target_pct,
            "stop_pct": self.stop_pct,
        }


def make_labels(
    close: np.ndarray, high: np.ndarray, low: np.ndarray, spec: LabelSpec
) -> pd.DataFrame:
    """Labels per bar index; NaN where the future window is incomplete.

    Row ``i`` is decided at bar ``i`` close and labelled from bars
    ``i+1 .. i+horizon``. ``label_end_idx = i + horizon`` (purge key).
    """
    close = np.asarray(close, dtype=float)
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    n = len(close)
    h = spec.horizon
    fwd = np.full(n, np.nan)
    profit = np.full(n, np.nan)
    target = np.full(n, np.nan)
    if n > h:
        entry = close[: n - h]
        exit_close = close[h:]
        valid = np.isfinite(entry) & np.isfinite(exit_close) & (entry > 0)
        returns = np.where(valid, exit_close / np.where(valid, entry, 1.0) - 1.0, np.nan)
        fwd[: n - h] = returns
        profit[: n - h] = np.where(valid, (returns > 0).astype(float), np.nan)
        for i in range(n - h):
            if not valid[i]:
                continue
            up = entry[i] * (1.0 + spec.target_pct)
            down = entry[i] * (1.0 - spec.stop_pct)
            outcome = 0.0
            for j in range(i + 1, i + h + 1):
                hit_stop = np.isfinite(low[j]) and low[j] <= down
                hit_target = np.isfinite(high[j]) and high[j] >= up
                if hit_stop:  # same-bar both => conservative stop-first
                    outcome = 0.0
                    break
                if hit_target:
                    outcome = 1.0
                    break
            target[i] = outcome
    return pd.DataFrame(
        {
            "fwd_return": fwd,
            "profit_label": profit,
            "target_hit": target,
            "label_end_idx": np.arange(n) + h,
        }
    )


# ---------------------------------------------------------------------------
# Feature matrix (point-in-time)
# ---------------------------------------------------------------------------

#: Alpha feature definitions. Every feature at bar i uses bars <= i.
#: Price-level indicators are normalised by close so instruments with
#: different price scales share one model.
FEATURE_DEFINITIONS: dict[str, str] = {
    "ret_1": "close pct change, 1 bar",
    "ret_5": "close pct change, 5 bars",
    "ret_20": "close pct change, 20 bars",
    "ma_dev_20": "close / SMA20 - 1",
    "ma_dev_60": "close / SMA60 - 1",
    "ma_cross": "SMA5 / SMA20 - 1",
    "rsi_14": "RSI(14) Wilder, /100",
    "macd_hist_norm": "MACD histogram / close",
    "bb_percent_b": "Bollinger %B (20, 2)",
    "bb_width": "Bollinger width (20, 2)",
    "atr_norm": "ATR(14) / close",
    "adx_14": "ADX(14), /100",
    "roc_10": "ROC(10) as fraction",
    "zscore_20": "z-score of close vs SMA20 (20-bar std)",
    "relative_volume_20": "volume / mean prior 20 volumes (excl. current)",
    "volatility_20": "annualised log-return volatility (20)",
    "drawdown_current": "close / trailing-60 max close - 1 (<= 0)",
    "range_position_20": "(close - rolling low 20) / (rolling high 20 - low 20)",
    "trend": "1 if SMA20 > SMA60, -1 if below, else 0",
    "regime_bull": "1 if PIT regime at bar is bull",
    "regime_bear": "1 if PIT regime at bar is bear",
    "regime_high_vol": "1 if PIT regime at bar is high_volatility",
}


def build_features(bars: pd.DataFrame, periods_per_year: float = 252) -> pd.DataFrame:
    """PIT alpha features per bar (NaN during warm-up, never filled).

    ``bars`` is one instrument's chronological OHLCV frame. Indicators
    come from the Stage 03 Feature Engine (causal rolling only);
    regime labels from the Stage 03 Regime Engine series (PIT-proven).
    """
    from .indicators import indicator_frame
    from .regime import classify_regime_series

    n = len(bars)
    close = pd.to_numeric(bars["close"], errors="coerce").astype(float).reset_index(drop=True)
    ind = indicator_frame(bars, periods_per_year=periods_per_year).reset_index(drop=True)
    out = pd.DataFrame(index=range(n))
    out["ret_1"] = close.pct_change(1)
    out["ret_5"] = close.pct_change(5)
    out["ret_20"] = close.pct_change(20)
    out["ma_dev_20"] = close / ind["sma_20"] - 1.0
    out["ma_dev_60"] = close / ind["sma_60"] - 1.0
    out["ma_cross"] = ind["sma_5"] / ind["sma_20"] - 1.0
    out["rsi_14"] = ind["rsi_14"] / 100.0
    out["macd_hist_norm"] = ind["macd_hist"] / close
    out["bb_percent_b"] = ind["bb_percent_b"]
    out["bb_width"] = ind["bb_width"]
    out["atr_norm"] = ind["atr_14"] / close
    out["adx_14"] = ind["adx_14"] / 100.0
    out["roc_10"] = ind["roc_10"] / 100.0
    out["zscore_20"] = ind["zscore_20"]
    out["relative_volume_20"] = ind["relative_volume_20"]
    out["volatility_20"] = ind["volatility_20"]
    out["drawdown_current"] = ind["drawdown_current"]
    span = ind["rolling_high_20"] - ind["rolling_low_20"]
    out["range_position_20"] = np.where(span > 0, (close - ind["rolling_low_20"]) / span, np.nan)
    out["trend"] = np.sign(ind["sma_20"] - ind["sma_60"])
    try:
        regimes = list(classify_regime_series(bars)["regime"])
    except Exception:  # noqa: BLE001 - regime unavailable => NaN features
        regimes = ["unknown"] * n
    regimes = list(regimes) + ["unknown"] * max(0, n - len(regimes))
    out["regime_bull"] = [1.0 if r == "bull" else 0.0 for r in regimes[:n]]
    out["regime_bear"] = [1.0 if r == "bear" else 0.0 for r in regimes[:n]]
    out["regime_high_vol"] = [1.0 if r == "high_volatility" else 0.0 for r in regimes[:n]]
    return out[list(FEATURE_DEFINITIONS)].replace([np.inf, -np.inf], np.nan)


@dataclass
class AlphaDataset:
    """Panel of labelled samples sorted by decision time."""

    X: np.ndarray  # (n, p) features, finite rows only
    feature_names: list[str]
    y_profit: np.ndarray
    y_target: np.ndarray
    fwd_return: np.ndarray
    decision_ts: np.ndarray  # datetime64[ns] UTC, decision (bar close) time
    label_end_ts: np.ndarray  # datetime64[ns], end of label window
    instrument_id: list[str]
    label_spec: LabelSpec
    dropped: dict = field(default_factory=dict)  # warm-up / unlabelled counts

    def __len__(self) -> int:
        return int(self.X.shape[0])


def assemble_dataset(
    bars_by_instrument: dict[str, pd.DataFrame],
    label_spec: LabelSpec,
    periods_per_year: float = 252,
    extra_features: dict[str, pd.DataFrame] | None = None,
) -> AlphaDataset:
    """Build the labelled panel from per-instrument chronological bars.

    ``extra_features[instrument]`` is an optional per-bar frame aligned
    by row position (e.g. strategy scores known at each bar); its
    columns join the feature set. Rows with any NaN feature or label
    are dropped and counted — never imputed or forward-filled.
    Instruments with no usable rows contribute nothing (delisted
    instruments are included whenever their bars exist; the caller
    records universe composition for survivorship accounting).
    """
    frames: list[pd.DataFrame] = []
    dropped = {"warmup_or_nan_feature": 0, "unlabelled_tail": 0, "instruments_empty": 0}
    for instrument_id, bars in sorted(bars_by_instrument.items()):
        if bars is None or len(bars) == 0:
            dropped["instruments_empty"] += 1
            continue
        bars = bars.reset_index(drop=True)
        feats = build_features(bars, periods_per_year=periods_per_year)
        if extra_features and instrument_id in extra_features:
            extra = extra_features[instrument_id].reset_index(drop=True)
            for col in extra.columns:
                feats[col] = extra[col]
        labels = make_labels(
            pd.to_numeric(bars["close"], errors="coerce").to_numpy(dtype=float),
            pd.to_numeric(bars["high"], errors="coerce").to_numpy(dtype=float),
            pd.to_numeric(bars["low"], errors="coerce").to_numpy(dtype=float),
            label_spec,
        )
        bar_start = pd.to_datetime(bars["bar_start"], utc=True).astype("datetime64[ns, UTC]")
        frame = feats.copy()
        frame["y_profit"] = labels["profit_label"].to_numpy()
        frame["y_target"] = labels["target_hit"].to_numpy()
        frame["fwd_return"] = labels["fwd_return"].to_numpy()
        frame["decision_ts"] = bar_start.to_numpy()
        end_idx = np.minimum(labels["label_end_idx"].to_numpy(), len(bars) - 1)
        frame["label_end_ts"] = bar_start.iloc[end_idx].to_numpy()
        frame["instrument_id"] = instrument_id
        labelled = frame["y_profit"].notna() & frame["fwd_return"].notna()
        dropped["unlabelled_tail"] += int((~labelled).sum())
        frame = frame[labelled]
        feature_cols = [c for c in frame.columns if c not in _NON_FEATURE_COLS]
        complete = frame[feature_cols].notna().all(axis=1)
        dropped["warmup_or_nan_feature"] += int((~complete).sum())
        frames.append(frame[complete])
    if not frames or sum(len(f) for f in frames) == 0:
        raise ValueError("no usable labelled samples (insufficient bars / warm-up)")
    panel = pd.concat(frames, ignore_index=True).sort_values(
        ["decision_ts", "instrument_id"], kind="mergesort"
    )
    feature_names = [c for c in panel.columns if c not in _NON_FEATURE_COLS]
    return AlphaDataset(
        X=panel[feature_names].to_numpy(dtype=float),
        feature_names=feature_names,
        y_profit=panel["y_profit"].to_numpy(dtype=float),
        y_target=panel["y_target"].to_numpy(dtype=float),
        fwd_return=panel["fwd_return"].to_numpy(dtype=float),
        decision_ts=panel["decision_ts"].to_numpy(),
        label_end_ts=panel["label_end_ts"].to_numpy(),
        instrument_id=list(panel["instrument_id"]),
        label_spec=label_spec,
        dropped=dropped,
    )


_NON_FEATURE_COLS = {
    "y_profit",
    "y_target",
    "fwd_return",
    "decision_ts",
    "label_end_ts",
    "instrument_id",
}


# ---------------------------------------------------------------------------
# Chronological splits with purge + embargo
# ---------------------------------------------------------------------------


@dataclass
class SplitIndices:
    train: np.ndarray
    calibration: np.ndarray
    holdout: np.ndarray
    boundaries: dict  # split start timestamps (ISO) + purge/embargo counts


def chronological_split(
    dataset: AlphaDataset,
    train_frac: float = 0.6,
    calibration_frac: float = 0.2,
    embargo_bars: int | None = None,
) -> SplitIndices:
    """Split by decision time; purge label overlap; embargo gap.

    Boundaries are quantiles of unique decision times so every
    instrument crosses splits at the same wall-clock boundary.
    A sample joins train only if its label window ends before the
    calibration boundary minus the embargo; likewise calibration
    before holdout. Embargo defaults to the label horizon expressed
    in median decision-time steps.
    """
    times = np.unique(dataset.decision_ts)
    if len(times) < 10:
        raise ValueError(f"need >= 10 distinct decision times, got {len(times)}")
    cal_start = times[min(len(times) - 1, int(len(times) * train_frac))]
    hold_start = times[min(len(times) - 1, int(len(times) * (train_frac + calibration_frac)))]
    if not cal_start < hold_start:
        raise ValueError("split boundaries collapse; dataset too short")
    steps = np.diff(times).astype("timedelta64[ns]").astype(np.int64)
    median_step = int(np.median(steps)) if len(steps) else 0
    embargo = (dataset.label_spec.horizon if embargo_bars is None else embargo_bars) * median_step
    embargo_td = np.timedelta64(embargo, "ns")
    decision = dataset.decision_ts
    label_end = dataset.label_end_ts
    train = np.where((decision < cal_start) & (label_end < cal_start - embargo_td))[0]
    calibration = np.where(
        (decision >= cal_start) & (decision < hold_start) & (label_end < hold_start - embargo_td)
    )[0]
    holdout = np.where(decision >= hold_start)[0]
    purged_train = int((decision < cal_start).sum() - len(train))
    purged_cal = int(((decision >= cal_start) & (decision < hold_start)).sum() - len(calibration))
    if len(train) == 0 or len(calibration) == 0 or len(holdout) == 0:
        raise ValueError(
            f"empty split after purge/embargo: train={len(train)} "
            f"calibration={len(calibration)} holdout={len(holdout)}"
        )
    return SplitIndices(
        train=train,
        calibration=calibration,
        holdout=holdout,
        boundaries={
            "calibration_start": str(pd.Timestamp(cal_start)),
            "holdout_start": str(pd.Timestamp(hold_start)),
            "embargo_steps": int(
                dataset.label_spec.horizon if embargo_bars is None else embargo_bars
            ),
            "purged_train": purged_train,
            "purged_calibration": purged_cal,
        },
    )


# ---------------------------------------------------------------------------
# Feature selection (fit on train only)
# ---------------------------------------------------------------------------


def auc_score(y: np.ndarray, score: np.ndarray) -> float:
    """Rank AUC (Mann-Whitney with tie-averaged ranks)."""
    y = np.asarray(y, dtype=float)
    score = np.asarray(score, dtype=float)
    pos = y > 0.5
    n_pos, n_neg = int(pos.sum()), int((~pos).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    order = np.argsort(score, kind="mergesort")
    ranks = np.empty(len(score), dtype=float)
    sorted_scores = score[order]
    i = 0
    while i < len(score):
        j = i
        while j + 1 < len(score) and sorted_scores[j + 1] == sorted_scores[i]:
            j += 1
        ranks[order[i : j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return float((ranks[pos].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


@dataclass
class FeatureSelection:
    selected: list[str]
    scores: dict[str, float]  # univariate |AUC-0.5| per candidate
    dropped: dict[str, str]  # feature -> reason


def select_features(
    X: np.ndarray,
    y: np.ndarray,
    feature_names: list[str],
    top_k: int = 12,
    vif_limit: float = 10.0,
) -> FeatureSelection:
    """Univariate AUC ranking + VIF collinearity pruning, train-only."""
    from .statistics import variance_inflation_factors

    scores: dict[str, float] = {}
    dropped: dict[str, str] = {}
    candidates: list[int] = []
    for j, name in enumerate(feature_names):
        col = X[:, j]
        if not np.all(np.isfinite(col)) or float(np.std(col)) == 0.0:
            dropped[name] = "constant_or_nonfinite"
            scores[name] = 0.0
            continue
        a = auc_score(y, col)
        scores[name] = float(abs(a - 0.5)) if np.isfinite(a) else 0.0
        candidates.append(j)
    candidates.sort(key=lambda j: (-scores[feature_names[j]], feature_names[j]))
    kept: list[int] = []
    for j in candidates:
        if len(kept) >= top_k:
            dropped[feature_names[j]] = "below_top_k"
            continue
        trial = kept + [j]
        if len(trial) >= 2:
            try:
                vifs = variance_inflation_factors(X[:, trial])
            except Exception:  # noqa: BLE001 - singular design => collinear
                dropped[feature_names[j]] = "collinear_singular"
                continue
            if max(vifs) > vif_limit:
                dropped[feature_names[j]] = f"vif>{vif_limit:g}"
                continue
        kept.append(j)
    if not kept:
        raise ValueError("feature selection kept nothing")
    return FeatureSelection(
        selected=[feature_names[j] for j in kept],
        scores=scores,
        dropped=dropped,
    )


# ---------------------------------------------------------------------------
# Baseline models (numpy only, seeded deterministic, JSON-serialisable)
# ---------------------------------------------------------------------------


def _sigmoid(eta: np.ndarray) -> np.ndarray:
    out = np.empty_like(eta, dtype=float)
    pos = eta >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-eta[pos]))
    e = np.exp(eta[~pos])
    out[~pos] = e / (1.0 + e)
    return out


class EmpiricalFrequencyModel:
    """Null model: constant train base rate for every sample."""

    algorithm = "empirical_frequency"

    def __init__(self, seed: int = 42) -> None:
        self.seed = seed
        self.base_rate: float | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> EmpiricalFrequencyModel:
        if len(y) == 0:
            raise ValueError("empty training set")
        self.base_rate = float(np.mean(y))
        return self

    def predict_score(self, X: np.ndarray) -> np.ndarray:
        if self.base_rate is None:
            raise ValueError("model not fitted")
        return np.full(len(X), self.base_rate)

    def to_dict(self) -> dict:
        return {"algorithm": self.algorithm, "seed": self.seed, "base_rate": self.base_rate}

    @classmethod
    def from_dict(cls, d: dict) -> EmpiricalFrequencyModel:
        m = cls(seed=d.get("seed", 42))
        m.base_rate = d["base_rate"]
        return m


class LogisticAlphaModel:
    """Logistic regression (Statistical Engine IRLS) on standardised
    features. Standardisation uses train statistics only."""

    algorithm = "logistic_regression"

    def __init__(self, l2: float = 1.0, seed: int = 42) -> None:
        self.l2 = l2
        self.seed = seed
        self.mean: np.ndarray | None = None
        self.std: np.ndarray | None = None
        self.coefficients: list[float] | None = None  # intercept first
        self.perfect_separation = False

    def fit(self, X: np.ndarray, y: np.ndarray) -> LogisticAlphaModel:
        from .statistics import logistic_regression

        self.mean = X.mean(axis=0)
        self.std = X.std(axis=0)
        self.std[self.std == 0.0] = 1.0
        result = logistic_regression((X - self.mean) / self.std, y, l2=self.l2)
        self.coefficients = [float(c) for c in result.coefficients]
        self.perfect_separation = bool(result.perfect_separation)
        return self

    def predict_score(self, X: np.ndarray) -> np.ndarray:
        if self.coefficients is None:
            raise ValueError("model not fitted")
        z = (X - self.mean) / self.std
        eta = self.coefficients[0] + z @ np.asarray(self.coefficients[1:])
        return _sigmoid(np.asarray(eta, dtype=float))

    def to_dict(self) -> dict:
        return {
            "algorithm": self.algorithm,
            "l2": self.l2,
            "seed": self.seed,
            "mean": None if self.mean is None else [float(v) for v in self.mean],
            "std": None if self.std is None else [float(v) for v in self.std],
            "coefficients": self.coefficients,
            "perfect_separation": self.perfect_separation,
        }

    @classmethod
    def from_dict(cls, d: dict) -> LogisticAlphaModel:
        m = cls(l2=d.get("l2", 1.0), seed=d.get("seed", 42))
        m.mean = np.asarray(d["mean"], dtype=float)
        m.std = np.asarray(d["std"], dtype=float)
        m.coefficients = d["coefficients"]
        m.perfect_separation = bool(d.get("perfect_separation", False))
        return m


@dataclass
class _TreeNode:
    value: float  # leaf prediction (class freq or residual mean)
    feature: int = -1
    threshold: float = 0.0
    left: _TreeNode | None = None
    right: _TreeNode | None = None
    n: int = 0

    def to_dict(self) -> dict:
        d: dict = {"value": self.value, "n": self.n}
        if self.feature >= 0:
            d.update(
                feature=self.feature,
                threshold=self.threshold,
                left=self.left.to_dict() if self.left else None,
                right=self.right.to_dict() if self.right else None,
            )
        return d

    @classmethod
    def from_dict(cls, d: dict) -> _TreeNode:
        node = cls(value=float(d["value"]), n=int(d.get("n", 0)))
        if "feature" in d:
            node.feature = int(d["feature"])
            node.threshold = float(d["threshold"])
            node.left = cls.from_dict(d["left"])
            node.right = cls.from_dict(d["right"])
        return node


def _best_split(
    X: np.ndarray,
    target: np.ndarray,
    min_leaf: int,
    max_thresholds: int = 32,
    feature_subset: np.ndarray | None = None,
) -> tuple[int, float, float] | None:
    """Best (feature, threshold, impurity decrease) by variance reduction.

    For binary targets variance reduction is proportional to Gini
    decrease; for residuals it is MSE reduction — one splitter serves
    both the classifier tree and gradient boosting. Thresholds are
    deterministic quantiles of the node's feature values.
    """
    n, p = X.shape
    if n < 2 * min_leaf:
        return None
    parent_var = float(np.var(target))
    if parent_var == 0.0:
        return None
    features = range(p) if feature_subset is None else feature_subset
    total_sum = float(target.sum())
    total_sq = float(target @ target)
    best: tuple[int, float, float] | None = None
    for j in features:
        col = X[:, j]
        order = np.argsort(col, kind="mergesort")
        sorted_col = col[order]
        sorted_target = target[order]
        # Candidate split positions: deterministic quantiles, only
        # where the feature value actually changes.
        positions = np.unique(
            np.quantile(np.arange(n), np.linspace(0.05, 0.95, max_thresholds)).astype(int)
        )
        cum_sum = np.concatenate([[0.0], np.cumsum(sorted_target)])
        cum_sq = np.concatenate([[0.0], np.cumsum(sorted_target**2)])
        for pos in positions:
            n_left = int(pos) + 1
            n_right = n - n_left
            if n_left < min_leaf or n_right < min_leaf:
                continue
            if sorted_col[pos] == sorted_col[pos + 1]:
                continue
            left_sum, left_sq = cum_sum[n_left], cum_sq[n_left]
            right_sum, right_sq = total_sum - left_sum, total_sq - left_sq
            left_var = left_sq / n_left - (left_sum / n_left) ** 2
            right_var = right_sq / n_right - (right_sum / n_right) ** 2
            gain = parent_var - (n_left * left_var + n_right * right_var) / n
            if best is None or gain > best[2] + 1e-15:
                thr = float((sorted_col[pos] + sorted_col[pos + 1]) / 2.0)
                best = (int(j), thr, float(gain))
    return best


def _fit_tree(
    X: np.ndarray,
    target: np.ndarray,
    depth: int,
    max_depth: int,
    min_leaf: int,
    leaf_value,
    rng: np.random.Generator | None = None,
    max_features: float = 1.0,
) -> _TreeNode:
    node = _TreeNode(value=float(leaf_value(target)), n=len(target))
    if depth >= max_depth or len(target) < 2 * min_leaf:
        return node
    subset = None
    if rng is not None and max_features < 1.0:
        k = max(1, round(X.shape[1] * max_features))
        subset = np.sort(rng.choice(X.shape[1], size=k, replace=False))
    split = _best_split(X, target, min_leaf, feature_subset=subset)
    if split is None or split[2] <= 1e-12:
        return node
    j, thr, _ = split
    left = X[:, j] <= thr
    node.feature, node.threshold = j, thr
    node.left = _fit_tree(
        X[left], target[left], depth + 1, max_depth, min_leaf, leaf_value, rng, max_features
    )
    node.right = _fit_tree(
        X[~left], target[~left], depth + 1, max_depth, min_leaf, leaf_value, rng, max_features
    )
    return node


def _tree_predict(node: _TreeNode, X: np.ndarray) -> np.ndarray:
    out = np.full(len(X), node.value)
    if node.feature < 0 or len(X) == 0:
        return out
    left = X[:, node.feature] <= node.threshold
    if left.any():
        out[left] = _tree_predict(node.left, X[left])
    if (~left).any():
        out[~left] = _tree_predict(node.right, X[~left])
    return out


class DecisionTreeModel:
    """CART classifier; leaf score = Laplace-smoothed positive freq."""

    algorithm = "decision_tree"

    def __init__(self, max_depth: int = 4, min_samples_leaf: int = 20, seed: int = 42) -> None:
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.seed = seed
        self.root: _TreeNode | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> DecisionTreeModel:
        self.root = _fit_tree(
            X,
            y,
            0,
            self.max_depth,
            self.min_samples_leaf,
            lambda t: (t.sum() + 1.0) / (len(t) + 2.0),
        )
        return self

    def predict_score(self, X: np.ndarray) -> np.ndarray:
        if self.root is None:
            raise ValueError("model not fitted")
        return np.clip(_tree_predict(self.root, X), 0.0, 1.0)

    def to_dict(self) -> dict:
        return {
            "algorithm": self.algorithm,
            "max_depth": self.max_depth,
            "min_samples_leaf": self.min_samples_leaf,
            "seed": self.seed,
            "root": None if self.root is None else self.root.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> DecisionTreeModel:
        m = cls(d.get("max_depth", 4), d.get("min_samples_leaf", 20), d.get("seed", 42))
        m.root = _TreeNode.from_dict(d["root"])
        return m


class GradientBoostingModel:
    """Log-loss gradient boosting of shallow regression trees (numpy).

    Deterministic under ``seed`` (row subsampling + feature subsets
    drawn from one seeded generator in fixed order).
    """

    algorithm = "gradient_boosting"

    def __init__(
        self,
        n_estimators: int = 200,
        learning_rate: float = 0.05,
        max_depth: int = 3,
        min_samples_leaf: int = 20,
        subsample: float = 0.8,
        max_features: float = 0.8,
        seed: int = 42,
        max_train_rows: int = 8000,
    ) -> None:
        self.n_estimators = n_estimators
        self.learning_rate = learning_rate
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.subsample = subsample
        self.max_features = max_features
        self.seed = seed
        self.max_train_rows = max_train_rows
        self.init_log_odds: float | None = None
        self.trees: list[_TreeNode] = []

    def fit(self, X: np.ndarray, y: np.ndarray) -> GradientBoostingModel:
        n = len(y)
        rng = np.random.default_rng(self.seed)
        if n > self.max_train_rows:
            # Deterministic compute bound (Pi-class hardware): fit on a
            # seeded row subsample; calibration/holdout stay full-size.
            keep = np.sort(rng.choice(n, size=self.max_train_rows, replace=False))
            X, y = X[keep], y[keep]
            n = len(y)
        base = float(np.clip(np.mean(y), 1e-6, 1 - 1e-6))
        self.init_log_odds = math.log(base / (1.0 - base))
        raw = np.full(n, self.init_log_odds)
        self.trees = []
        for _ in range(self.n_estimators):
            residual = y - _sigmoid(raw)
            if self.subsample < 1.0:
                idx = np.sort(rng.choice(n, size=max(1, int(n * self.subsample)), replace=False))
            else:
                idx = np.arange(n)
            tree = _fit_tree(
                X[idx],
                residual[idx],
                0,
                self.max_depth,
                self.min_samples_leaf,
                lambda t: float(np.mean(t)),
                rng=rng,
                max_features=self.max_features,
            )
            update = _tree_predict(tree, X)
            # Newton leaf scaling is approximated by shrinkage only;
            # calibration afterwards absorbs monotone mis-scaling.
            raw = raw + self.learning_rate * update
            self.trees.append(tree)
        return self

    def predict_score(self, X: np.ndarray) -> np.ndarray:
        if self.init_log_odds is None:
            raise ValueError("model not fitted")
        raw = np.full(len(X), self.init_log_odds)
        for tree in self.trees:
            raw = raw + self.learning_rate * _tree_predict(tree, X)
        return _sigmoid(raw)

    def to_dict(self) -> dict:
        return {
            "algorithm": self.algorithm,
            "n_estimators": self.n_estimators,
            "learning_rate": self.learning_rate,
            "max_depth": self.max_depth,
            "min_samples_leaf": self.min_samples_leaf,
            "subsample": self.subsample,
            "max_features": self.max_features,
            "seed": self.seed,
            "max_train_rows": self.max_train_rows,
            "init_log_odds": self.init_log_odds,
            "trees": [t.to_dict() for t in self.trees],
        }

    @classmethod
    def from_dict(cls, d: dict) -> GradientBoostingModel:
        m = cls(
            n_estimators=d.get("n_estimators", 200),
            learning_rate=d.get("learning_rate", 0.05),
            max_depth=d.get("max_depth", 3),
            min_samples_leaf=d.get("min_samples_leaf", 20),
            subsample=d.get("subsample", 0.8),
            max_features=d.get("max_features", 0.8),
            seed=d.get("seed", 42),
            max_train_rows=d.get("max_train_rows", 8000),
        )
        m.init_log_odds = d["init_log_odds"]
        m.trees = [_TreeNode.from_dict(t) for t in d["trees"]]
        return m


MODEL_CLASSES = {
    cls.algorithm: cls
    for cls in (
        EmpiricalFrequencyModel,
        LogisticAlphaModel,
        DecisionTreeModel,
        GradientBoostingModel,
    )
}


def model_from_dict(d: dict):
    return MODEL_CLASSES[d["algorithm"]].from_dict(d)


def _fresh_model(model):
    """Unfitted copy with identical hyperparameters (determinism check)."""
    d = model.to_dict()
    if model.algorithm == "empirical_frequency":
        return EmpiricalFrequencyModel(seed=d["seed"])
    if model.algorithm == "logistic_regression":
        return LogisticAlphaModel(l2=d["l2"], seed=d["seed"])
    if model.algorithm == "decision_tree":
        return DecisionTreeModel(d["max_depth"], d["min_samples_leaf"], d["seed"])
    return GradientBoostingModel(
        n_estimators=d["n_estimators"],
        learning_rate=d["learning_rate"],
        max_depth=d["max_depth"],
        min_samples_leaf=d["min_samples_leaf"],
        subsample=d["subsample"],
        max_features=d["max_features"],
        seed=d["seed"],
        max_train_rows=d.get("max_train_rows", 8000),
    )


def default_models(seed: int = 42) -> list:
    """The Stage 04 baseline comparison set (identical data/split)."""
    return [
        EmpiricalFrequencyModel(seed=seed),
        LogisticAlphaModel(l2=1.0, seed=seed),
        DecisionTreeModel(max_depth=4, min_samples_leaf=20, seed=seed),
        GradientBoostingModel(seed=seed),
    ]


# ---------------------------------------------------------------------------
# Calibration (fit on calibration split only)
# ---------------------------------------------------------------------------


class PlattCalibrator:
    """Logistic map score -> probability, fitted on held-out scores."""

    method = "platt"

    def __init__(self) -> None:
        self.a: float | None = None
        self.b: float | None = None

    def fit(self, scores: np.ndarray, y: np.ndarray) -> PlattCalibrator:
        from .statistics import logistic_regression

        s = np.clip(np.asarray(scores, dtype=float), 1e-6, 1 - 1e-6)
        if float(np.std(s)) == 0.0:
            # Constant score: calibrate to the base rate exactly.
            base = float(np.clip(np.mean(y), 1e-6, 1 - 1e-6))
            self.a, self.b = 0.0, math.log(base / (1.0 - base))
            return self
        logit = np.log(s / (1.0 - s)).reshape(-1, 1)
        result = logistic_regression(logit, y, l2=1e-6)
        self.b, self.a = float(result.coefficients[0]), float(result.coefficients[1])
        return self

    def predict(self, scores: np.ndarray) -> np.ndarray:
        if self.a is None:
            raise ValueError("calibrator not fitted")
        s = np.clip(np.asarray(scores, dtype=float), 1e-6, 1 - 1e-6)
        return _sigmoid(self.b + self.a * np.log(s / (1.0 - s)))

    def to_dict(self) -> dict:
        return {"method": self.method, "a": self.a, "b": self.b}

    @classmethod
    def from_dict(cls, d: dict) -> PlattCalibrator:
        c = cls()
        c.a, c.b = d["a"], d["b"]
        return c


class IsotonicCalibrator:
    """Isotonic regression (pool-adjacent-violators) score -> freq."""

    method = "isotonic"

    def __init__(self) -> None:
        self.x: list[float] = []  # block right edges (score)
        self.y: list[float] = []  # block mean frequency

    def fit(self, scores: np.ndarray, y: np.ndarray) -> IsotonicCalibrator:
        # Group equal scores first (weighted PAVA): a constant-score
        # model must calibrate to the base rate, not a noise staircase.
        frame = pd.DataFrame(
            {"s": np.asarray(scores, dtype=float), "y": np.asarray(y, dtype=float)}
        )
        grouped = frame.groupby("s")["y"].agg(["mean", "count"]).reset_index()
        s = grouped["s"].to_numpy()
        t = grouped["mean"].to_numpy()
        w0 = grouped["count"].to_numpy(dtype=float)
        values: list[float] = []
        weights: list[float] = []
        edges: list[float] = []
        for si, ti, wi in zip(s, t, w0, strict=True):
            values.append(float(ti))
            weights.append(float(wi))
            edges.append(float(si))
            while len(values) >= 2 and values[-2] > values[-1]:
                w = weights[-2] + weights[-1]
                v = (values[-2] * weights[-2] + values[-1] * weights[-1]) / w
                values[-2:] = [v]
                weights[-2:] = [w]
                edges[-2:] = [edges[-1]]
        self.x, self.y = edges, values
        return self

    def predict(self, scores: np.ndarray) -> np.ndarray:
        if not self.x:
            raise ValueError("calibrator not fitted")
        idx = np.searchsorted(np.asarray(self.x), np.asarray(scores, dtype=float), side="left")
        idx = np.clip(idx, 0, len(self.y) - 1)
        return np.asarray(self.y, dtype=float)[idx]

    def to_dict(self) -> dict:
        return {"method": self.method, "x": self.x, "y": self.y}

    @classmethod
    def from_dict(cls, d: dict) -> IsotonicCalibrator:
        c = cls()
        c.x, c.y = list(d["x"]), list(d["y"])
        return c


CALIBRATOR_CLASSES = {c.method: c for c in (PlattCalibrator, IsotonicCalibrator)}


def calibrator_from_dict(d: dict):
    return CALIBRATOR_CLASSES[d["method"]].from_dict(d)


def brier_score(y: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean((np.asarray(p, dtype=float) - np.asarray(y, dtype=float)) ** 2))


def log_loss(y: np.ndarray, p: np.ndarray) -> float:
    p = np.clip(np.asarray(p, dtype=float), 1e-12, 1 - 1e-12)
    y = np.asarray(y, dtype=float)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def calibration_curve(y: np.ndarray, p: np.ndarray, n_bins: int = 10) -> list[dict]:
    """Equal-width probability bins: mean predicted vs observed freq."""
    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    bins = np.clip((p * n_bins).astype(int), 0, n_bins - 1)
    curve = []
    for b in range(n_bins):
        mask = bins == b
        count = int(mask.sum())
        curve.append(
            {
                "bin_low": b / n_bins,
                "bin_high": (b + 1) / n_bins,
                "count": count,
                "mean_predicted": float(p[mask].mean()) if count else None,
                "observed_frequency": float(y[mask].mean()) if count else None,
            }
        )
    return curve


def expected_calibration_error(y: np.ndarray, p: np.ndarray, n_bins: int = 10) -> float:
    curve = calibration_curve(y, p, n_bins)
    total = sum(c["count"] for c in curve)
    if total == 0:
        return float("nan")
    return float(
        sum(
            c["count"] / total * abs(c["mean_predicted"] - c["observed_frequency"])
            for c in curve
            if c["count"]
        )
    )


def wilson_interval(successes: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    phat = successes / n
    denom = 1.0 + z * z / n
    centre = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


# ---------------------------------------------------------------------------
# Conditional return statistics, expected value, risk, abstention
# ---------------------------------------------------------------------------


@dataclass
class ConditionalStats:
    """Return distribution conditioned on calibrated-probability bin,
    estimated on the calibration split (never on holdout/live)."""

    n_bins: int
    bins: list[dict]  # per-bin support / conditional means / risk
    global_stats: dict
    base_rate: float

    def lookup(self, probability: float) -> dict:
        idx = min(self.n_bins - 1, max(0, int(probability * self.n_bins)))
        row = self.bins[idx]
        return row if row["count"] > 0 else {**self.global_stats, "count": 0, "fallback": True}

    def to_dict(self) -> dict:
        return {
            "n_bins": self.n_bins,
            "bins": self.bins,
            "global_stats": self.global_stats,
            "base_rate": self.base_rate,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ConditionalStats:
        return cls(
            n_bins=d["n_bins"],
            bins=d["bins"],
            global_stats=d["global_stats"],
            base_rate=d["base_rate"],
        )


def _return_stats(returns: np.ndarray) -> dict:
    if len(returns) == 0:
        return {
            "count": 0,
            "mean_return": None,
            "expected_avg_profit": None,
            "expected_avg_loss": None,
            "std_return": None,
            "downside_q10": None,
            "profit_frequency": None,
        }
    gains = returns[returns > 0]
    losses = returns[returns <= 0]
    return {
        "count": len(returns),
        "mean_return": float(np.mean(returns)),
        "expected_avg_profit": float(np.mean(gains)) if len(gains) else None,
        "expected_avg_loss": float(np.mean(losses)) if len(losses) else None,
        "std_return": float(np.std(returns)) if len(returns) > 1 else 0.0,
        "downside_q10": float(np.quantile(returns, 0.10)),
        "profit_frequency": float(np.mean(returns > 0)),
    }


def fit_conditional_stats(
    probabilities: np.ndarray, returns: np.ndarray, n_bins: int = 10
) -> ConditionalStats:
    probabilities = np.asarray(probabilities, dtype=float)
    returns = np.asarray(returns, dtype=float)
    idx = np.clip((probabilities * n_bins).astype(int), 0, n_bins - 1)
    bins = []
    for b in range(n_bins):
        row = _return_stats(returns[idx == b])
        row.update(bin_low=b / n_bins, bin_high=(b + 1) / n_bins)
        bins.append(row)
    return ConditionalStats(
        n_bins=n_bins,
        bins=bins,
        global_stats=_return_stats(returns),
        base_rate=float(np.mean(returns > 0)) if len(returns) else 0.0,
    )


@dataclass(frozen=True)
class CostPolicy:
    """Round-trip trading cost as a fraction of notional.

    Defaults are engineering placeholders for Korean equities
    (commission both sides + sell tax + slippage allowance); Stage 05
    owns the authoritative cost model. Costs are always explicit in
    outputs — net expected return is never shown without them.
    """

    commission_bps_each_side: float = 1.5
    sell_tax_bps: float = 18.0
    slippage_bps_each_side: float = 5.0

    @property
    def round_trip_fraction(self) -> float:
        bps = (
            2 * self.commission_bps_each_side + self.sell_tax_bps + 2 * self.slippage_bps_each_side
        )
        return bps / 10_000.0

    def to_dict(self) -> dict:
        return {
            "commission_bps_each_side": self.commission_bps_each_side,
            "sell_tax_bps": self.sell_tax_bps,
            "slippage_bps_each_side": self.slippage_bps_each_side,
            "round_trip_fraction": self.round_trip_fraction,
        }


@dataclass(frozen=True)
class AbstentionPolicy:
    min_bin_support: int = 30
    min_net_expected_return: float = 0.0  # must exceed costs + margin
    require_probability_above_base: bool = True
    # The calibration bin's Wilson CI lower bound must clear the base
    # rate: on pure noise, spurious bins fail this and abstention —
    # not a fabricated edge — is the output.
    require_ci_above_base: bool = True


def evaluate_candidate(
    score: float,
    profit_probability: float | None,
    target_hit_probability: float | None,
    stats: ConditionalStats | None,
    cost: CostPolicy,
    policy: AbstentionPolicy = AbstentionPolicy(),
    features_complete: bool = True,
) -> dict:
    """One alpha candidate with strictly separated quantities.

    Abstains (no-trade) when: features incomplete, no calibrated
    probability (score alone is not a probability), calibration-bin
    support too small, probability not above base rate, or net
    expected return does not clear costs + margin.
    """
    out: dict = {
        "score": float(score),
        "profit_probability": profit_probability,
        "target_hit_probability": target_hit_probability,
        "expected_avg_profit": None,
        "expected_avg_loss": None,
        "gross_expected_return": None,
        "trading_cost": cost.round_trip_fraction,
        "net_expected_return": None,
        "risk_std": None,
        "risk_downside_q10": None,
        "bin_support": None,
        "probability_ci95": None,
        "abstain": True,
        "abstain_reason": None,
    }
    if not features_complete:
        out["abstain_reason"] = "incomplete_features"
        return out
    if profit_probability is None or stats is None:
        out["abstain_reason"] = "no_calibrated_probability"
        return out
    row = stats.lookup(profit_probability)
    out["bin_support"] = int(row["count"])
    successes = round((row["profit_frequency"] or 0.0) * row["count"])
    out["probability_ci95"] = list(wilson_interval(successes, int(row["count"])))
    out["expected_avg_profit"] = row["expected_avg_profit"]
    out["expected_avg_loss"] = row["expected_avg_loss"]
    out["risk_std"] = row["std_return"]
    out["risk_downside_q10"] = row["downside_q10"]
    avg_profit = row["expected_avg_profit"] or 0.0
    avg_loss = row["expected_avg_loss"] or 0.0
    gross = profit_probability * avg_profit + (1.0 - profit_probability) * avg_loss
    out["gross_expected_return"] = float(gross)
    out["net_expected_return"] = float(gross - cost.round_trip_fraction)
    if row["count"] < policy.min_bin_support:
        out["abstain_reason"] = "insufficient_calibration_support"
    elif policy.require_probability_above_base and profit_probability <= stats.base_rate:
        out["abstain_reason"] = "probability_not_above_base_rate"
    elif policy.require_ci_above_base and out["probability_ci95"][0] <= stats.base_rate:
        out["abstain_reason"] = "probability_ci_includes_base_rate"
    elif out["net_expected_return"] <= policy.min_net_expected_return:
        out["abstain_reason"] = "net_expected_return_below_margin"
    else:
        out["abstain"] = False
    return out


def rank_candidates(candidates: list[dict]) -> list[dict]:
    """Rank non-abstaining candidates by net expected return desc;
    abstained candidates follow, unranked (rank=None)."""
    active = [c for c in candidates if not c["abstain"]]
    abstained = [c for c in candidates if c["abstain"]]
    active.sort(key=lambda c: -(c["net_expected_return"] or 0.0))
    ranked = [{**c, "rank": i + 1} for i, c in enumerate(active)]
    ranked.extend({**c, "rank": None} for c in abstained)
    return ranked


# ---------------------------------------------------------------------------
# Training + validation pipeline
# ---------------------------------------------------------------------------


@dataclass
class AlphaConfig:
    seed: int = 42
    top_k_features: int = 12
    calibration_method: str = "isotonic"  # or "platt"
    min_calibration_samples: int = 50
    cost: CostPolicy = field(default_factory=CostPolicy)
    abstention: AbstentionPolicy = field(default_factory=AbstentionPolicy)

    def to_dict(self) -> dict:
        return {
            "seed": self.seed,
            "top_k_features": self.top_k_features,
            "calibration_method": self.calibration_method,
            "min_calibration_samples": self.min_calibration_samples,
            "cost": self.cost.to_dict(),
            "abstention": {
                "min_bin_support": self.abstention.min_bin_support,
                "min_net_expected_return": self.abstention.min_net_expected_return,
                "require_probability_above_base": self.abstention.require_probability_above_base,
                "require_ci_above_base": self.abstention.require_ci_above_base,
            },
        }


def _fit_calibrator(method: str, scores: np.ndarray, y: np.ndarray):
    calibrator = CALIBRATOR_CLASSES[method]()
    return calibrator.fit(scores, y)


def _model_metrics(
    y: np.ndarray,
    scores: np.ndarray,
    probabilities: np.ndarray | None,
    returns: np.ndarray,
    stats: ConditionalStats | None,
    config: AlphaConfig,
) -> dict:
    metrics: dict = {
        "n": len(y),
        "base_rate": float(np.mean(y)) if len(y) else None,
        "auc_score": auc_score(y, scores),
        "brier_raw_score": brier_score(y, np.clip(scores, 0, 1)),
    }
    if probabilities is None:
        metrics.update(
            calibrated=False,
            brier=None,
            log_loss=None,
            ece=None,
            calibration_curve=None,
            coverage=0.0,
            abstention_rate=1.0,
        )
        return metrics
    candidates = [
        evaluate_candidate(float(s), float(p), None, stats, config.cost, config.abstention)
        for s, p in zip(scores, probabilities, strict=True)
    ]
    active = [i for i, c in enumerate(candidates) if not c["abstain"]]
    metrics.update(
        calibrated=True,
        brier=brier_score(y, probabilities),
        log_loss=log_loss(y, probabilities),
        ece=expected_calibration_error(y, probabilities),
        calibration_curve=calibration_curve(y, probabilities),
        coverage=float(len(active) / len(y)) if len(y) else 0.0,
        abstention_rate=float(1.0 - len(active) / len(y)) if len(y) else 1.0,
        active_mean_fwd_return=float(np.mean(returns[active])) if active else None,
        active_mean_net_return=(
            float(np.mean(returns[active]) - config.cost.round_trip_fraction) if active else None
        ),
        abstain_reasons=_count_reasons(candidates),
    )
    return metrics


def _count_reasons(candidates: list[dict]) -> dict:
    reasons: dict[str, int] = {}
    for c in candidates:
        if c["abstain"] and c["abstain_reason"]:
            reasons[c["abstain_reason"]] = reasons.get(c["abstain_reason"], 0) + 1
    return reasons


def train_and_evaluate(
    dataset: AlphaDataset,
    config: AlphaConfig | None = None,
    models: list | None = None,
) -> dict:
    """Train all baselines on identical data/split; calibrate; holdout.

    Returns per-model holdout metrics plus a serialisable artifact for
    every model (model + calibrators + conditional stats + selected
    features). The recommended model is the lowest holdout Brier among
    calibrated models — selection on holdout is reported as such, and
    walk-forward evidence accompanies it; neither is a profitability
    claim. Target-hit probability uses its own calibrator fitted on
    the calibration split against ``y_target``.
    """
    config = config or AlphaConfig()
    split = chronological_split(dataset)
    selection = select_features(
        dataset.X[split.train],
        dataset.y_profit[split.train],
        dataset.feature_names,
        top_k=config.top_k_features,
    )
    col_idx = [dataset.feature_names.index(name) for name in selection.selected]
    X = dataset.X[:, col_idx]
    y, y_target, returns = dataset.y_profit, dataset.y_target, dataset.fwd_return
    cal_y = y[split.calibration]
    calibration_ok = len(
        split.calibration
    ) >= config.min_calibration_samples and 0 < cal_y.sum() < len(cal_y)
    results: dict[str, dict] = {}
    for model in models or default_models(seed=config.seed):
        started = time.perf_counter()
        model.fit(X[split.train], y[split.train])
        fit_seconds = time.perf_counter() - started
        started = time.perf_counter()
        holdout_scores = model.predict_score(X[split.holdout])
        infer_seconds = time.perf_counter() - started
        # Determinism: refit an identical fresh model, compare scores.
        twin = _fresh_model(model)
        twin.fit(X[split.train], y[split.train])
        deterministic = bool(np.array_equal(twin.predict_score(X[split.holdout]), holdout_scores))
        calibrator = target_calibrator = stats = None
        holdout_prob = None
        if calibration_ok:
            cal_scores = model.predict_score(X[split.calibration])
            calibrator = _fit_calibrator(config.calibration_method, cal_scores, cal_y)
            cal_prob = calibrator.predict(cal_scores)
            stats = fit_conditional_stats(cal_prob, returns[split.calibration])
            cal_target = y_target[split.calibration]
            if 0 < cal_target.sum() < len(cal_target):
                target_calibrator = _fit_calibrator(
                    config.calibration_method, cal_scores, cal_target
                )
            holdout_prob = calibrator.predict(holdout_scores)
        metrics = _model_metrics(
            y[split.holdout],
            holdout_scores,
            holdout_prob,
            returns[split.holdout],
            stats,
            config,
        )
        metrics.update(
            fit_seconds=fit_seconds,
            inference_seconds_per_1000=(infer_seconds / max(1, len(split.holdout)) * 1000),
            deterministic_refit=deterministic,
        )
        results[model.algorithm] = {
            "metrics": metrics,
            "artifact": {
                "engine_version": ALPHA_ENGINE_VERSION,
                "algorithm": model.algorithm,
                "model": model.to_dict(),
                "calibrator": None if calibrator is None else calibrator.to_dict(),
                "target_calibrator": (
                    None if target_calibrator is None else target_calibrator.to_dict()
                ),
                "conditional_stats": None if stats is None else stats.to_dict(),
                "selected_features": selection.selected,
                "label_spec": dataset.label_spec.to_dict(),
                "config": config.to_dict(),
            },
        }
    calibrated = {name: r for name, r in results.items() if r["metrics"].get("brier") is not None}
    recommended = (
        min(calibrated, key=lambda name: calibrated[name]["metrics"]["brier"])
        if calibrated
        else None
    )
    return {
        "split": {
            "train": len(split.train),
            "calibration": len(split.calibration),
            "holdout": len(split.holdout),
            **split.boundaries,
        },
        "feature_selection": {
            "selected": selection.selected,
            "scores": selection.scores,
            "dropped": selection.dropped,
        },
        "calibration_available": bool(calibration_ok),
        "models": results,
        "recommended_algorithm": recommended,
        "selection_note": (
            "recommended = lowest holdout Brier among calibrated models; "
            "holdout used for model selection is reported, walk-forward "
            "evidence required alongside; not a profitability claim"
        ),
    }


def walk_forward_evaluate(
    dataset: AlphaDataset,
    config: AlphaConfig | None = None,
    n_folds: int = 4,
    algorithm: str = "logistic_regression",
) -> dict:
    """Expanding-window walk-forward with purge + embargo per fold.

    Each fold: train on [start, t1), calibrate on [t1, t2), test on
    [t2, t3) by decision time; samples whose label window reaches the
    next segment (minus embargo) are purged. Aggregates out-of-sample
    Brier/AUC/coverage across folds. Feature selection refits per
    fold on that fold's train segment only.
    """
    config = config or AlphaConfig()
    times = np.unique(dataset.decision_ts)
    if len(times) < 40:
        raise ValueError(f"walk-forward needs >= 40 decision times, got {len(times)}")
    steps = np.diff(times).astype("timedelta64[ns]").astype(np.int64)
    embargo_td = np.timedelta64(dataset.label_spec.horizon * int(np.median(steps)), "ns")
    # Fold test segments partition the last 50% of decision times.
    test_start_pos = len(times) // 2
    edges = np.linspace(test_start_pos, len(times), n_folds + 1).astype(int)
    folds = []
    for k in range(n_folds):
        test_lo, test_hi = times[edges[k]], times[min(edges[k + 1], len(times) - 1)]
        cal_lo = times[max(0, edges[k] - (edges[k + 1] - edges[k]))]
        decision, label_end = dataset.decision_ts, dataset.label_end_ts
        train_idx = np.where((decision < cal_lo) & (label_end < cal_lo - embargo_td))[0]
        cal_idx = np.where(
            (decision >= cal_lo) & (decision < test_lo) & (label_end < test_lo - embargo_td)
        )[0]
        test_idx = (
            np.where((decision >= test_lo) & (decision <= test_hi))[0]
            if k == n_folds - 1
            else np.where((decision >= test_lo) & (decision < test_hi))[0]
        )
        if len(train_idx) < 50 or len(cal_idx) < 20 or len(test_idx) == 0:
            folds.append(
                {
                    "fold": k,
                    "status": "skipped_insufficient_samples",
                    "train": len(train_idx),
                    "calibration": len(cal_idx),
                    "test": len(test_idx),
                }
            )
            continue
        selection = select_features(
            dataset.X[train_idx],
            dataset.y_profit[train_idx],
            dataset.feature_names,
            top_k=config.top_k_features,
        )
        cols = [dataset.feature_names.index(name) for name in selection.selected]
        X = dataset.X[:, cols]
        model = (
            MODEL_CLASSES[algorithm](seed=config.seed)
            if algorithm != "logistic_regression"
            else LogisticAlphaModel(seed=config.seed)
        )
        model.fit(X[train_idx], dataset.y_profit[train_idx])
        cal_scores = model.predict_score(X[cal_idx])
        cal_y = dataset.y_profit[cal_idx]
        if not (0 < cal_y.sum() < len(cal_y)):
            folds.append({"fold": k, "status": "skipped_single_class_calibration"})
            continue
        calibrator = _fit_calibrator(config.calibration_method, cal_scores, cal_y)
        stats = fit_conditional_stats(calibrator.predict(cal_scores), dataset.fwd_return[cal_idx])
        test_scores = model.predict_score(X[test_idx])
        test_prob = calibrator.predict(test_scores)
        metrics = _model_metrics(
            dataset.y_profit[test_idx],
            test_scores,
            test_prob,
            dataset.fwd_return[test_idx],
            stats,
            config,
        )
        folds.append(
            {
                "fold": k,
                "status": "ok",
                "train": len(train_idx),
                "calibration": len(cal_idx),
                "test": len(test_idx),
                "test_start": str(pd.Timestamp(test_lo)),
                "brier": metrics["brier"],
                "auc_score": metrics["auc_score"],
                "ece": metrics["ece"],
                "coverage": metrics["coverage"],
                "base_rate": metrics["base_rate"],
            }
        )
    ok = [f for f in folds if f["status"] == "ok"]
    aggregate = None
    if ok:
        weights = np.array([f["test"] for f in ok], dtype=float)
        aggregate = {
            "folds_ok": len(ok),
            "weighted_brier": float(np.average([f["brier"] for f in ok], weights=weights)),
            "weighted_auc": float(np.average([f["auc_score"] for f in ok], weights=weights)),
            "weighted_coverage": float(np.average([f["coverage"] for f in ok], weights=weights)),
        }
    return {"algorithm": algorithm, "folds": folds, "aggregate": aggregate}


class AlphaPredictor:
    """Loaded artifact: score -> calibrated probabilities -> candidate."""

    def __init__(self, artifact: dict) -> None:
        self.artifact = artifact
        self.model = model_from_dict(artifact["model"])
        self.calibrator = (
            calibrator_from_dict(artifact["calibrator"]) if artifact.get("calibrator") else None
        )
        self.target_calibrator = (
            calibrator_from_dict(artifact["target_calibrator"])
            if artifact.get("target_calibrator")
            else None
        )
        self.stats = (
            ConditionalStats.from_dict(artifact["conditional_stats"])
            if artifact.get("conditional_stats")
            else None
        )
        self.selected_features: list[str] = artifact["selected_features"]
        cfg = artifact.get("config", {})
        cost = cfg.get("cost", {})
        self.cost = CostPolicy(
            commission_bps_each_side=cost.get("commission_bps_each_side", 1.5),
            sell_tax_bps=cost.get("sell_tax_bps", 18.0),
            slippage_bps_each_side=cost.get("slippage_bps_each_side", 5.0),
        )
        abst = cfg.get("abstention", {})
        self.policy = AbstentionPolicy(
            min_bin_support=abst.get("min_bin_support", 30),
            min_net_expected_return=abst.get("min_net_expected_return", 0.0),
            require_probability_above_base=abst.get("require_probability_above_base", True),
            require_ci_above_base=abst.get("require_ci_above_base", True),
        )

    def predict_candidates(self, feature_rows: list[dict]) -> list[dict]:
        """feature_rows: dicts of feature name -> value (None = missing)."""
        matrix = np.full((len(feature_rows), len(self.selected_features)), np.nan)
        complete = np.ones(len(feature_rows), dtype=bool)
        for i, row in enumerate(feature_rows):
            for j, name in enumerate(self.selected_features):
                value = row.get(name)
                if value is None or not np.isfinite(value):
                    complete[i] = False
                else:
                    matrix[i, j] = float(value)
        scores = np.zeros(len(feature_rows))
        if complete.any():
            scores[complete] = self.model.predict_score(matrix[complete])
        candidates = []
        for i in range(len(feature_rows)):
            if not complete[i]:
                candidates.append(
                    evaluate_candidate(
                        0.0, None, None, None, self.cost, self.policy, features_complete=False
                    )
                )
                continue
            prob = (
                float(self.calibrator.predict(np.array([scores[i]]))[0])
                if self.calibrator
                else None
            )
            target_prob = (
                float(self.target_calibrator.predict(np.array([scores[i]]))[0])
                if self.target_calibrator
                else None
            )
            candidates.append(
                evaluate_candidate(
                    float(scores[i]), prob, target_prob, self.stats, self.cost, self.policy
                )
            )
        return candidates
