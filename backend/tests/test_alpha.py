"""Stage 04 Alpha Engine tests.

Numerical verification on synthetic data with known structure:
a planted autocorrelated-drift signal must be recovered (AUC clearly
above 0.5, calibrated Brier below the base-rate null model), and
pure noise must NOT show a spurious edge (AUC near 0.5, Brier not
below base rate, abstention dominates). Score != probability is
enforced structurally: without calibration, probability is None and
every candidate abstains.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.engines.alpha import (
    AlphaConfig,
    AlphaPredictor,
    CostPolicy,
    DecisionTreeModel,
    EmpiricalFrequencyModel,
    GradientBoostingModel,
    IsotonicCalibrator,
    LabelSpec,
    LogisticAlphaModel,
    PlattCalibrator,
    assemble_dataset,
    auc_score,
    brier_score,
    build_features,
    calibration_curve,
    chronological_split,
    evaluate_candidate,
    expected_calibration_error,
    fit_conditional_stats,
    make_labels,
    model_from_dict,
    rank_candidates,
    select_features,
    train_and_evaluate,
    walk_forward_evaluate,
)


def make_bars(n=500, planted=True, seed=1):
    r = np.random.default_rng(seed)
    x = 0.0
    rets = []
    for _ in range(n):
        x = 0.85 * x + r.normal(0, 0.004) if planted else 0.0
        rets.append(x + r.normal(0, 0.01))
    close = 10000 * np.exp(np.cumsum(rets))
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    ts = pd.date_range("2025-01-01", periods=n, freq="B", tz="UTC")
    return pd.DataFrame(
        {
            "bar_start": ts,
            "open": open_,
            "high": np.maximum(open_, close) * 1.002,
            "low": np.minimum(open_, close) * 0.998,
            "close": close,
            "volume": r.integers(1000, 5000, n).astype(float),
        }
    )


def make_dataset(planted=True, instruments=6, n=500):
    bars = {f"{i:06d}": make_bars(n=n, planted=planted, seed=10 + i) for i in range(instruments)}
    return assemble_dataset(bars, LabelSpec(horizon=5))


FAST_MODELS = lambda: [
    EmpiricalFrequencyModel(),
    LogisticAlphaModel(),
    DecisionTreeModel(),
    GradientBoostingModel(n_estimators=60),
]


# -- labels --------------------------------------------------------------------


def test_labels_profit_and_forward_return_hand_computed():
    close = np.array([100.0, 101.0, 102.0, 99.0, 103.0, 104.0])
    labels = make_labels(close, close, close, LabelSpec(horizon=2))
    assert labels["fwd_return"].iloc[0] == pytest.approx(0.02)
    assert labels["profit_label"].iloc[0] == 1.0
    assert labels["fwd_return"].iloc[1] == pytest.approx(99 / 101 - 1)
    assert labels["profit_label"].iloc[1] == 0.0
    assert np.isnan(labels["fwd_return"].iloc[-1])  # incomplete future window
    assert np.isnan(labels["profit_label"].iloc[-2])


def test_labels_triple_barrier_target_stop_and_same_bar_conservative():
    spec = LabelSpec(horizon=3, target_pct=0.03, stop_pct=0.02)
    close = np.array([100.0, 100.0, 100.0, 100.0])
    # Target touched first.
    labels = make_labels(
        close, np.array([100, 104, 100, 100.0]), np.array([100, 99, 100, 100.0]), spec
    )
    assert labels["target_hit"].iloc[0] == 1.0
    # Stop touched first.
    labels = make_labels(
        close, np.array([100, 101, 104, 100.0]), np.array([100, 97, 100, 100.0]), spec
    )
    assert labels["target_hit"].iloc[0] == 0.0
    # Both barriers same bar -> conservative stop-first.
    labels = make_labels(
        close, np.array([100, 105, 100, 100.0]), np.array([100, 95, 100, 100.0]), spec
    )
    assert labels["target_hit"].iloc[0] == 0.0
    # Neither barrier -> 0.
    labels = make_labels(close, close * 1.01, close * 0.99, spec)
    assert labels["target_hit"].iloc[0] == 0.0


# -- features PIT ----------------------------------------------------------------


def test_features_point_in_time_truncation():
    bars = make_bars(n=300, seed=3)
    full = build_features(bars)
    truncated = build_features(bars.iloc[:200].copy())
    pd.testing.assert_frame_equal(full.iloc[:200], truncated, check_exact=False, atol=1e-12)
    # Appending a crash must not change earlier feature rows.
    crashed = bars.copy()
    crashed.loc[250:, "close"] *= 0.5
    crashed.loc[250:, "high"] *= 0.5
    crashed.loc[250:, "low"] *= 0.5
    pd.testing.assert_frame_equal(
        full.iloc[:250], build_features(crashed).iloc[:250], check_exact=False, atol=1e-12
    )


def test_dataset_drops_warmup_and_tail_without_filling():
    ds = make_dataset(instruments=2, n=200)
    assert ds.dropped["unlabelled_tail"] == 2 * 5
    assert ds.dropped["warmup_or_nan_feature"] > 0
    assert np.all(np.isfinite(ds.X))
    assert list(ds.decision_ts) == sorted(ds.decision_ts)


# -- splits: purge + embargo -------------------------------------------------------


def test_chronological_split_purges_label_overlap():
    ds = make_dataset(instruments=3, n=400)
    split = chronological_split(ds)
    cal_start = ds.decision_ts[split.calibration].min()
    hold_start = ds.decision_ts[split.holdout].min()
    # No train label window reaches the calibration boundary.
    assert (ds.label_end_ts[split.train] < cal_start).all()
    assert (ds.label_end_ts[split.calibration] < hold_start).all()
    assert ds.decision_ts[split.train].max() < cal_start <= ds.decision_ts[split.calibration].max()
    assert split.boundaries["purged_train"] > 0
    assert split.boundaries["embargo_steps"] == 5


# -- feature selection -------------------------------------------------------------


def test_feature_selection_drops_constant_and_collinear():
    rng = np.random.default_rng(0)
    n = 400
    signal = rng.normal(size=n)
    y = (signal + rng.normal(0, 0.5, n) > 0).astype(float)
    X = np.column_stack([signal, signal * 2.0, np.ones(n), rng.normal(size=n)])
    sel = select_features(X, y, ["signal", "signal_x2", "const", "noise"], top_k=3)
    assert "signal" in sel.selected
    assert sel.dropped["const"] == "constant_or_nonfinite"
    assert "signal_x2" in sel.dropped  # collinear with signal (VIF)
    assert sel.scores["signal"] > sel.scores["noise"]


# -- models ------------------------------------------------------------------------


def test_models_deterministic_and_serialisable():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(300, 4))
    y = (X[:, 0] - X[:, 1] + rng.normal(0, 0.5, 300) > 0).astype(float)
    for model in FAST_MODELS():
        model.fit(X, y)
        scores = model.predict_score(X)
        assert np.all((scores >= 0) & (scores <= 1))
        clone = model_from_dict(model.to_dict())
        np.testing.assert_array_equal(clone.predict_score(X), scores)
        twin = model_from_dict(model.to_dict())
        assert np.array_equal(twin.predict_score(X), scores)


def test_empirical_frequency_is_base_rate():
    model = EmpiricalFrequencyModel().fit(np.zeros((10, 2)), np.array([1, 0] * 5, dtype=float))
    assert model.predict_score(np.zeros((3, 2))).tolist() == [0.5, 0.5, 0.5]


def test_auc_known_values():
    y = np.array([0, 0, 1, 1], dtype=float)
    assert auc_score(y, np.array([0.1, 0.2, 0.8, 0.9])) == 1.0
    assert auc_score(y, np.array([0.9, 0.8, 0.2, 0.1])) == 0.0
    assert auc_score(y, np.array([0.5, 0.5, 0.5, 0.5])) == 0.5


# -- calibration ---------------------------------------------------------------------


def test_isotonic_monotonic_and_constant_score_base_rate():
    rng = np.random.default_rng(2)
    scores = rng.uniform(size=500)
    y = (rng.uniform(size=500) < scores).astype(float)
    cal = IsotonicCalibrator().fit(scores, y)
    grid = np.linspace(0, 1, 21)
    probs = cal.predict(grid)
    assert np.all(np.diff(probs) >= -1e-12)
    # Constant score calibrates to base rate, not a noise staircase.
    const = IsotonicCalibrator().fit(np.full(100, 0.5), np.array([1, 0] * 50, dtype=float))
    assert const.predict(np.array([0.5]))[0] == pytest.approx(0.5)
    platt_const = PlattCalibrator().fit(np.full(100, 0.5), np.array([1, 1, 0, 0] * 25, dtype=float))
    assert platt_const.predict(np.array([0.5]))[0] == pytest.approx(0.5)


def test_calibration_improves_brier_on_miscalibrated_scores():
    rng = np.random.default_rng(3)
    true_p = rng.uniform(0.05, 0.95, 2000)
    y = (rng.uniform(size=2000) < true_p).astype(float)
    overconfident = np.clip(0.5 + (true_p - 0.5) * 1.8, 0.001, 0.999)
    cal_scores, cal_y = overconfident[:1000], y[:1000]
    test_scores, test_y = overconfident[1000:], y[1000:]
    for calibrator in (IsotonicCalibrator(), PlattCalibrator()):
        calibrator.fit(cal_scores, cal_y)
        assert brier_score(test_y, calibrator.predict(test_scores)) < brier_score(
            test_y, test_scores
        )
        assert expected_calibration_error(test_y, calibrator.predict(test_scores)) < 0.05


def test_calibration_curve_shape():
    y = np.array([0, 1, 1, 0, 1], dtype=float)
    p = np.array([0.05, 0.15, 0.85, 0.95, 0.55])
    curve = calibration_curve(y, p, n_bins=10)
    assert len(curve) == 10
    assert sum(c["count"] for c in curve) == 5
    assert curve[0]["observed_frequency"] == 0.0
    assert curve[9]["observed_frequency"] == 0.0


# -- candidate evaluation / abstention ----------------------------------------------


def _stats():
    rng = np.random.default_rng(4)
    probs = rng.uniform(size=2000)
    returns = np.where(rng.uniform(size=2000) < probs, 0.04, -0.02) + rng.normal(0, 0.005, 2000)
    return fit_conditional_stats(probs, returns)


def test_candidate_separates_quantities_and_abstains_without_calibration():
    cost = CostPolicy()
    cand = evaluate_candidate(0.9, None, None, None, cost)
    assert cand["abstain"] and cand["abstain_reason"] == "no_calibrated_probability"
    assert cand["profit_probability"] is None
    assert cand["score"] == 0.9  # score exists, is not a probability
    assert cand["net_expected_return"] is None


def test_candidate_active_only_when_edge_clears_costs_and_ci():
    stats = _stats()
    cost = CostPolicy()
    strong = evaluate_candidate(0.9, 0.9, 0.4, stats, cost)
    assert not strong["abstain"]
    assert strong["expected_avg_profit"] > 0 > strong["expected_avg_loss"]
    assert strong["gross_expected_return"] > strong["net_expected_return"]
    assert strong["net_expected_return"] == pytest.approx(
        strong["gross_expected_return"] - cost.round_trip_fraction
    )
    weak = evaluate_candidate(0.4, 0.4, 0.1, stats, cost)
    assert weak["abstain"]
    missing = evaluate_candidate(0.0, None, None, stats, cost, features_complete=False)
    assert missing["abstain_reason"] == "incomplete_features"


def test_rank_candidates_abstained_unranked_last():
    stats = _stats()
    cost = CostPolicy()
    cands = [
        evaluate_candidate(0.9, 0.9, None, stats, cost),
        evaluate_candidate(0.8, 0.8, None, stats, cost),
        evaluate_candidate(0.3, 0.3, None, stats, cost),
    ]
    ranked = rank_candidates(cands)
    assert [c["rank"] for c in ranked] == [1, 2, None]
    assert ranked[0]["net_expected_return"] >= ranked[1]["net_expected_return"]


# -- end-to-end synthetic verification -------------------------------------------------


def test_planted_signal_recovered_with_calibration():
    # Larger panel: at 6x500 the holdout segment is too small for
    # stable calibration (ECE drift), which the engine reports
    # honestly via coverage/abstention rather than hiding.
    ds = make_dataset(planted=True, instruments=8, n=600)
    result = train_and_evaluate(ds, models=FAST_MODELS())
    null_brier = result["models"]["empirical_frequency"]["metrics"]["brier"]
    for name in ("logistic_regression", "gradient_boosting"):
        metrics = result["models"][name]["metrics"]
        assert metrics["auc_score"] > 0.60, name
        assert metrics["brier"] < null_brier - 0.01, name
        assert metrics["ece"] < 0.08, name
        assert metrics["deterministic_refit"], name
    assert result["recommended_algorithm"] != "empirical_frequency"
    assert result["calibration_available"]


def test_pure_noise_shows_no_spurious_edge():
    ds = make_dataset(planted=False)
    result = train_and_evaluate(ds, models=FAST_MODELS())
    null_brier = result["models"]["empirical_frequency"]["metrics"]["brier"]
    for name, entry in result["models"].items():
        metrics = entry["metrics"]
        assert metrics["auc_score"] < 0.60, name
        # No model beats the base-rate null model by a real margin.
        assert metrics["brier"] > null_brier - 0.01, name
    # Abstention dominates on noise for the recommended model.
    rec = result["models"][result["recommended_algorithm"]]["metrics"]
    assert rec["coverage"] < 0.35


def test_walk_forward_planted_beats_noise():
    planted = walk_forward_evaluate(make_dataset(planted=True))
    noise = walk_forward_evaluate(make_dataset(planted=False))
    assert planted["aggregate"]["folds_ok"] >= 3
    assert planted["aggregate"]["weighted_auc"] > 0.58
    assert noise["aggregate"]["weighted_auc"] < planted["aggregate"]["weighted_auc"] - 0.05
    assert noise["aggregate"]["weighted_coverage"] < 0.35


def test_predictor_roundtrip_and_missing_features_abstain():
    ds = make_dataset(planted=True, instruments=4, n=400)
    result = train_and_evaluate(ds, models=[LogisticAlphaModel()])
    artifact = result["models"]["logistic_regression"]["artifact"]
    predictor = AlphaPredictor(artifact)
    row = {
        name: float(ds.X[-1, ds.feature_names.index(name)])
        for name in artifact["selected_features"]
    }
    candidates = predictor.predict_candidates(
        [row, {**row, artifact["selected_features"][0]: None}]
    )
    assert candidates[0]["profit_probability"] is not None
    assert 0.0 <= candidates[0]["profit_probability"] <= 1.0
    assert candidates[0]["target_hit_probability"] is not None
    assert candidates[1]["abstain_reason"] == "incomplete_features"


def test_uncalibrated_artifact_never_emits_probability():
    ds = make_dataset(planted=True, instruments=4, n=400)
    config = AlphaConfig(min_calibration_samples=10**9)  # calibration unavailable
    result = train_and_evaluate(ds, config=config, models=[LogisticAlphaModel()])
    assert not result["calibration_available"]
    metrics = result["models"]["logistic_regression"]["metrics"]
    assert metrics["brier"] is None and metrics["coverage"] == 0.0
    predictor = AlphaPredictor(result["models"]["logistic_regression"]["artifact"])
    row = {name: 0.0 for name in predictor.selected_features}
    candidate = predictor.predict_candidates([row])[0]
    assert candidate["profit_probability"] is None
    assert candidate["abstain_reason"] == "no_calibrated_probability"
