"""Tests for the Statistical Engine (WO-MSP-0002 Stage 03).

Reference values are computed independently of the module: hand formulas
written out in the tests, published distribution table values, and
synthetic data with known generating coefficients. Mock/synthetic data
here verifies numerics only.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.engines import statistics as st


def ar1(n: int, rho: float, seed: int) -> np.ndarray:
    """Stationary AR(1) with unit variance, seeded."""
    rng = np.random.default_rng(seed)
    innovations = rng.normal(0.0, 1.0, n)
    x = np.empty(n)
    x[0] = innovations[0]
    for i in range(1, n):
        x[i] = rho * x[i - 1] + math.sqrt(1.0 - rho**2) * innovations[i]
    return x


# ---------------------------------------------------------------------------
# Special functions vs published table values
# ---------------------------------------------------------------------------


def test_normal_cdf_ppf_table_values():
    # z_{0.975} = 1.959963984540054 (standard normal table).
    assert st.normal_cdf(1.959963984540054) == pytest.approx(0.975, abs=1e-12)
    assert st.normal_cdf(0.0) == 0.5
    assert st.normal_ppf(0.975) == pytest.approx(1.959963984540054, abs=1e-9)
    assert st.normal_ppf(0.5) == pytest.approx(0.0, abs=1e-12)


def test_student_t_table_values():
    # t_{0.975, df=10} = 2.2281388519649385 -> two-sided p = 0.05.
    t_crit = 2.2281388519649385
    assert st.student_t_cdf(t_crit, 10) == pytest.approx(0.975, abs=1e-9)
    assert st.student_t_cdf(-t_crit, 10) == pytest.approx(0.025, abs=1e-9)
    assert 2.0 * (1.0 - st.student_t_cdf(t_crit, 10)) == pytest.approx(0.05, abs=1e-9)
    assert st.student_t_ppf(0.975, 10) == pytest.approx(t_crit, abs=1e-7)
    # t_{0.975, df=5} = 2.5705818366147395.
    assert st.student_t_cdf(2.5705818366147395, 5) == pytest.approx(0.975, abs=1e-9)
    assert st.student_t_cdf(0.0, 7) == 0.5


def test_chi2_sf_table_values():
    # Upper 5% points of chi-square from standard tables.
    assert st.chi2_sf(5.991464547107979, 2) == pytest.approx(0.05, abs=1e-9)
    assert st.chi2_sf(3.841458820694124, 1) == pytest.approx(0.05, abs=1e-9)
    assert st.chi2_sf(18.307038053275146, 10) == pytest.approx(0.05, abs=1e-9)
    assert st.chi2_sf(0.0, 4) == 1.0
    # df=2 survival is exactly exp(-x/2).
    assert st.chi2_sf(3.0, 2) == pytest.approx(math.exp(-1.5), abs=1e-12)


def test_incomplete_beta_gamma_identities():
    assert st.regularized_incomplete_beta(0.5, 2.0, 2.0) == pytest.approx(0.5)
    assert st.regularized_incomplete_beta(0.0, 2.0, 3.0) == 0.0
    assert st.regularized_incomplete_beta(1.0, 2.0, 3.0) == 1.0
    # Q(1, x) = exp(-x).
    assert st.regularized_gamma_q(1.0, 2.0) == pytest.approx(math.exp(-2.0), abs=1e-12)
    assert st.regularized_gamma_q(3.0, 0.0) == 1.0


# ---------------------------------------------------------------------------
# Descriptive / distribution
# ---------------------------------------------------------------------------

# Classic hand-computed sample: mean 5, sum of squared deviations 32.
CLASSIC = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]


def test_descriptive_hand_computed():
    result = st.descriptive(CLASSIC)
    assert result.n == 8
    assert result.mean == pytest.approx(5.0)
    assert result.median == pytest.approx(4.5)
    assert result.variance == pytest.approx(32.0 / 7.0)  # ddof=1
    assert result.stdev == pytest.approx(math.sqrt(32.0 / 7.0))
    assert result.min == 2.0
    assert result.max == 9.0
    assert result.q1 == pytest.approx(4.0)  # linear interpolation
    assert result.q3 == pytest.approx(5.5)
    # Population moments: m2=4, m3=42/8=5.25, m4=356/8=44.5.
    assert result.skewness == pytest.approx(5.25 / 4.0**1.5)
    assert result.excess_kurtosis == pytest.approx(44.5 / 16.0 - 3.0)
    assert result.sem == pytest.approx(math.sqrt(32.0 / 7.0) / math.sqrt(8))


def test_descriptive_single_and_constant():
    single = st.descriptive([3.5])
    assert single.n == 1
    assert single.stdev is None
    assert single.variance is None
    assert single.sem is None
    assert single.skewness is None
    constant = st.descriptive([2.0, 2.0, 2.0])
    assert constant.stdev == 0.0
    assert constant.skewness is None
    assert constant.excess_kurtosis is None


def test_distribution_analysis_hand_computed_jb():
    result = st.distribution_analysis(CLASSIC)
    skewness = 5.25 / 8.0
    excess_kurtosis = 44.5 / 16.0 - 3.0
    expected_jb = 8.0 / 6.0 * (skewness**2 + excess_kurtosis**2 / 4.0)
    assert result.jarque_bera_statistic == pytest.approx(expected_jb)
    assert result.jarque_bera_p_value == pytest.approx(math.exp(-expected_jb / 2.0))
    assert sorted(result.quantiles) == [1, 5, 25, 50, 75, 95, 99]
    assert result.quantiles[50] == pytest.approx(4.5)
    # mean 5, sample sd ~2.138: |9-5|=4 < 2sd~4.28, so no tail counts.
    assert result.count_beyond_2sigma == 0
    assert result.count_beyond_3sigma == 0


def test_distribution_analysis_normal_vs_skewed():
    rng = np.random.default_rng(2)
    normal = st.distribution_analysis(rng.normal(0.0, 1.0, 500))
    assert normal.jarque_bera_p_value > 0.05
    rng = np.random.default_rng(2)
    skewed = st.distribution_analysis(rng.exponential(1.0, 500))
    assert skewed.skewness > 1.0
    assert skewed.jarque_bera_p_value < 0.001
    assert skewed.fraction_beyond_3sigma > 0.0


# ---------------------------------------------------------------------------
# Correlation
# ---------------------------------------------------------------------------


def test_correlation_hand_computed():
    x = [1.0, 2.0, 3.0, 4.0, 5.0]
    y = [2.0, 4.0, 5.0, 4.0, 5.0]
    # By hand: Sxy=6, Sxx=10, Syy=6 -> r = 6/sqrt(60).
    expected_r = 6.0 / math.sqrt(60.0)
    result = st.correlation(x, y)
    assert result.coefficient == pytest.approx(expected_r)
    assert result.n == 5
    t_stat = expected_r * math.sqrt(3.0 / (1.0 - expected_r**2))
    expected_p = 2.0 * (1.0 - st.student_t_cdf(abs(t_stat), 3))
    assert result.p_value == pytest.approx(expected_p)
    # Fisher-z CI by hand.
    z = math.atanh(expected_r)
    se = 1.0 / math.sqrt(5 - 3)
    crit = 1.959963984540054
    assert result.ci_low == pytest.approx(math.tanh(z - crit * se))
    assert result.ci_high == pytest.approx(math.tanh(z + crit * se))


def test_correlation_perfect():
    result = st.correlation([1.0, 2.0, 3.0, 4.0], [3.0, 5.0, 7.0, 9.0])
    assert result.coefficient == pytest.approx(1.0)
    assert result.p_value == 0.0
    assert result.ci_low is None  # Fisher-z undefined at |r| = 1
    negative = st.correlation([1.0, 2.0, 3.0, 4.0], [9.0, 7.0, 5.0, 3.0])
    assert negative.coefficient == pytest.approx(-1.0)


def test_spearman_with_ties():
    # x ranks (average for the tie): [1, 2.5, 2.5, 4]; y ranks [1,2,3,4].
    rx = [1.0, 2.5, 2.5, 4.0]
    ry = [1.0, 2.0, 3.0, 4.0]
    mean_rx, mean_ry = sum(rx) / 4, sum(ry) / 4
    sxy = sum((a - mean_rx) * (b - mean_ry) for a, b in zip(rx, ry))
    sxx = sum((a - mean_rx) ** 2 for a in rx)
    syy = sum((b - mean_ry) ** 2 for b in ry)
    expected = sxy / math.sqrt(sxx * syy)
    result = st.correlation([1.0, 2.0, 2.0, 3.0], [10.0, 20.0, 30.0, 40.0], method="spearman")
    assert result.coefficient == pytest.approx(expected)
    assert result.ci_low is None  # no Fisher-z CI for Spearman


# ---------------------------------------------------------------------------
# Linear regression
# ---------------------------------------------------------------------------


def test_ols_exact_recovery_no_noise():
    rng = np.random.default_rng(0)
    x1 = rng.normal(0.0, 1.0, 100)
    x2 = rng.normal(0.0, 1.0, 100)
    y = 2.0 + 3.0 * x1 - 1.5 * x2
    result = st.linear_regression(np.column_stack([x1, x2]), y, feature_names=["x1", "x2"])
    assert result.feature_names == ["intercept", "x1", "x2"]
    assert result.coefficients == pytest.approx([2.0, 3.0, -1.5], abs=1e-9)
    assert result.r_squared == pytest.approx(1.0, abs=1e-12)
    assert result.residual_stdev == pytest.approx(0.0, abs=1e-9)
    assert result.df_resid == 97
    assert result.rank == 3


def test_ols_noisy_recovery_and_inference():
    rng = np.random.default_rng(1)
    n = 200
    x1 = rng.normal(0.0, 1.0, n)
    x2 = rng.normal(0.0, 1.0, n)
    y = 2.0 + 3.0 * x1 - 1.5 * x2 + rng.normal(0.0, 0.1, n)
    result = st.linear_regression(np.column_stack([x1, x2]), y)
    assert result.coefficients == pytest.approx([2.0, 3.0, -1.5], abs=0.05)
    assert all(se > 0 for se in result.std_errors)
    assert all(se > 0 for se in result.hac_std_errors)
    assert result.p_values[1] < 0.001
    assert result.hac_p_values[1] < 0.001
    # Default HAC lag: floor(4 * (200/100)**(2/9)) = floor(4.66) = 4.
    assert result.hac_lags == 4
    assert result.r_squared > 0.99
    assert result.adjusted_r_squared < result.r_squared
    assert result.condition_number > 1.0


def test_ols_hac_se_larger_with_autocorrelated_errors():
    # Persistent regressor + strongly autocorrelated errors: classical SE
    # understates uncertainty, HAC must be materially larger.
    x = ar1(500, 0.95, seed=9)
    errors = ar1(500, 0.9, seed=10)
    y = 1.0 + 2.0 * x + errors
    result = st.linear_regression(x, y)
    assert result.hac_std_errors[1] > 1.5 * result.std_errors[1]


def test_ols_rank_deficiency_flagged():
    rng = np.random.default_rng(0)
    x1 = rng.normal(0.0, 1.0, 50)
    x2 = 2.0 * x1  # perfect multicollinearity
    y = 1.0 + x1
    with pytest.raises(ValueError, match="rank deficient"):
        st.linear_regression(np.column_stack([x1, x2]), y)


def test_vif_orthogonal_and_collinear():
    orthogonal_a = np.array([1.0, -1.0, 1.0, -1.0] * 25)
    orthogonal_b = np.array([1.0, 1.0, -1.0, -1.0] * 25)
    vifs = st.variance_inflation_factors(np.column_stack([orthogonal_a, orthogonal_b]))
    assert vifs == pytest.approx([1.0, 1.0], abs=1e-9)

    rng = np.random.default_rng(0)
    x1 = rng.normal(0.0, 1.0, 200)
    x2 = 2.0 * x1 + rng.normal(0.0, 0.01, 200)  # near-collinear
    vifs = st.variance_inflation_factors(np.column_stack([x1, x2]))
    assert all(v > 100.0 for v in vifs)

    exact = st.variance_inflation_factors(np.column_stack([x1, 2.0 * x1]))
    assert all(math.isinf(v) for v in exact)


def test_ols_no_intercept():
    x = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    y = 2.5 * x
    result = st.linear_regression(x, y, add_intercept=False)
    assert result.feature_names == ["x1"]
    assert result.coefficients == pytest.approx([2.5], abs=1e-12)
    assert result.r_squared == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Logistic regression
# ---------------------------------------------------------------------------


def test_logistic_recovers_generating_coefficients():
    rng = np.random.default_rng(42)
    n = 2000
    X = rng.normal(0.0, 1.0, (n, 2))
    eta = -0.5 + 1.2 * X[:, 0] - 0.8 * X[:, 1]
    p = 1.0 / (1.0 + np.exp(-eta))
    y = (rng.random(n) < p).astype(float)
    result = st.logistic_regression(X, y)
    assert result.converged
    assert not result.perfect_separation
    assert result.coefficients == pytest.approx([-0.5, 1.2, -0.8], abs=0.25)
    assert all(se > 0 for se in result.std_errors)
    assert result.p_values[1] < 0.001
    assert result.log_likelihood > result.null_log_likelihood
    assert 0.0 < result.mcfadden_pseudo_r2 < 1.0


def test_logistic_perfect_separation_flagged():
    x = np.linspace(-2.0, 2.0, 41)
    x = x[x != 0.0]
    y = (x > 0).astype(float)
    result = st.logistic_regression(x, y)
    assert result.perfect_separation
    assert not result.converged
    assert all(math.isfinite(c) for c in result.coefficients)
    # With L2 penalty the estimate is finite and converges.
    penalized = st.logistic_regression(x, y, l2=1.0)
    assert penalized.perfect_separation
    assert penalized.converged
    assert all(math.isfinite(c) for c in penalized.coefficients)
    assert penalized.coefficients[1] > 0


# ---------------------------------------------------------------------------
# Hypothesis tests
# ---------------------------------------------------------------------------


def test_one_sample_t_hand_computed():
    result = st.one_sample_t(CLASSIC, mu0=4.0)
    # mean 5, s = sqrt(32/7), n = 8.
    expected_t = (5.0 - 4.0) / (math.sqrt(32.0 / 7.0) / math.sqrt(8))
    assert result.statistic == pytest.approx(expected_t)
    assert result.df == 7
    assert result.effect_size == pytest.approx(1.0 / math.sqrt(32.0 / 7.0))
    assert result.ci_low < 5.0 < result.ci_high


def test_two_sample_t_welch_hand_computed():
    x = [5.0, 7.0, 6.0, 8.0, 7.0]
    y = [3.0, 4.0, 5.0, 4.0]
    # By hand: mean_x=6.6, var_x=1.3; mean_y=4.0, var_y=2/3.
    mean_x, var_x, n1 = 6.6, 1.3, 5
    mean_y, var_y, n2 = 4.0, 2.0 / 3.0, 4
    expected_se = math.sqrt(var_x / n1 + var_y / n2)
    expected_t = (mean_x - mean_y) / expected_se
    expected_df = (var_x / n1 + var_y / n2) ** 2 / (
        (var_x / n1) ** 2 / (n1 - 1) + (var_y / n2) ** 2 / (n2 - 1)
    )
    result = st.two_sample_t(x, y)  # Welch default
    assert result.statistic == pytest.approx(expected_t)
    assert result.df == pytest.approx(expected_df)
    assert result.estimate == pytest.approx(2.6)
    assert result.p_value < 0.05
    pooled = st.two_sample_t(x, y, equal_var=True)
    assert pooled.df == 7
    pooled_var = ((n1 - 1) * var_x + (n2 - 1) * var_y) / (n1 + n2 - 2)
    expected_pooled_t = 2.6 / math.sqrt(pooled_var * (1.0 / n1 + 1.0 / n2))
    assert pooled.statistic == pytest.approx(expected_pooled_t)


def test_paired_t_hand_computed():
    x = [10.0, 12.0, 9.0, 14.0, 11.0]
    y = [9.0, 10.0, 9.0, 11.0, 10.0]
    diffs = [1.0, 2.0, 0.0, 3.0, 1.0]
    mean_d = sum(diffs) / 5  # 1.4
    var_d = sum((d - mean_d) ** 2 for d in diffs) / 4
    expected_t = mean_d / (math.sqrt(var_d) / math.sqrt(5))
    result = st.paired_t(x, y)
    assert result.statistic == pytest.approx(expected_t)
    assert result.df == 4
    assert result.estimate == pytest.approx(mean_d)


def test_proportion_z_hand_computed():
    result = st.proportion_z(60, 100, 0.5)
    # z = (0.6 - 0.5) / sqrt(0.25/100) = 2.0 exactly.
    assert result.statistic == pytest.approx(2.0)
    assert result.p_value == pytest.approx(0.04550026389635842, abs=1e-9)
    assert result.df is None
    assert result.ci_low < 0.6 < result.ci_high  # Wilson interval
    assert 0.0 <= result.ci_low and result.ci_high <= 1.0


def test_newey_west_mean_autocorrelated_vs_white_noise():
    autocorrelated = ar1(2000, 0.9, seed=7)
    result = st.newey_west_mean_test(autocorrelated)
    # Positive autocorrelation must inflate the HAC SE vs iid.
    assert result.hac_standard_error > 1.5 * result.iid_standard_error
    assert result.lags == 7  # floor(4 * (2000/100)**(2/9)) = floor(7.78)

    rng = np.random.default_rng(11)
    white = st.newey_west_mean_test(rng.normal(0.0, 1.0, 2000))
    ratio = white.hac_standard_error / white.iid_standard_error
    assert 0.8 < ratio < 1.25


def test_newey_west_lag_rule():
    assert st.newey_west_lag(100) == 4
    assert st.newey_west_lag(200) == 4
    assert st.newey_west_lag(2000) == 7


# ---------------------------------------------------------------------------
# Confidence intervals / bootstrap
# ---------------------------------------------------------------------------


def test_confidence_interval_mean_methods():
    rng = np.random.default_rng(3)
    sample = rng.normal(5.0, 2.0, 200)
    mean = float(sample.mean())
    stdev = float(sample.std(ddof=1))
    t_ci = st.confidence_interval_mean(sample, method="t")
    crit = st.student_t_ppf(0.975, 199)
    assert t_ci.ci_low == pytest.approx(mean - crit * stdev / math.sqrt(200))
    assert t_ci.ci_high == pytest.approx(mean + crit * stdev / math.sqrt(200))
    assert t_ci.df == 199

    hac_ci = st.confidence_interval_mean(ar1(1000, 0.9, seed=5) + 1.0, method="hac")
    iid_ci = st.confidence_interval_mean(ar1(1000, 0.9, seed=5) + 1.0, method="t")
    assert (hac_ci.ci_high - hac_ci.ci_low) > (iid_ci.ci_high - iid_ci.ci_low)

    boot_ci = st.confidence_interval_mean(sample, method="bootstrap", seed=42)
    assert boot_ci.ci_low < 5.0 < boot_ci.ci_high


def test_bootstrap_deterministic_and_covers_true_mean():
    rng = np.random.default_rng(3)
    sample = rng.normal(5.0, 2.0, 200)
    first = st.bootstrap_ci(sample, seed=42)
    second = st.bootstrap_ci(sample, seed=42)
    assert first == second  # deterministic given seed
    assert first.estimate == pytest.approx(float(sample.mean()))
    assert first.ci_low < 5.0 < first.ci_high
    assert first.bootstrap_se > 0
    # Bootstrap SE should be close to the classical sem = s/sqrt(n).
    classical_sem = float(sample.std(ddof=1)) / math.sqrt(200)
    assert first.bootstrap_se == pytest.approx(classical_sem, rel=0.15)


def test_bootstrap_median_and_callable():
    rng = np.random.default_rng(3)
    sample = rng.normal(5.0, 2.0, 200)
    median_ci = st.bootstrap_ci(sample, statistic="median", seed=1)
    assert median_ci.estimate == pytest.approx(float(np.median(sample)))
    assert median_ci.ci_low < median_ci.estimate < median_ci.ci_high
    trimmed = st.bootstrap_ci(
        sample, statistic=lambda v: float(np.mean(np.sort(v)[10:-10])), seed=1
    )
    assert trimmed.ci_low < trimmed.estimate < trimmed.ci_high


def test_block_bootstrap_wider_on_autocorrelated_series():
    series = ar1(1000, 0.9, seed=5)
    iid = st.bootstrap_ci(series, seed=42)
    block = st.bootstrap_ci(series, seed=42, block_length=20)
    assert (block.ci_high - block.ci_low) > 1.5 * (iid.ci_high - iid.ci_low)
    assert block.bootstrap_se > iid.bootstrap_se


# ---------------------------------------------------------------------------
# Multiple testing
# ---------------------------------------------------------------------------


def test_multiple_testing_hand_checked():
    p_values = [0.01, 0.04, 0.03, 0.005]
    bonferroni = st.multiple_testing(p_values, method="bonferroni", alpha=0.05)
    assert bonferroni.adjusted_p_values == pytest.approx([0.04, 0.16, 0.12, 0.02])
    assert bonferroni.reject == [True, False, False, True]
    assert bonferroni.n_rejected == 2

    # Sorted p: .005, .01, .03, .04 -> Holm adj sorted: .02, .03, .06, .06.
    holm = st.multiple_testing(p_values, method="holm", alpha=0.05)
    assert holm.adjusted_p_values == pytest.approx([0.03, 0.06, 0.06, 0.02])
    assert holm.reject == [True, False, False, True]

    # BH adj sorted: .02, .02, .04, .04.
    bh = st.multiple_testing(p_values, method="bh", alpha=0.05)
    assert bh.adjusted_p_values == pytest.approx([0.02, 0.04, 0.04, 0.02])
    assert bh.reject == [True, True, True, True]

    # Adjusted values are capped at 1.
    capped = st.multiple_testing([0.9, 0.95], method="bonferroni")
    assert capped.adjusted_p_values == pytest.approx([1.0, 1.0])


# ---------------------------------------------------------------------------
# Parameter sensitivity
# ---------------------------------------------------------------------------


def test_parameter_sensitivity_quadratic():
    def func(params):
        return params["a"] ** 2 + params["b"]

    result = st.parameter_sensitivity(
        func,
        base_params={"a": 2.0, "b": 1.0},
        variations={"a": [1.0, 2.0, 3.0], "b": [0.0, 2.0]},
    )
    assert result.base_result == pytest.approx(5.0)
    rows_a = [row for row in result.rows if row.parameter == "a"]
    assert [row.result for row in rows_a] == pytest.approx([2.0, 5.0, 10.0])
    assert [row.delta_from_base for row in rows_a] == pytest.approx([-3.0, 0.0, 5.0])
    # Elasticity at a=3: ((10-5)/5) / ((3-2)/2) = 2.0; undefined at a=base.
    assert rows_a[2].elasticity == pytest.approx(2.0)
    assert rows_a[1].elasticity is None
    summary_a = result.summaries["a"]
    assert summary_a.result_range == pytest.approx(8.0)
    assert summary_a.min_result == pytest.approx(2.0)
    assert summary_a.max_result == pytest.approx(10.0)
    assert result.summaries["b"].result_range == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# Walk-forward splits / purging
# ---------------------------------------------------------------------------


def test_walk_forward_splits_boundaries_and_embargo():
    folds = st.walk_forward_splits(100, train_size=50, test_size=10, step=10, embargo=5)
    assert len(folds) == 4
    expected = [
        (0, 50, 55, 65),
        (10, 60, 65, 75),
        (20, 70, 75, 85),
        (30, 80, 85, 95),
    ]
    for (train_idx, test_idx), (tr_lo, tr_hi, te_lo, te_hi) in zip(folds, expected):
        assert train_idx[0] == tr_lo and train_idx[-1] == tr_hi - 1
        assert test_idx[0] == te_lo and test_idx[-1] == te_hi - 1
        # Embargo respected: no train index >= test start - embargo.
        assert train_idx.max() < test_idx.min() - 5
        assert len(train_idx) == 50 and len(test_idx) == 10


def test_walk_forward_default_step():
    folds = st.walk_forward_splits(60, train_size=30, test_size=10)
    assert len(folds) == 3
    assert folds[0][1][0] == 30
    assert folds[1][0][0] == 10  # step defaults to test_size
    assert folds[2][1][-1] == 59


def test_purge_overlaps():
    train_idx = np.arange(50)
    test_idx = np.arange(55, 65)
    # Label horizon 10: keep i with i + 10 < 55, i.e. i <= 44.
    purged = st.purge_overlaps(train_idx, test_idx, label_horizon=10)
    assert purged.max() == 44
    assert len(purged) == 45
    # Horizon 0 with an embargo gap purges nothing.
    assert len(st.purge_overlaps(train_idx, test_idx, label_horizon=0)) == 50
    # Horizon reaching exactly the test start overlaps (inclusive label).
    purged5 = st.purge_overlaps(train_idx, test_idx, label_horizon=5)
    assert purged5.max() == 49  # 49 + 5 = 54 < 55, kept
    purged6 = st.purge_overlaps(train_idx, test_idx, label_horizon=6)
    assert purged6.max() == 48  # 49 + 6 = 55 overlaps test start


# ---------------------------------------------------------------------------
# Autocorrelation / Ljung-Box
# ---------------------------------------------------------------------------


def test_autocorrelation_hand_computed():
    # x=[1,2,3,4], demeaned [-1.5,-0.5,0.5,1.5], denom 5.
    # r1 = (0.75 - 0.25 + 0.75)/5 = 0.25; r2 = (-0.75 - 0.75)/5 = -0.3.
    result = st.autocorrelation([1.0, 2.0, 3.0, 4.0], max_lag=2)
    assert result.acf == pytest.approx([0.25, -0.3])
    # Q = 4*6*(0.25^2/3 + 0.3^2/2) = 1.58; chi2 df=2 sf = exp(-Q/2).
    assert result.ljung_box_statistic == pytest.approx(1.58)
    assert result.ljung_box_df == 2
    assert result.ljung_box_p_value == pytest.approx(math.exp(-1.58 / 2.0))


def test_autocorrelation_ar1_vs_white_noise():
    result = st.autocorrelation(ar1(1000, 0.8, seed=4), max_lag=5)
    assert result.acf[0] == pytest.approx(0.8, abs=0.1)
    assert result.acf[1] == pytest.approx(0.64, abs=0.15)
    assert result.ljung_box_p_value < 0.001

    rng = np.random.default_rng(0)
    white = st.autocorrelation(rng.normal(0.0, 1.0, 500), max_lag=10)
    assert white.ljung_box_p_value > 0.05


# ---------------------------------------------------------------------------
# Degenerate / insufficient input raises ValueError
# ---------------------------------------------------------------------------


def test_degenerate_inputs_raise():
    with pytest.raises(ValueError):
        st.descriptive([])
    with pytest.raises(ValueError):
        st.descriptive([1.0, float("nan"), 3.0])
    with pytest.raises(ValueError):  # constant x: correlation undefined
        st.correlation([1.0, 1.0, 1.0, 1.0], [1.0, 2.0, 3.0, 4.0])
    with pytest.raises(ValueError):  # n too small for correlation p-value
        st.correlation([1.0, 2.0], [3.0, 4.0])
    with pytest.raises(ValueError):  # length mismatch
        st.correlation([1.0, 2.0, 3.0], [1.0, 2.0])
    with pytest.raises(ValueError):  # constant series distribution
        st.distribution_analysis([2.0, 2.0, 2.0, 2.0])
    with pytest.raises(ValueError):  # n <= p in OLS
        st.linear_regression([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]], [1.0, 2.0, 3.0])
    with pytest.raises(ValueError):  # non-binary y in logistic
        st.logistic_regression(
            np.random.default_rng(0).normal(size=(20, 1)),
            np.array([0.0, 1.0, 2.0] * 6 + [0.0, 1.0]),
        )
    with pytest.raises(ValueError):  # single class in logistic
        st.logistic_regression(np.random.default_rng(0).normal(size=(20, 1)), np.ones(20))
    with pytest.raises(ValueError):  # constant series t-test
        st.one_sample_t([3.0, 3.0, 3.0])
    with pytest.raises(ValueError):  # invalid proportion inputs
        st.proportion_z(11, 10, 0.5)
    with pytest.raises(ValueError):
        st.proportion_z(5, 10, 1.0)
    with pytest.raises(ValueError):  # block longer than series
        st.bootstrap_ci([1.0, 2.0, 3.0], block_length=4)
    with pytest.raises(ValueError):  # p-value out of range
        st.multiple_testing([0.05, 1.2])
    with pytest.raises(ValueError):  # no fold fits
        st.walk_forward_splits(40, train_size=30, test_size=10, embargo=5)
    with pytest.raises(ValueError):  # unknown sensitivity parameter
        st.parameter_sensitivity(lambda p: p["a"], {"a": 1.0}, {"typo": [2.0]})
    with pytest.raises(ValueError):  # constant series autocorrelation
        st.autocorrelation([1.0, 1.0, 1.0, 1.0])
    with pytest.raises(ValueError):  # invalid alpha
        st.one_sample_t([1.0, 2.0, 3.0], alpha=1.5)
