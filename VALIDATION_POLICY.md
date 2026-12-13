# VALIDATION_POLICY.md — MSPilot0001 (WO-MSP-0002 Stages 03–04)

How quantitative claims are validated in this product. Mock data
verifies algorithm function and numerical correctness only; real-market
predictive power and profitability stay **UNVERIFIED** until Live
Integration with sufficient real data. Statistical significance is
never presented as economic profitability.

## Numerical verification

- Indicators: hand-computed reference values on synthetic series
  (seed/recursion arithmetic written out in tests), edge cases flat /
  gap / insufficient / zero-volume. Undefined values are None/NaN —
  never fabricated, never forward-filled.
- Statistics: known-coefficient synthetic recovery (OLS exact case
  R²=1), hand-computed test statistics, distribution functions checked
  against published table values (t, chi²) to <1e-9.
- Recomputing with the same implementation does not count as
  independent verification.

## Dependence-aware inference

Financial series are autocorrelated; iid standard errors are invalid.
The Statistical Engine provides Newey-West HAC standard errors
(auto lag floor(4·(n/100)^(2/9))), HAC mean tests and confidence
intervals, and moving-block bootstrap. Reports must state which
standard error was used.

## Multiple testing

Screening many strategies/parameters inflates false discoveries.
Bonferroni / Holm / Benjamini-Hochberg adjusted p-values are provided
and required when a claim is selected from a family of tests.

## Time-series validation (Stage 04 builds on this)

- Chronological splits only; walk-forward folds with embargo between
  train end and test start; purging of train samples whose label
  window overlaps the test fold (`walk_forward_splits`,
  `purge_overlaps` in `engines/statistics.py`).
- Point-in-time inputs everywhere: features, regime, and strategy
  auxiliary data use only observations with `available_ts <= decision`.
  Regime classification is proven PIT by truncation tests.
- Look-ahead, survivorship, and leakage checks are mandatory before
  any performance claim; predicted data never enters actual training
  data (Stage 04/05 enforcement).

## Strategy status language

- Implemented: deterministic rules + unit tests on synthetic data.
- Capability-gated / withheld: required data unavailable; signal is
  WITHHELD with a named reason, not approximated.
- Profitability-verified: reserved for real-data walk-forward +
  holdout evidence. No strategy carries this status at Stage 03.

## Alpha Engine validation (Stage 04)

- **Score ≠ probability.** A raw model score is a ranking signal.
  `profit_probability` / `target_hit_probability` are emitted only
  after a calibrator (isotonic PAVA or Platt) fitted on a held-out
  calibration split maps scores to observed frequencies. Without
  calibration evidence both are `null` and every candidate abstains
  (`no_calibrated_probability`). Expected average profit, expected
  average loss, trading cost, gross/net expected return, and risk
  are separate fields; net is never shown without its cost.
- **Chronological discipline.** Train / calibration / holdout split
  by decision time (panel-wide boundaries), purging of samples whose
  label window reaches the next split, embargo = label horizon.
  Walk-forward folds repeat train→calibrate→test with the same
  purge/embargo; feature selection refits per fold on train only.
- **Point-in-time inputs.** Features at bar *i* use bars ≤ *i*
  (truncation-proven); training bars are **first-print revisions**
  only, so later data revisions cannot leak into features or labels.
  Labels (forward return, triple-barrier target/stop with
  conservative same-bar handling) use future bars and never enter
  features. Predicted data never enters training data.
- **Baselines and null model.** Empirical frequency (constant base
  rate), logistic regression, decision tree, gradient boosting —
  numpy implementations, seeded deterministic, compared on identical
  data/split (Brier, log loss, AUC, ECE + calibration curve,
  coverage/abstention, fit/inference cost, refit determinism).
  Recommended model = lowest holdout Brier among calibrated models;
  that holdout is used for selection is reported, and walk-forward
  evidence accompanies it. Neither is a profitability claim.
- **Abstention.** No-trade when features are incomplete, probability
  is uncalibrated, calibration-bin support < 30, probability ≤ base
  rate, the bin's Wilson CI includes the base rate, or net expected
  return does not clear costs + margin. On pure-noise synthetic data
  abstention must dominate and no model may beat the null model's
  Brier by a real margin — enforced by tests, as is recovery of a
  planted signal (AUC/Brier/ECE thresholds).
- **Survivorship.** Training universe = all instruments with stored
  bars for the provider/interval, delisted included when present;
  composition is recorded per model. Where the mock universe has no
  delisted names, that limit is stated in provenance.
- **Status language.** Alpha predictive power is **UNVERIFIED** until
  Live Integration with sufficient real data. Mock Brier/AUC numbers
  verify algorithm function and numerical correctness only and are
  labelled `data_kind=mock` on every model and prediction.
