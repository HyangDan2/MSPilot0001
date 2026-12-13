"""Statistical Engine (WO-MSP-0002 Stage 03) — pure statistical functions.

All functions are pure: they take numpy arrays / lists (and scalars) and
return dataclasses with explicit fields. Insufficient or degenerate input
raises ``ValueError`` with a clear message; no number is ever fabricated
to fill a gap (undefined quantities are reported as ``None`` where the
result type allows it, and raise where it does not).

Interpretation limits — read before using any result for a trading or
research decision:

* **Statistical significance is not economic profitability.** A small
  p-value says an effect is distinguishable from the null under the
  model's assumptions; it says nothing about whether the effect survives
  transaction costs, slippage, capacity limits, or regime change.
* **Dependence invalidates iid standard errors.** Financial time series
  are autocorrelated and heteroskedastic, so classical (iid) standard
  errors, t-tests, and confidence intervals are typically too optimistic.
  This module therefore provides Newey-West HAC standard errors/tests
  (``linear_regression`` HAC columns, ``newey_west_mean_test``,
  ``confidence_interval_mean(method="hac")``) and dependence-aware
  moving-block bootstrap (``bootstrap_ci(..., block_length=...)``).
  Prefer those for time-ordered data; the iid variants are kept for
  genuinely independent samples and as a comparison baseline.
* **Mock-data results verify numerics only.** Running these functions on
  Mock/synthetic data checks that the arithmetic is right; it is not
  evidence about any real market, instrument, or strategy.

Numerical methods (numpy + ``math`` only, no scipy):

* Normal CDF via ``math.erf``; normal quantile by bisection on the CDF.
* Student-t CDF / two-sided p-values via the regularized incomplete beta
  function, evaluated with a continued fraction (Lentz's algorithm, as in
  Numerical Recipes ``betacf``). t quantiles by bisection on the CDF.
* Chi-square survival via the regularized upper incomplete gamma
  function: power series for ``x < a + 1``, continued fraction otherwise
  (Numerical Recipes ``gser``/``gcf``).
* OLS via ``numpy.linalg.lstsq``; logistic regression via IRLS/Newton
  with step-halving; Newey-West HAC with the Bartlett kernel.
* Bootstrap uses ``numpy.random.default_rng(seed)`` and is deterministic
  for a fixed seed.

Conventions: skewness is the population-moment coefficient
``m3 / m2**1.5`` and excess kurtosis is ``m4 / m2**2 - 3`` (not
bias-corrected), so the Jarque-Bera statistic is exactly
``n/6 * (skewness**2 + excess_kurtosis**2 / 4)`` from the reported
values. Quantiles use linear interpolation (numpy default). Sample
variance/stdev use ``ddof=1``. All p-values are two-sided unless stated.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

SPEC_VERSION = "statistics-1.0.0"

__all__ = [
    "SPEC_VERSION",
    "AutocorrelationResult",
    "BootstrapResult",
    "ConfidenceIntervalResult",
    "CorrelationResult",
    "DescriptiveResult",
    "DistributionResult",
    "HypothesisTestResult",
    "LinearRegressionResult",
    "LogisticRegressionResult",
    "MultipleTestingResult",
    "NeweyWestMeanResult",
    "SensitivityResult",
    "autocorrelation",
    "bootstrap_ci",
    "chi2_sf",
    "confidence_interval_mean",
    "correlation",
    "descriptive",
    "distribution_analysis",
    "linear_regression",
    "logistic_regression",
    "long_run_variance",
    "multiple_testing",
    "newey_west_lag",
    "newey_west_mean_test",
    "normal_cdf",
    "normal_ppf",
    "one_sample_t",
    "paired_t",
    "parameter_sensitivity",
    "proportion_z",
    "purge_overlaps",
    "regularized_gamma_q",
    "regularized_incomplete_beta",
    "student_t_cdf",
    "student_t_ppf",
    "two_sample_t",
    "variance_inflation_factors",
    "vif",
    "walk_forward_splits",
]


# ---------------------------------------------------------------------------
# Special functions (no scipy)
# ---------------------------------------------------------------------------


def normal_cdf(z: float) -> float:
    """Standard normal CDF Φ(z), via ``math.erf``."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def normal_ppf(p: float) -> float:
    """Standard normal quantile (inverse CDF) by bisection on ``normal_cdf``."""
    if not 0.0 < p < 1.0:
        raise ValueError(f"normal_ppf requires 0 < p < 1, got {p}")
    lo, hi = -40.0, 40.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if normal_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz's method)."""
    max_iter = 500
    eps = 3e-14
    fp_min = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fp_min:
        d = fp_min
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fp_min:
            d = fp_min
        c = 1.0 + aa / c
        if abs(c) < fp_min:
            c = fp_min
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fp_min:
            d = fp_min
        c = 1.0 + aa / c
        if abs(c) < fp_min:
            c = fp_min
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    """Regularized incomplete beta I_x(a, b) in [0, 1]."""
    if a <= 0 or b <= 0:
        raise ValueError(f"incomplete beta requires a, b > 0, got a={a}, b={b}")
    if not 0.0 <= x <= 1.0:
        raise ValueError(f"incomplete beta requires 0 <= x <= 1, got x={x}")
    if x == 0.0 or x == 1.0:
        return float(x)
    log_bt = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    bt = math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        result = bt * _beta_continued_fraction(a, b, x) / a
    else:
        result = 1.0 - bt * _beta_continued_fraction(b, a, 1.0 - x) / b
    return min(1.0, max(0.0, result))


def student_t_cdf(t: float, df: float) -> float:
    """Student-t CDF with ``df`` degrees of freedom."""
    if df <= 0:
        raise ValueError(f"student_t_cdf requires df > 0, got {df}")
    if t == 0.0:
        return 0.5
    x = df / (df + t * t)
    ib = regularized_incomplete_beta(x, 0.5 * df, 0.5)
    return 1.0 - 0.5 * ib if t > 0 else 0.5 * ib


def _student_t_two_sided_p(t: float, df: float) -> float:
    """P(|T_df| >= |t|), computed directly to avoid cancellation."""
    if df <= 0:
        raise ValueError(f"student-t p-value requires df > 0, got {df}")
    if math.isinf(t):
        return 0.0
    x = df / (df + t * t)
    return regularized_incomplete_beta(x, 0.5 * df, 0.5)


def student_t_ppf(p: float, df: float) -> float:
    """Student-t quantile by bisection on ``student_t_cdf``."""
    if df <= 0:
        raise ValueError(f"student_t_ppf requires df > 0, got {df}")
    if not 0.0 < p < 1.0:
        raise ValueError(f"student_t_ppf requires 0 < p < 1, got {p}")
    if p == 0.5:
        return 0.0
    lo, hi = -1.0, 1.0
    while student_t_cdf(lo, df) > p:
        lo *= 2.0
    while student_t_cdf(hi, df) < p:
        hi *= 2.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if student_t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def regularized_gamma_q(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) = Γ(a, x) / Γ(a).

    Power series for the lower function P when ``x < a + 1`` (then
    Q = 1 - P); continued fraction for Q directly otherwise.
    """
    if a <= 0:
        raise ValueError(f"incomplete gamma requires a > 0, got a={a}")
    if x < 0:
        raise ValueError(f"incomplete gamma requires x >= 0, got x={x}")
    if x == 0.0:
        return 1.0
    eps = 3e-14
    fp_min = 1e-300
    log_factor = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1.0:
        # Series for P(a, x).
        ap = a
        term = 1.0 / a
        total = term
        for _ in range(1000):
            ap += 1.0
            term *= x / ap
            total += term
            if abs(term) < abs(total) * eps:
                break
        result = 1.0 - total * math.exp(log_factor)
    else:
        # Continued fraction for Q(a, x).
        b = x + 1.0 - a
        c = 1.0 / fp_min
        d = 1.0 / b if b != 0.0 else 1.0 / fp_min
        h = d
        for i in range(1, 1000):
            an = -i * (i - a)
            b += 2.0
            d = an * d + b
            if abs(d) < fp_min:
                d = fp_min
            c = b + an / c
            if abs(c) < fp_min:
                c = fp_min
            d = 1.0 / d
            delta = d * c
            h *= delta
            if abs(delta - 1.0) < eps:
                break
        result = math.exp(log_factor) * h
    return min(1.0, max(0.0, result))


def chi2_sf(x: float, df: float) -> float:
    """Chi-square survival function P(Χ²_df >= x)."""
    if df <= 0:
        raise ValueError(f"chi2_sf requires df > 0, got {df}")
    if x < 0:
        raise ValueError(f"chi2_sf requires x >= 0, got {x}")
    return regularized_gamma_q(0.5 * df, 0.5 * x)


# ---------------------------------------------------------------------------
# Input validation helpers
# ---------------------------------------------------------------------------


def _as_1d(values, name: str, min_n: int = 1) -> np.ndarray:
    try:
        arr = np.asarray(values, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a numeric 1-D array/list: {exc}") from exc
    if arr.ndim != 1:
        raise ValueError(f"{name} must be 1-D, got shape {arr.shape}")
    if arr.size < min_n:
        raise ValueError(f"{name} requires at least {min_n} observations, got {arr.size}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite values (no NaN/inf)")
    return arr


def _validate_alpha(alpha: float) -> float:
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    return float(alpha)


def _validate_int(value, name: str, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        # Module contract: all invalid input raises ValueError.
        raise ValueError(f"{name} must be an integer, got {value!r}")  # noqa: TRY004
    value = int(value)
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value}")
    return value


def _as_design(X, y, feature_names) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Validate a feature matrix / target pair; 1-D X is one feature."""
    try:
        x_arr = np.asarray(X, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"X must be a numeric array: {exc}") from exc
    if x_arr.ndim == 1:
        x_arr = x_arr.reshape(-1, 1)
    elif x_arr.ndim != 2:
        raise ValueError(f"X must be 1-D (one feature) or 2-D, got shape {x_arr.shape}")
    y_arr = _as_1d(y, "y", min_n=1)
    if x_arr.shape[0] != y_arr.size:
        raise ValueError(
            f"X and y length mismatch: X has {x_arr.shape[0]} rows, y has {y_arr.size}"
        )
    if x_arr.shape[1] < 1:
        raise ValueError("X must have at least one feature column")
    if not np.all(np.isfinite(x_arr)):
        raise ValueError("X must contain only finite values (no NaN/inf)")
    n_features = x_arr.shape[1]
    if feature_names is None:
        names = [f"x{i + 1}" for i in range(n_features)]
    else:
        names = [str(name) for name in feature_names]
        if len(names) != n_features:
            raise ValueError(
                f"feature_names has {len(names)} entries but X has {n_features} features"
            )
    return x_arr, y_arr, names


def newey_west_lag(n: int) -> int:
    """Default Newey-West lag: ``floor(4 * (n/100)**(2/9))``, capped at n-1.

    This is the common rule-of-thumb bandwidth (Newey & West 1994 style
    plug-in exponent). It is a heuristic, not an optimal bandwidth for any
    particular series; pass an explicit lag when the dependence horizon
    is known.
    """
    n = _validate_int(n, "n", minimum=1)
    lag = math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0))
    return max(0, min(lag, n - 1))


def _resolve_lags(lags, n: int) -> int:
    if lags is None:
        return newey_west_lag(n)
    return _validate_int(lags, "lags", minimum=0, maximum=n - 1)


def _long_run_variance(arr: np.ndarray, lags: int) -> float:
    """Newey-West long-run variance (Bartlett kernel, 1/n autocovariances)."""
    n = arr.size
    centered = arr - arr.mean()
    lrv = float(centered @ centered) / n
    for j in range(1, lags + 1):
        weight = 1.0 - j / (lags + 1.0)
        gamma_j = float(centered[j:] @ centered[:-j]) / n
        lrv += 2.0 * weight * gamma_j
    # Bartlett-kernel estimator is positive semidefinite in exact
    # arithmetic; clip only floating-point dust below zero.
    return max(lrv, 0.0)


def long_run_variance(x, lags: int | None = None) -> float:
    """Newey-West long-run variance of a series (Bartlett kernel).

    ``lags=None`` uses :func:`newey_west_lag`. The variance of the sample
    mean under dependence is ``long_run_variance(x) / n``.
    """
    arr = _as_1d(x, "x", min_n=2)
    return _long_run_variance(arr, _resolve_lags(lags, arr.size))


# ---------------------------------------------------------------------------
# 1. Descriptive statistics
# ---------------------------------------------------------------------------


@dataclass
class DescriptiveResult:
    n: int
    mean: float
    median: float
    stdev: float | None  # sample stdev (ddof=1); None when n == 1
    variance: float | None  # sample variance (ddof=1); None when n == 1
    min: float
    max: float
    q1: float
    q3: float
    skewness: float | None  # population-moment m3/m2**1.5; None if constant
    excess_kurtosis: float | None  # m4/m2**2 - 3; None if constant
    sem: float | None  # stdev / sqrt(n); None when n == 1


def _skew_kurtosis(arr: np.ndarray) -> tuple[float | None, float | None]:
    centered = arr - arr.mean()
    m2 = float(np.mean(centered**2))
    if m2 == 0.0:
        return None, None
    m3 = float(np.mean(centered**3))
    m4 = float(np.mean(centered**4))
    return m3 / m2**1.5, m4 / m2**2 - 3.0


def descriptive(x) -> DescriptiveResult:
    """Descriptive statistics for a 1-D sample.

    ``stdev``/``variance`` are sample estimates (ddof=1) and are ``None``
    for n=1. Skewness/excess kurtosis are population-moment coefficients
    (see module docstring) and are ``None`` for a constant series, where
    they are undefined (0/0) rather than zero.
    """
    arr = _as_1d(x, "x", min_n=1)
    n = int(arr.size)
    if n >= 2:
        variance = float(np.var(arr, ddof=1))
        stdev = math.sqrt(variance)
        sem = stdev / math.sqrt(n)
    else:
        variance = stdev = sem = None
    skewness, excess_kurtosis = _skew_kurtosis(arr)
    return DescriptiveResult(
        n=n,
        mean=float(arr.mean()),
        median=float(np.median(arr)),
        stdev=stdev,
        variance=variance,
        min=float(arr.min()),
        max=float(arr.max()),
        q1=float(np.quantile(arr, 0.25)),
        q3=float(np.quantile(arr, 0.75)),
        skewness=skewness,
        excess_kurtosis=excess_kurtosis,
        sem=sem,
    )


# ---------------------------------------------------------------------------
# 2. Distribution analysis (normality diagnostics)
# ---------------------------------------------------------------------------


@dataclass
class DistributionResult:
    n: int
    mean: float
    stdev: float  # sample stdev (ddof=1)
    skewness: float
    excess_kurtosis: float
    jarque_bera_statistic: float
    jarque_bera_p_value: float
    quantiles: dict[int, float]  # percentile (1/5/25/50/75/95/99) -> value
    count_beyond_2sigma: int
    fraction_beyond_2sigma: float
    count_beyond_3sigma: int
    fraction_beyond_3sigma: float


def distribution_analysis(x) -> DistributionResult:
    """Normality diagnostics: Jarque-Bera, quantiles, tail counts.

    The Jarque-Bera statistic is ``n/6 * (S² + K²/4)`` with S the
    skewness and K the excess kurtosis; under the null of normality it is
    asymptotically chi-square with 2 df, so the p-value is exactly
    ``exp(-JB/2)``. **JB assumes independent observations** — on
    autocorrelated financial series its p-value is not calibrated, and
    rejection/non-rejection must be read with that caveat. Tail counts
    use the sample mean ± k·(sample stdev).
    """
    arr = _as_1d(x, "x", min_n=3)
    skewness, excess_kurtosis = _skew_kurtosis(arr)
    if skewness is None or excess_kurtosis is None:
        raise ValueError("distribution_analysis is undefined for a constant series")
    n = int(arr.size)
    mean = float(arr.mean())
    stdev = float(np.std(arr, ddof=1))
    jb = n / 6.0 * (skewness**2 + excess_kurtosis**2 / 4.0)
    percentiles = (1, 5, 25, 50, 75, 95, 99)
    quantiles = {p: float(np.quantile(arr, p / 100.0)) for p in percentiles}
    deviations = np.abs(arr - mean)
    count_2 = int(np.sum(deviations > 2.0 * stdev))
    count_3 = int(np.sum(deviations > 3.0 * stdev))
    return DistributionResult(
        n=n,
        mean=mean,
        stdev=stdev,
        skewness=skewness,
        excess_kurtosis=excess_kurtosis,
        jarque_bera_statistic=float(jb),
        jarque_bera_p_value=float(math.exp(-jb / 2.0)),
        quantiles=quantiles,
        count_beyond_2sigma=count_2,
        fraction_beyond_2sigma=count_2 / n,
        count_beyond_3sigma=count_3,
        fraction_beyond_3sigma=count_3 / n,
    )


# ---------------------------------------------------------------------------
# 3. Correlation
# ---------------------------------------------------------------------------


@dataclass
class CorrelationResult:
    method: str
    coefficient: float
    n: int
    p_value: float  # two-sided, t approximation with df = n - 2
    alpha: float
    ci_low: float | None  # Fisher-z CI (Pearson only, n > 3, |r| < 1)
    ci_high: float | None


def _average_ranks(arr: np.ndarray) -> np.ndarray:
    """Ranks starting at 1, with ties assigned their average rank."""
    order = np.argsort(arr, kind="mergesort")
    sorted_arr = arr[order]
    ranks = np.empty(arr.size, dtype=float)
    i = 0
    while i < arr.size:
        j = i
        while j + 1 < arr.size and sorted_arr[j + 1] == sorted_arr[i]:
            j += 1
        ranks[order[i : j + 1]] = 0.5 * (i + j) + 1.0
        i = j + 1
    return ranks


def _pearson_r(x_arr: np.ndarray, y_arr: np.ndarray) -> float:
    x_centered = x_arr - x_arr.mean()
    y_centered = y_arr - y_arr.mean()
    denom = math.sqrt(float(x_centered @ x_centered) * float(y_centered @ y_centered))
    if denom == 0.0:
        raise ValueError("correlation is undefined when either series is constant")
    r = float(x_centered @ y_centered) / denom
    return min(1.0, max(-1.0, r))


def correlation(x, y, method: str = "pearson", alpha: float = 0.05) -> CorrelationResult:
    """Pearson or Spearman correlation with p-value (and Fisher-z CI).

    Spearman uses average ranks for ties and the same t approximation for
    the p-value; its Fisher-z CI is not reported (``None``) because the
    Fisher transform variance does not hold for rank correlation. The
    Pearson Fisher-z CI requires n > 3 and |r| < 1, otherwise ``None``.
    The p-value assumes independent pairs — with autocorrelated series it
    understates uncertainty.
    """
    if method not in ("pearson", "spearman"):
        raise ValueError(f"method must be 'pearson' or 'spearman', got {method!r}")
    _validate_alpha(alpha)
    x_arr = _as_1d(x, "x", min_n=3)
    y_arr = _as_1d(y, "y", min_n=3)
    if x_arr.size != y_arr.size:
        raise ValueError(f"x and y length mismatch: {x_arr.size} vs {y_arr.size}")
    n = int(x_arr.size)
    if method == "spearman":
        r = _pearson_r(_average_ranks(x_arr), _average_ranks(y_arr))
    else:
        r = _pearson_r(x_arr, y_arr)
    if abs(r) >= 1.0:
        p_value = 0.0
    else:
        t_stat = r * math.sqrt((n - 2) / (1.0 - r * r))
        p_value = _student_t_two_sided_p(t_stat, n - 2)
    ci_low = ci_high = None
    if method == "pearson" and n > 3 and abs(r) < 1.0:
        z = math.atanh(r)
        se = 1.0 / math.sqrt(n - 3)
        crit = normal_ppf(1.0 - alpha / 2.0)
        ci_low = float(math.tanh(z - crit * se))
        ci_high = float(math.tanh(z + crit * se))
    return CorrelationResult(
        method=method,
        coefficient=r,
        n=n,
        p_value=float(p_value),
        alpha=float(alpha),
        ci_low=ci_low,
        ci_high=ci_high,
    )


# ---------------------------------------------------------------------------
# 4. Linear regression (OLS + Newey-West HAC + VIF)
# ---------------------------------------------------------------------------


@dataclass
class LinearRegressionResult:
    feature_names: list[str]  # includes "intercept" first when fitted
    coefficients: list[float]
    std_errors: list[float]  # classical (iid) standard errors
    t_stats: list[float]
    p_values: list[float]
    hac_std_errors: list[float]  # Newey-West HAC standard errors
    hac_t_stats: list[float]
    hac_p_values: list[float]
    hac_lags: int
    r_squared: float | None  # None when y is constant (TSS = 0)
    adjusted_r_squared: float | None
    residual_stdev: float  # sqrt(RSS / (n - p))
    residual_sum_squares: float
    condition_number: float  # 2-norm condition number of the design matrix
    vif: list[float]  # per original feature (intercept excluded); inf if collinear
    vif_feature_names: list[str]
    n: int
    n_features: int
    df_resid: int
    rank: int
    intercept_included: bool
    fitted_values: list[float]
    residuals: list[float]


def variance_inflation_factors(X, feature_names=None) -> list[float]:
    """Variance inflation factor per feature column of ``X``.

    VIF_j = 1 / (1 - R²_j) where R²_j is from regressing feature j on the
    other features (with intercept). A single feature has VIF 1.0.
    Perfectly collinear (or constant) features yield ``inf`` — reported
    explicitly, never silently dropped. Rules of thumb: VIF > 5–10
    indicates problematic multicollinearity.
    """
    x_arr, _, _ = _as_design(X, np.zeros(np.asarray(X).shape[0]), feature_names)
    n, k = x_arr.shape
    if k == 1:
        return [1.0] if float(np.var(x_arr[:, 0])) > 0.0 else [math.inf]
    vifs: list[float] = []
    for j in range(k):
        target = x_arr[:, j]
        tss = float(np.sum((target - target.mean()) ** 2))
        if tss == 0.0:
            vifs.append(math.inf)
            continue
        others = np.delete(x_arr, j, axis=1)
        design = np.column_stack([np.ones(n), others])
        coef, _, _, _ = np.linalg.lstsq(design, target, rcond=None)
        rss = float(np.sum((target - design @ coef) ** 2))
        r2 = 1.0 - rss / tss
        if r2 >= 1.0 - 1e-12:
            vifs.append(math.inf)
        else:
            vifs.append(1.0 / (1.0 - r2))
    return vifs


# Short alias.
vif = variance_inflation_factors


def _t_and_p(coef: float, se: float, df: int) -> tuple[float, float]:
    """t statistic and two-sided p-value, handling exact fits (se == 0)."""
    if se == 0.0:
        if coef == 0.0:
            return 0.0, 1.0
        return math.copysign(math.inf, coef), 0.0
    t_stat = coef / se
    return t_stat, _student_t_two_sided_p(t_stat, df)


def _newey_west_cov(
    design: np.ndarray, residuals: np.ndarray, lags: int, xtx_inv: np.ndarray
) -> np.ndarray:
    """Newey-West HAC covariance (Bartlett kernel, no dof correction)."""
    scores = design * residuals[:, None]
    meat = scores.T @ scores
    for j in range(1, lags + 1):
        weight = 1.0 - j / (lags + 1.0)
        cross = scores[j:].T @ scores[:-j]
        meat = meat + weight * (cross + cross.T)
    cov = xtx_inv @ meat @ xtx_inv
    return 0.5 * (cov + cov.T)


def linear_regression(
    X,
    y,
    feature_names=None,
    add_intercept: bool = True,
    hac_lags: int | None = None,
) -> LinearRegressionResult:
    """OLS regression with classical and Newey-West HAC inference.

    ``X`` is (n, k) features (1-D input is treated as a single feature);
    an intercept column is prepended unless ``add_intercept=False``.
    Requires n > p (p = parameters incl. intercept) so residual degrees
    of freedom exist. A rank-deficient design (perfect multicollinearity,
    e.g. x2 = 2*x1, or a constant feature with an intercept) raises
    ``ValueError`` — columns are never silently dropped; inspect
    :func:`variance_inflation_factors` to find the collinear set.

    HAC standard errors are always computed: ``hac_lags=None`` uses the
    rule-of-thumb lag ``floor(4 * (n/100)**(2/9))`` (see
    :func:`newey_west_lag`); pass an explicit lag (0 = White HC0) when
    the dependence horizon is known. HAC uses the Bartlett kernel with
    no small-sample dof correction. Prefer HAC inference for
    time-ordered data; classical SEs assume iid errors.

    R² is centered (about the mean of y) with an intercept and uncentered
    (about 0) without; it is ``None`` when y is constant. Exact fits
    (residual stdev 0) give infinite t-stats / p = 0 for nonzero
    coefficients.
    """
    x_arr, y_arr, names = _as_design(X, y, feature_names)
    n, k = x_arr.shape
    if add_intercept:
        design = np.column_stack([np.ones(n), x_arr])
        coef_names = ["intercept", *names]
    else:
        design = x_arr
        coef_names = list(names)
    p = design.shape[1]
    if n <= p:
        raise ValueError(
            f"linear_regression requires n > p for residual degrees of freedom, got n={n}, p={p}"
        )
    lags = _resolve_lags(hac_lags, n)
    rank = int(np.linalg.matrix_rank(design))
    if rank < p:
        raise ValueError(
            f"design matrix is rank deficient (rank {rank} < {p} parameters): "
            "perfect multicollinearity; coefficients are not identified. "
            "Remove or combine collinear features (see variance_inflation_factors)."
        )
    coef, _, _, _ = np.linalg.lstsq(design, y_arr, rcond=None)
    fitted = design @ coef
    residuals = y_arr - fitted
    rss = float(residuals @ residuals)
    df_resid = n - p
    sigma2 = rss / df_resid
    xtx_inv = np.linalg.inv(design.T @ design)
    classical_cov = sigma2 * xtx_inv
    hac_cov = _newey_west_cov(design, residuals, lags, xtx_inv)

    def _se_list(cov: np.ndarray) -> list[float]:
        return [float(math.sqrt(max(cov[i, i], 0.0))) for i in range(p)]

    std_errors = _se_list(classical_cov)
    hac_std_errors = _se_list(hac_cov)
    t_stats, p_values, hac_t_stats, hac_p_values = [], [], [], []
    for i in range(p):
        t_stat, p_value = _t_and_p(float(coef[i]), std_errors[i], df_resid)
        hac_t, hac_p = _t_and_p(float(coef[i]), hac_std_errors[i], df_resid)
        t_stats.append(t_stat)
        p_values.append(p_value)
        hac_t_stats.append(hac_t)
        hac_p_values.append(hac_p)

    if add_intercept:
        tss = float(np.sum((y_arr - y_arr.mean()) ** 2))
    else:
        tss = float(y_arr @ y_arr)
    if tss == 0.0:
        r_squared = adjusted = None
    else:
        r_squared = 1.0 - rss / tss
        if add_intercept:
            adjusted = 1.0 - (1.0 - r_squared) * (n - 1) / df_resid
        else:
            adjusted = 1.0 - (rss / df_resid) / (tss / n)

    return LinearRegressionResult(
        feature_names=coef_names,
        coefficients=[float(c) for c in coef],
        std_errors=std_errors,
        t_stats=t_stats,
        p_values=p_values,
        hac_std_errors=hac_std_errors,
        hac_t_stats=hac_t_stats,
        hac_p_values=hac_p_values,
        hac_lags=lags,
        r_squared=r_squared,
        adjusted_r_squared=adjusted,
        residual_stdev=math.sqrt(sigma2),
        residual_sum_squares=rss,
        condition_number=float(np.linalg.cond(design)),
        vif=variance_inflation_factors(x_arr, names),
        vif_feature_names=list(names),
        n=n,
        n_features=k,
        df_resid=df_resid,
        rank=rank,
        intercept_included=bool(add_intercept),
        fitted_values=[float(v) for v in fitted],
        residuals=[float(v) for v in residuals],
    )


# ---------------------------------------------------------------------------
# 5. Logistic regression (IRLS / Newton)
# ---------------------------------------------------------------------------


@dataclass
class LogisticRegressionResult:
    feature_names: list[str]  # "intercept" first, then feature names
    coefficients: list[float]
    std_errors: list[float]  # from inverse Hessian at the estimate
    z_stats: list[float]
    p_values: list[float]  # two-sided normal
    log_likelihood: float  # unpenalized, at the reported coefficients
    null_log_likelihood: float  # intercept-only model
    mcfadden_pseudo_r2: float
    converged: bool
    iterations: int
    perfect_separation: bool
    n: int
    n_features: int
    l2: float


def _sigmoid(eta: np.ndarray) -> np.ndarray:
    out = np.empty_like(eta)
    positive = eta >= 0
    out[positive] = 1.0 / (1.0 + np.exp(-eta[positive]))
    exp_eta = np.exp(eta[~positive])
    out[~positive] = exp_eta / (1.0 + exp_eta)
    return out


def logistic_regression(
    X,
    y,
    feature_names=None,
    l2: float = 0.0,
    max_iter: int = 100,
    tol: float = 1e-8,
) -> LogisticRegressionResult:
    """Binary logistic regression by IRLS/Newton with step-halving.

    An intercept is always fitted (first coefficient). ``y`` must be
    binary 0/1 with both classes present. ``l2`` is an L2 penalty
    strength on the feature coefficients only (intercept unpenalized);
    the objective is ``loglik - 0.5 * l2 * sum(beta_feature²)``.
    Standard errors come from the inverse Hessian (including the penalty
    term when ``l2 > 0``) at the reported coefficients.

    Perfect separation: if the data are linearly separable and
    ``l2 == 0``, the MLE does not exist (coefficients diverge). This is
    detected as soon as the current coefficients classify every training
    point correctly with positive margin; fitting stops there with
    ``perfect_separation=True`` and ``converged=False``, returning the
    finite coefficients reached — they are a separating direction, not
    an MLE, and their SEs/p-values must not be interpreted. With
    ``l2 > 0`` the penalized estimate is finite; separation is still
    flagged but fitting proceeds to convergence.
    """
    x_arr, y_arr, names = _as_design(X, y, feature_names)
    n, k = x_arr.shape
    if not np.all(np.isin(y_arr, (0.0, 1.0))):
        raise ValueError("logistic_regression requires binary y with values in {0, 1}")
    n_positive = float(np.sum(y_arr))
    if n_positive == 0.0 or n_positive == n:
        raise ValueError("logistic_regression requires both classes present in y")
    if not math.isfinite(l2) or l2 < 0:
        raise ValueError(f"l2 must be a finite value >= 0, got {l2}")
    max_iter = _validate_int(max_iter, "max_iter", minimum=1)
    if not math.isfinite(tol) or tol <= 0:
        raise ValueError(f"tol must be a finite value > 0, got {tol}")
    design = np.column_stack([np.ones(n), x_arr])
    p = design.shape[1]
    if n <= p:
        raise ValueError(f"logistic_regression requires n > p, got n={n}, p={p} (incl. intercept)")
    rank = int(np.linalg.matrix_rank(design))
    if rank < p:
        raise ValueError(
            f"design matrix is rank deficient (rank {rank} < {p} parameters): "
            "perfect multicollinearity; coefficients are not identified."
        )
    penalty = np.concatenate([[0.0], np.full(k, float(l2))])

    def log_likelihood(beta: np.ndarray) -> float:
        eta = design @ beta
        return float(np.sum(y_arr * eta - np.logaddexp(0.0, eta)))

    def penalized(beta: np.ndarray) -> float:
        return log_likelihood(beta) - 0.5 * float(np.sum(penalty * beta**2))

    beta = np.zeros(p)
    converged = False
    separation = False
    iterations = 0
    signs = 2.0 * y_arr - 1.0
    for iteration in range(1, max_iter + 1):
        eta = design @ beta
        if bool(np.all(signs * eta > 0.0)):
            separation = True
            if l2 == 0.0:
                break
        mu = _sigmoid(eta)
        weights = mu * (1.0 - mu)
        gradient = design.T @ (y_arr - mu) - penalty * beta
        hessian = (design * weights[:, None]).T @ design + np.diag(penalty)
        try:
            step = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError:
            step = np.linalg.lstsq(hessian, gradient, rcond=None)[0]
        current = penalized(beta)
        scale = 1.0
        candidate = beta + step
        while scale > 1e-10 and penalized(candidate) < current - 1e-12:
            scale *= 0.5
            candidate = beta + scale * step
        delta = candidate - beta
        beta = candidate
        iterations = iteration
        if float(np.max(np.abs(beta))) > 1e6:
            separation = True
            break
        if float(np.max(np.abs(delta))) < tol:
            converged = True
            break
    # Final separation check at the reported coefficients.
    if bool(np.all(signs * (design @ beta) > 0.0)):
        separation = True
    if separation and l2 == 0.0:
        converged = False

    eta = design @ beta
    mu = _sigmoid(eta)
    weights = mu * (1.0 - mu)
    hessian = (design * weights[:, None]).T @ design + np.diag(penalty)
    try:
        cov = np.linalg.inv(hessian)
    except np.linalg.LinAlgError:
        cov = np.linalg.pinv(hessian)
    std_errors = [float(math.sqrt(max(cov[i, i], 0.0))) for i in range(p)]
    z_stats: list[float] = []
    p_values: list[float] = []
    for i in range(p):
        if std_errors[i] == 0.0:
            z = 0.0 if beta[i] == 0.0 else math.copysign(math.inf, float(beta[i]))
        else:
            z = float(beta[i]) / std_errors[i]
        z_stats.append(z)
        p_values.append(float(2.0 * (1.0 - normal_cdf(abs(z)))) if math.isfinite(z) else 0.0)

    ll = log_likelihood(beta)
    p_bar = n_positive / n
    null_ll = n_positive * math.log(p_bar) + (n - n_positive) * math.log1p(-p_bar)
    return LogisticRegressionResult(
        feature_names=["intercept", *names],
        coefficients=[float(c) for c in beta],
        std_errors=std_errors,
        z_stats=z_stats,
        p_values=p_values,
        log_likelihood=ll,
        null_log_likelihood=float(null_ll),
        mcfadden_pseudo_r2=float(1.0 - ll / null_ll),
        converged=converged,
        iterations=iterations,
        perfect_separation=separation,
        n=n,
        n_features=k,
        l2=float(l2),
    )


# ---------------------------------------------------------------------------
# 6. Hypothesis tests
# ---------------------------------------------------------------------------


@dataclass
class HypothesisTestResult:
    test: str
    estimate: float
    null_value: float
    statistic: float
    df: float | None  # None for normal-approximation (z) tests
    p_value: float  # two-sided
    effect_size: float
    effect_size_name: str
    standard_error: float
    ci_low: float
    ci_high: float
    alpha: float
    n: int
    n2: int | None = None  # second sample size (two-sample tests)


@dataclass
class NeweyWestMeanResult:
    test: str
    estimate: float  # sample mean
    null_value: float
    statistic: float  # (mean - mu0) / HAC standard error
    df: float | None  # None: normal approximation
    p_value: float  # two-sided, normal approximation
    effect_size: float  # (mean - mu0) / sample stdev (iid scale, for reference)
    effect_size_name: str
    hac_standard_error: float
    iid_standard_error: float  # classical s/sqrt(n), for comparison
    long_run_variance: float
    lags: int
    ci_low: float
    ci_high: float
    alpha: float
    n: int


def one_sample_t(x, mu0: float = 0.0, alpha: float = 0.05) -> HypothesisTestResult:
    """One-sample t-test of mean(x) = mu0. Assumes independent observations;
    for autocorrelated series use :func:`newey_west_mean_test`."""
    _validate_alpha(alpha)
    arr = _as_1d(x, "x", min_n=2)
    n = int(arr.size)
    mean = float(arr.mean())
    stdev = float(np.std(arr, ddof=1))
    if stdev == 0.0:
        raise ValueError("one_sample_t is undefined for a constant series (stdev = 0)")
    se = stdev / math.sqrt(n)
    t_stat = (mean - mu0) / se
    crit = student_t_ppf(1.0 - alpha / 2.0, n - 1)
    return HypothesisTestResult(
        test="one_sample_t",
        estimate=mean,
        null_value=float(mu0),
        statistic=float(t_stat),
        df=float(n - 1),
        p_value=float(_student_t_two_sided_p(t_stat, n - 1)),
        effect_size=float((mean - mu0) / stdev),
        effect_size_name="cohens_d",
        standard_error=float(se),
        ci_low=float(mean - crit * se),
        ci_high=float(mean + crit * se),
        alpha=float(alpha),
        n=n,
    )


def two_sample_t(x, y, equal_var: bool = False, alpha: float = 0.05) -> HypothesisTestResult:
    """Two-sample t-test of mean(x) - mean(y) = 0.

    Welch's unequal-variance test by default (``equal_var=False``);
    ``equal_var=True`` uses the pooled-variance Student test. Effect size
    is Cohen's d with the pooled stdev in both cases. The CI is for the
    mean difference. Assumes independent observations within/between
    samples.
    """
    _validate_alpha(alpha)
    x_arr = _as_1d(x, "x", min_n=2)
    y_arr = _as_1d(y, "y", min_n=2)
    n1, n2 = int(x_arr.size), int(y_arr.size)
    mean1, mean2 = float(x_arr.mean()), float(y_arr.mean())
    var1 = float(np.var(x_arr, ddof=1))
    var2 = float(np.var(y_arr, ddof=1))
    pooled_var = ((n1 - 1) * var1 + (n2 - 1) * var2) / (n1 + n2 - 2)
    if pooled_var == 0.0:
        raise ValueError("two_sample_t is undefined when both samples are constant")
    if equal_var:
        se = math.sqrt(pooled_var * (1.0 / n1 + 1.0 / n2))
        df = float(n1 + n2 - 2)
    else:
        se = math.sqrt(var1 / n1 + var2 / n2)
        if se == 0.0:
            raise ValueError("two_sample_t is undefined when both samples are constant")
        df = (var1 / n1 + var2 / n2) ** 2 / (
            (var1 / n1) ** 2 / (n1 - 1) + (var2 / n2) ** 2 / (n2 - 1)
        )
    diff = mean1 - mean2
    t_stat = diff / se
    crit = student_t_ppf(1.0 - alpha / 2.0, df)
    return HypothesisTestResult(
        test="two_sample_t_equal_var" if equal_var else "two_sample_t_welch",
        estimate=float(diff),
        null_value=0.0,
        statistic=float(t_stat),
        df=float(df),
        p_value=float(_student_t_two_sided_p(t_stat, df)),
        effect_size=float(diff / math.sqrt(pooled_var)),
        effect_size_name="cohens_d_pooled",
        standard_error=float(se),
        ci_low=float(diff - crit * se),
        ci_high=float(diff + crit * se),
        alpha=float(alpha),
        n=n1,
        n2=n2,
    )


def paired_t(x, y, alpha: float = 0.05) -> HypothesisTestResult:
    """Paired t-test on differences x - y (effect size d_z = mean/sd of diffs)."""
    _validate_alpha(alpha)
    x_arr = _as_1d(x, "x", min_n=2)
    y_arr = _as_1d(y, "y", min_n=2)
    if x_arr.size != y_arr.size:
        raise ValueError(f"x and y length mismatch: {x_arr.size} vs {y_arr.size}")
    diffs = x_arr - y_arr
    result = one_sample_t(diffs, mu0=0.0, alpha=alpha)
    result.test = "paired_t"
    result.effect_size_name = "cohens_d_z"
    return result


def proportion_z(successes: int, n: int, p0: float, alpha: float = 0.05) -> HypothesisTestResult:
    """One-proportion z-test of p = p0.

    The statistic uses the null standard error sqrt(p0(1-p0)/n); the CI is
    the Wilson score interval (better coverage than Wald, especially near
    0/1). Effect size is Cohen's h. Normal approximation — unreliable for
    very small n or extreme p0.
    """
    _validate_alpha(alpha)
    n = _validate_int(n, "n", minimum=1)
    successes = _validate_int(successes, "successes", minimum=0, maximum=n)
    if not 0.0 < p0 < 1.0:
        raise ValueError(f"p0 must be in (0, 1), got {p0}")
    p_hat = successes / n
    se_null = math.sqrt(p0 * (1.0 - p0) / n)
    z_stat = (p_hat - p0) / se_null
    crit = normal_ppf(1.0 - alpha / 2.0)
    # Wilson score interval.
    denom = 1.0 + crit**2 / n
    center = (p_hat + crit**2 / (2.0 * n)) / denom
    half = crit * math.sqrt(p_hat * (1.0 - p_hat) / n + crit**2 / (4.0 * n**2)) / denom
    effect = 2.0 * math.asin(math.sqrt(p_hat)) - 2.0 * math.asin(math.sqrt(p0))
    return HypothesisTestResult(
        test="proportion_z",
        estimate=float(p_hat),
        null_value=float(p0),
        statistic=float(z_stat),
        df=None,
        p_value=float(2.0 * (1.0 - normal_cdf(abs(z_stat)))),
        effect_size=float(effect),
        effect_size_name="cohens_h",
        standard_error=float(se_null),
        ci_low=float(max(0.0, center - half)),
        ci_high=float(min(1.0, center + half)),
        alpha=float(alpha),
        n=n,
    )


def newey_west_mean_test(
    x, mu0: float = 0.0, lags: int | None = None, alpha: float = 0.05
) -> NeweyWestMeanResult:
    """Test mean(x) = mu0 with a Newey-West HAC standard error.

    This is the core mean-significance test for autocorrelated financial
    series (e.g. strategy returns): the standard error is
    ``sqrt(long_run_variance / n)`` with the Bartlett kernel, so positive
    autocorrelation widens it relative to the iid ``s/sqrt(n)`` (also
    reported for comparison). ``lags=None`` uses
    ``floor(4 * (n/100)**(2/9))``. The p-value/CI use the normal
    approximation (df = None). HAC is asymptotic — with short series or
    very persistent dependence it can still understate uncertainty;
    consider the block bootstrap as a cross-check.
    """
    _validate_alpha(alpha)
    arr = _as_1d(x, "x", min_n=2)
    n = int(arr.size)
    resolved_lags = _resolve_lags(lags, n)
    mean = float(arr.mean())
    stdev = float(np.std(arr, ddof=1))
    if stdev == 0.0:
        raise ValueError("newey_west_mean_test is undefined for a constant series")
    lrv = _long_run_variance(arr, resolved_lags)
    if lrv <= 0.0:
        raise ValueError("estimated long-run variance is zero; HAC standard error is undefined")
    hac_se = math.sqrt(lrv / n)
    statistic = (mean - mu0) / hac_se
    crit = normal_ppf(1.0 - alpha / 2.0)
    return NeweyWestMeanResult(
        test="newey_west_mean_test",
        estimate=mean,
        null_value=float(mu0),
        statistic=float(statistic),
        df=None,
        p_value=float(2.0 * (1.0 - normal_cdf(abs(statistic)))),
        effect_size=float((mean - mu0) / stdev),
        effect_size_name="cohens_d_iid_sd",
        hac_standard_error=float(hac_se),
        iid_standard_error=float(stdev / math.sqrt(n)),
        long_run_variance=float(lrv),
        lags=resolved_lags,
        ci_low=float(mean - crit * hac_se),
        ci_high=float(mean + crit * hac_se),
        alpha=float(alpha),
        n=n,
    )


# ---------------------------------------------------------------------------
# 7-8. Confidence intervals and bootstrap
# ---------------------------------------------------------------------------


@dataclass
class BootstrapResult:
    estimate: float
    ci_low: float
    ci_high: float
    bootstrap_se: float  # stdev (ddof=1) of the bootstrap replicates
    alpha: float
    n_resamples: int
    seed: int | None
    block_length: int | None  # None = iid resampling
    statistic_name: str
    n: int


def bootstrap_ci(
    x,
    statistic: str | Callable[[np.ndarray], float] = "mean",
    n_resamples: int = 2000,
    alpha: float = 0.05,
    seed: int | None = 42,
    block_length: int | None = None,
) -> BootstrapResult:
    """Percentile bootstrap confidence interval.

    ``statistic`` is ``"mean"``, ``"median"``, or a callable taking a 1-D
    numpy array and returning a finite float. With ``block_length=None``
    resampling is iid (valid only for independent data). With
    ``block_length=L`` a moving-block bootstrap is used: blocks of L
    consecutive observations are drawn with replacement and concatenated
    (truncated to n), preserving dependence within blocks — the
    dependence-aware choice for time series. Choose L at least as large
    as the dependence horizon; too small understates uncertainty.

    Deterministic for a fixed ``seed`` (``numpy.random.default_rng``);
    ``seed=None`` is nondeterministic.
    """
    _validate_alpha(alpha)
    arr = _as_1d(x, "x", min_n=2)
    n = int(arr.size)
    n_resamples = _validate_int(n_resamples, "n_resamples", minimum=50)
    if seed is not None:
        seed = _validate_int(seed, "seed", minimum=0)
    if block_length is not None:
        block_length = _validate_int(block_length, "block_length", minimum=1, maximum=n)
    if isinstance(statistic, str):
        if statistic not in ("mean", "median"):
            raise ValueError(
                f"statistic must be 'mean', 'median', or a callable, got {statistic!r}"
            )
        statistic_name = statistic
        stat_fn = np.mean if statistic == "mean" else np.median
    elif callable(statistic):
        statistic_name = getattr(statistic, "__name__", "callable")
        stat_fn = statistic
    else:
        raise ValueError(  # noqa: TRY004 - module contract: ValueError for invalid input
            f"statistic must be 'mean', 'median', or a callable, got {statistic!r}"
        )

    def _evaluate(sample: np.ndarray) -> float:
        value = float(stat_fn(sample))
        if not math.isfinite(value):
            raise ValueError(f"bootstrap statistic returned a non-finite value: {value}")
        return value

    estimate = _evaluate(arr)
    rng = np.random.default_rng(seed)
    replicates = np.empty(n_resamples, dtype=float)
    # Chunk resampling to bound memory for large n.
    chunk = max(1, min(n_resamples, 200_000 // max(n, 1)))
    done = 0
    while done < n_resamples:
        batch = min(chunk, n_resamples - done)
        if block_length is None:
            indices = rng.integers(0, n, size=(batch, n))
        else:
            n_blocks = math.ceil(n / block_length)
            starts = rng.integers(0, n - block_length + 1, size=(batch, n_blocks))
            offsets = np.arange(block_length)
            indices = (starts[:, :, None] + offsets[None, None, :]).reshape(batch, -1)[:, :n]
        samples = arr[indices]
        if statistic_name == "mean" and not callable(statistic):
            replicates[done : done + batch] = samples.mean(axis=1)
        elif statistic_name == "median" and not callable(statistic):
            replicates[done : done + batch] = np.median(samples, axis=1)
        else:
            for i in range(batch):
                replicates[done + i] = _evaluate(samples[i])
        done += batch
    ci_low = float(np.quantile(replicates, alpha / 2.0))
    ci_high = float(np.quantile(replicates, 1.0 - alpha / 2.0))
    return BootstrapResult(
        estimate=estimate,
        ci_low=ci_low,
        ci_high=ci_high,
        bootstrap_se=float(np.std(replicates, ddof=1)),
        alpha=float(alpha),
        n_resamples=n_resamples,
        seed=seed,
        block_length=block_length,
        statistic_name=statistic_name,
        n=n,
    )


@dataclass
class ConfidenceIntervalResult:
    estimate: float  # sample mean
    ci_low: float
    ci_high: float
    alpha: float
    method: str
    standard_error: float
    df: float | None  # n-1 for "t"; None for "hac"/"bootstrap" (normal/percentile)
    n: int


def confidence_interval_mean(
    x,
    alpha: float = 0.05,
    method: str = "t",
    lags: int | None = None,
    n_resamples: int = 2000,
    seed: int | None = 42,
    block_length: int | None = None,
) -> ConfidenceIntervalResult:
    """Confidence interval for the mean.

    Methods: ``"t"`` — classical Student-t interval (iid assumption);
    ``"hac"`` — mean ± z·sqrt(long-run variance / n) with Newey-West
    long-run variance (``lags=None`` uses the rule-of-thumb lag);
    ``"bootstrap"`` — percentile bootstrap of the mean (iid unless
    ``block_length`` is set, which switches to moving-block). For
    autocorrelated series prefer ``"hac"`` or block bootstrap.
    """
    _validate_alpha(alpha)
    if method not in ("t", "hac", "bootstrap"):
        raise ValueError(f"method must be 't', 'hac', or 'bootstrap', got {method!r}")
    arr = _as_1d(x, "x", min_n=2)
    n = int(arr.size)
    mean = float(arr.mean())
    if method == "t":
        stdev = float(np.std(arr, ddof=1))
        if stdev == 0.0:
            raise ValueError("t confidence interval is undefined for a constant series")
        se = stdev / math.sqrt(n)
        crit = student_t_ppf(1.0 - alpha / 2.0, n - 1)
        return ConfidenceIntervalResult(
            estimate=mean,
            ci_low=float(mean - crit * se),
            ci_high=float(mean + crit * se),
            alpha=float(alpha),
            method=method,
            standard_error=float(se),
            df=float(n - 1),
            n=n,
        )
    if method == "hac":
        if float(np.std(arr, ddof=1)) == 0.0:
            raise ValueError("HAC confidence interval is undefined for a constant series")
        lrv = _long_run_variance(arr, _resolve_lags(lags, n))
        if lrv <= 0.0:
            raise ValueError("estimated long-run variance is zero; HAC interval is undefined")
        se = math.sqrt(lrv / n)
        crit = normal_ppf(1.0 - alpha / 2.0)
        return ConfidenceIntervalResult(
            estimate=mean,
            ci_low=float(mean - crit * se),
            ci_high=float(mean + crit * se),
            alpha=float(alpha),
            method=method,
            standard_error=float(se),
            df=None,
            n=n,
        )
    boot = bootstrap_ci(
        arr,
        statistic="mean",
        n_resamples=n_resamples,
        alpha=alpha,
        seed=seed,
        block_length=block_length,
    )
    return ConfidenceIntervalResult(
        estimate=boot.estimate,
        ci_low=boot.ci_low,
        ci_high=boot.ci_high,
        alpha=float(alpha),
        method=method,
        standard_error=boot.bootstrap_se,
        df=None,
        n=n,
    )


# ---------------------------------------------------------------------------
# 9. Multiple testing correction
# ---------------------------------------------------------------------------


@dataclass
class MultipleTestingResult:
    method: str
    alpha: float
    adjusted_p_values: list[float]  # original input order
    reject: list[bool]  # adjusted p <= alpha, original input order
    n_tests: int
    n_rejected: int


def multiple_testing(
    p_values, method: str = "bonferroni", alpha: float = 0.05
) -> MultipleTestingResult:
    """Adjust p-values for multiple comparisons.

    Methods: ``"bonferroni"`` and ``"holm"`` control the family-wise
    error rate; ``"bh"`` (Benjamini-Hochberg) controls the false
    discovery rate. Adjusted p-values are returned in the original input
    order, capped at 1; ``reject`` is ``adjusted <= alpha``. Screening
    many strategies/factors without correction manufactures false
    discoveries — correction is necessary, though it does not fix
    selection bias from unreported trials.
    """
    _validate_alpha(alpha)
    if method not in ("bonferroni", "holm", "bh"):
        raise ValueError(f"method must be 'bonferroni', 'holm', or 'bh', got {method!r}")
    arr = _as_1d(p_values, "p_values", min_n=1)
    if np.any((arr < 0.0) | (arr > 1.0)):
        raise ValueError("p_values must all lie in [0, 1]")
    m = int(arr.size)
    if method == "bonferroni":
        adjusted = np.minimum(1.0, m * arr)
    else:
        order = np.argsort(arr, kind="mergesort")
        sorted_p = arr[order]
        if method == "holm":
            factors = m - np.arange(m)  # m, m-1, ..., 1
            adjusted_sorted = np.maximum.accumulate(np.minimum(1.0, factors * sorted_p))
        else:  # bh
            factors = m / (np.arange(m) + 1.0)  # m/1, m/2, ..., m/m
            adjusted_sorted = np.minimum.accumulate(np.minimum(1.0, factors * sorted_p)[::-1])[::-1]
        adjusted = np.empty(m, dtype=float)
        adjusted[order] = adjusted_sorted
    adjusted_list = [float(v) for v in adjusted]
    reject = [bool(v <= alpha) for v in adjusted_list]
    return MultipleTestingResult(
        method=method,
        alpha=float(alpha),
        adjusted_p_values=adjusted_list,
        reject=reject,
        n_tests=m,
        n_rejected=int(sum(reject)),
    )


# ---------------------------------------------------------------------------
# 10. Parameter sensitivity (one-at-a-time)
# ---------------------------------------------------------------------------


@dataclass
class SensitivityRow:
    parameter: str
    value: float
    result: float
    delta_from_base: float
    elasticity: float | None  # ((result-base)/base) / ((value-base_value)/base_value)


@dataclass
class SensitivitySummary:
    parameter: str
    base_value: float
    min_result: float
    max_result: float
    result_range: float  # max_result - min_result over the variations
    max_abs_delta: float
    mean_abs_elasticity: float | None


@dataclass
class SensitivityResult:
    base_params: dict
    base_result: float
    rows: list[SensitivityRow]
    summaries: dict[str, SensitivitySummary]


def parameter_sensitivity(
    func: Callable[[dict], float],
    base_params: dict,
    variations: dict[str, list],
) -> SensitivityResult:
    """One-at-a-time parameter sensitivity around a base parameter set.

    Evaluates ``func(params) -> float`` at ``base_params`` and then with
    each parameter in ``variations`` replaced by each listed value (all
    other parameters held at base). Deterministic; no randomness.
    Elasticity per row is the arc elasticity relative to base and is
    ``None`` when the base value, the variation, or the base result makes
    it undefined (division by zero). Variation keys must exist in
    ``base_params`` (typo guard). One-at-a-time designs do not capture
    parameter interactions.
    """
    if not callable(func):
        raise ValueError("func must be callable")  # noqa: TRY004 - ValueError contract
    if not isinstance(base_params, dict) or not base_params:
        raise ValueError("base_params must be a non-empty dict")
    if not isinstance(variations, dict) or not variations:
        raise ValueError("variations must be a non-empty dict of parameter -> values")
    unknown = [name for name in variations if name not in base_params]
    if unknown:
        raise ValueError(
            f"variation parameters not present in base_params: {unknown} "
            f"(base_params keys: {sorted(base_params)})"
        )

    def _evaluate(params: dict) -> float:
        value = float(func(dict(params)))
        if not math.isfinite(value):
            raise ValueError(f"func returned a non-finite value for params {params}: {value}")
        return value

    base_result = _evaluate(base_params)
    rows: list[SensitivityRow] = []
    summaries: dict[str, SensitivitySummary] = {}
    for parameter, values in variations.items():
        values = list(values)
        if not values:
            raise ValueError(f"variations[{parameter!r}] must contain at least one value")
        base_value = base_params[parameter]
        param_rows: list[SensitivityRow] = []
        for value in values:
            params = dict(base_params)
            params[parameter] = value
            result = _evaluate(params)
            delta = result - base_result
            elasticity = None
            if (
                isinstance(base_value, (int, float))
                and isinstance(value, (int, float))
                and base_value != 0
                and value != base_value
                and base_result != 0.0
            ):
                elasticity = (delta / base_result) / ((value - base_value) / base_value)
            row = SensitivityRow(
                parameter=parameter,
                value=value,
                result=result,
                delta_from_base=float(delta),
                elasticity=None if elasticity is None else float(elasticity),
            )
            rows.append(row)
            param_rows.append(row)
        results = [row.result for row in param_rows]
        elasticities = [abs(row.elasticity) for row in param_rows if row.elasticity is not None]
        summaries[parameter] = SensitivitySummary(
            parameter=parameter,
            base_value=base_value,
            min_result=float(min(results)),
            max_result=float(max(results)),
            result_range=float(max(results) - min(results)),
            max_abs_delta=float(max(abs(row.delta_from_base) for row in param_rows)),
            mean_abs_elasticity=(float(np.mean(elasticities)) if elasticities else None),
        )
    return SensitivityResult(
        base_params=dict(base_params),
        base_result=base_result,
        rows=rows,
        summaries=summaries,
    )


# ---------------------------------------------------------------------------
# 11. Walk-forward splits and purging (pure index logic)
# ---------------------------------------------------------------------------


def walk_forward_splits(
    n: int,
    train_size: int,
    test_size: int,
    step: int | None = None,
    embargo: int = 0,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Chronological rolling walk-forward folds over indices ``0..n-1``.

    Each fold trains on ``[start, start + train_size)``, then skips
    ``embargo`` indices, then tests on the next ``test_size`` indices.
    ``start`` advances by ``step`` (default ``test_size``) while the full
    test window fits inside ``n``. The embargo gap prevents information
    leakage from labels/features that look forward across the train/test
    boundary. Returns a list of ``(train_idx, test_idx)`` int arrays
    (iterable like a generator, but validated eagerly). Raises
    ``ValueError`` if no complete fold fits.
    """
    n = _validate_int(n, "n", minimum=1)
    train_size = _validate_int(train_size, "train_size", minimum=1)
    test_size = _validate_int(test_size, "test_size", minimum=1)
    embargo = _validate_int(embargo, "embargo", minimum=0)
    step = test_size if step is None else _validate_int(step, "step", minimum=1)
    folds: list[tuple[np.ndarray, np.ndarray]] = []
    start = 0
    while True:
        train_end = start + train_size
        test_start = train_end + embargo
        test_end = test_start + test_size
        if test_end > n:
            break
        folds.append((np.arange(start, train_end), np.arange(test_start, test_end)))
        start += step
    if not folds:
        raise ValueError(
            f"no complete walk-forward fold fits: n={n}, train_size={train_size}, "
            f"test_size={test_size}, embargo={embargo} "
            f"(need n >= {train_size + embargo + test_size})"
        )
    return folds


def purge_overlaps(train_idx, test_idx, label_horizon: int) -> np.ndarray:
    """Remove train samples whose label window overlaps the test window.

    A train sample at index ``i`` is assumed to use label information up
    to and including ``i + label_horizon``. It is removed when the
    interval ``[i, i + label_horizon]`` intersects the test index range
    ``[min(test_idx), max(test_idx)]``. Returns the surviving train
    indices as an int array, in their original order.
    """
    label_horizon = _validate_int(label_horizon, "label_horizon", minimum=0)
    train = np.asarray(train_idx, dtype=int)
    test = np.asarray(test_idx, dtype=int)
    if train.ndim != 1 or test.ndim != 1:
        raise ValueError("train_idx and test_idx must be 1-D index arrays")
    if test.size == 0:
        raise ValueError("test_idx must not be empty")
    test_min, test_max = int(test.min()), int(test.max())
    keep = (train + label_horizon < test_min) | (train > test_max)
    return train[keep]


# ---------------------------------------------------------------------------
# 12. Autocorrelation and Ljung-Box
# ---------------------------------------------------------------------------


@dataclass
class AutocorrelationResult:
    n: int
    max_lag: int
    acf: list[float]  # lag 1 .. max_lag (lag 0 = 1.0 excluded)
    ljung_box_statistic: float
    ljung_box_df: int
    ljung_box_p_value: float


def autocorrelation(x, max_lag: int = 10) -> AutocorrelationResult:
    """Sample autocorrelation function and Ljung-Box test.

    ACF at lag k is ``sum(e_t e_{t-k}) / sum(e_t²)`` with e demeaned
    (the standard biased-divisor estimator). The Ljung-Box statistic
    ``Q = n(n+2) * sum(r_k² / (n-k))`` over lags 1..max_lag is compared
    to chi-square with ``max_lag`` df; small p-values indicate residual
    autocorrelation (the iid assumption fails). Requires n > max_lag and
    a non-constant series.
    """
    arr = _as_1d(x, "x", min_n=3)
    n = int(arr.size)
    max_lag = _validate_int(max_lag, "max_lag", minimum=1, maximum=n - 1)
    centered = arr - arr.mean()
    denom = float(centered @ centered)
    if denom == 0.0:
        raise ValueError("autocorrelation is undefined for a constant series")
    acf = [float(centered[lag:] @ centered[:-lag]) / denom for lag in range(1, max_lag + 1)]
    q_stat = n * (n + 2.0) * sum(acf[k - 1] ** 2 / (n - k) for k in range(1, max_lag + 1))
    return AutocorrelationResult(
        n=n,
        max_lag=max_lag,
        acf=acf,
        ljung_box_statistic=float(q_stat),
        ljung_box_df=max_lag,
        ljung_box_p_value=float(chi2_sf(q_stat, max_lag)),
    )
