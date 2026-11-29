# ML exposure filter for trend long/short: DRAFT design v0

**Status: DRAFT. Not frozen, and no model has been trained.** This becomes a
binding pre-registration only when it is renamed `…-preregistration.md` and
merged before any training run. Until then it may change.

## Goal (deliberately narrow)

The model learns **when the v1 trend signal tends to fail** and **reduces
exposure** in those conditions. It does not choose direction, does not
increase leverage above v1, and does not trade on its own. The v1 rules stay
the decision-maker. The model only scales them down.

- Output: probability `p_t` that the v1 sleeve's net return over the next
  `H = 10` days (after fees, slippage and funding) is positive, given the v1
  position on day `t`.
- Exposure multiplier: `m_t = 1.0` if `p_t ≥ 0.5`, otherwise `0.5`. It is
  applied to the v1 target quantity. It never flips direction and never goes
  above 1.0.

## Why this and not "ML that predicts prices"

Daily crypto history gives about 2,300 days per asset, with strong regime
changes. A model that predicts price direction from that much data mostly
learns noise. Meta-labeling (filtering an existing, economically motivated
rule) needs less signal and fails more gracefully: at worst it halves exposure
when it should not.

## Data and labels

- Universe and data: the same as v1 (BTCUSDT and ETHUSDT perpetuals,
  checksummed `data.binance.vision` files).
- Training window: 2020-07-19 to 2026-11-27. This includes the v1 hold-out,
  which is used for training only after v1's single evaluation has been
  recorded. It is never used to evaluate the model.
- Label: `y_t = 1` if v1's sleeve equity at the close of `t + H` is greater
  than at the close of `t` (net of all costs), else `0`. It is computed from
  the reconciled v1 ledger.
- Features use information up to the close of `t` only:
  - v1 trend votes and the distance of the close to SMA 50/100/200 (in %);
  - 30-day annualized volatility and the 10-day/60-day volatility ratio;
  - mean funding rate over 7 and 30 days;
  - 20-day return and maximum drawdown over 60 days;
  - the v1 position direction.

## Model

- **Primary (decides):** L2-regularized logistic regression on standardized
  features. The regularization strength is fixed in advance at `C = 0.1`; it
  is not tuned on evaluation data.
- **Secondary (reported only):** a small gradient-boosted tree model
  (depth ≤ 3, ≤ 100 trees). It can never replace the primary after results
  are seen.

## Validation (in-sample research)

- Purged, expanding-window walk-forward:
  - test folds of 180 days;
  - training data purged of the `H = 10` days that overlap each test fold's
    labels, plus a 5-day embargo.
- Report:
  - Brier score against the constant base-rate forecast;
  - AUC;
  - Sharpe, max drawdown and net return of the filtered v1 against plain v1
    in each fold.
- This in-sample result is informational. It cannot promote the model.

## Decision (forward only)

The trained model is frozen (weights hashed and committed) and run on forward
PAPER from its freeze date. After **at least 180 forward days**, the model is
accepted only if all of these hold:

1. Filtered Sharpe ≥ plain v1 Sharpe over the same forward days.
2. Filtered max drawdown ≤ plain v1 max drawdown.
3. Brier score is better than the base-rate forecast.
4. The filtered ledger reconciles.

Otherwise it is rejected and recorded in the NO_GO registry.

## Rules against self-deception

- No automatic retraining. A retrained model is a new version with a new
  forward evaluation.
- No feature, label horizon or threshold may change after forward results
  have been seen.
- If v1 itself is NO_GO on its hold-out, this filter is not pursued on top of
  v1. It would need a new base strategy and design.
- Planned limitations: about 2 × 2,300 overlapping daily samples, effectively
  far fewer independent ones. 180 forward days give low statistical power, so
  acceptance is weak evidence, and the degradation monitor stays active.

## Dependencies (for the implementation PR)

`scikit-learn` (pinned) for the logistic regression and the gradient-boosted
trees. No LLM is involved in any decision.

PAPER research only. No credentials, no orders, no LIVE authorization.
