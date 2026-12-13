# EMA cross 6h v1: single hold-out evaluation

- **Config:** `EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1`
  ([pre-registration](ema-cross-6h-v1-preregistration.md), hypothesis 5 in the
  [registry](hypotheses-registry.md))
- **Run:** GitHub Actions run 49122607122 (`workflow_dispatch` #2),
  2026-12-13, from `main` at `53498d0`. This was the single evaluation; there
  was no earlier dispatch of this workflow.
- **Period:** 2024-01-01 to 2026-11-30, BTCUSDT and ETHUSDT perpetuals, 6h
  candles, data from 2020-01-01 for warm-up. Checksummed `data.binance.vision`
  files; status `COMPLETED`.
- **Summary as printed by the run:**
  [ema-cross-6h-v1-holdout-run-summary.json](ema-cross-6h-v1-holdout-run-summary.json).
  The full report and the list of every trade are the run's artifact
  (`ema-cross-6h-v1-workflow_dispatch-2`, kept 90 days).

## Decision: **NO_GO** (2 of 7 gates)

| Gate | Result | Required | Passed |
|---|---|---|---|
| Net return > 0 | −42.78% | > 0 | **no** |
| Sharpe ≥ 0.50 | −1.970 | ≥ 0.50 | **no** |
| Sharpe ≥ buy & hold | −1.970 vs 0.133 | ≥ | **no** |
| Max drawdown | 43.27% (B&H 67.69%) | ≤ 35% and ≤ 0.75 × B&H | **no** |
| Completed trades | 186 | ≥ 30 | yes |
| Positive calendar years | 0 of 3 | ≥ 2 of 3 | **no** |
| Ledger reconciled | RECONCILED (all sleeves, all portfolios) | RECONCILED | yes |

| Portfolio | Net return | Sharpe | Max drawdown | 2024 | 2025 | 2026 (to 11-30) |
|---|---:|---:|---:|---:|---:|---:|
| Rule, long/short | −42.78% | −1.970 | 43.27% | −8.5% | −23.0% | −18.8% |
| Rule, long only (reported only) | −24.24% | −1.312 | 27.12% | −2.5% | −15.1% | −8.6% |
| Buy & hold, 1× perpetual | −25.97% | 0.133 | 67.69% | +64.6% | −15.1% | −47.0% |

No sleeve was liquidated. The buy & hold drawdown matches the one in the v1
hold-out over almost the same dates (67.67%), a consistency check of the
6h data and the simulator.

## Where the losses come from (long/short, 10,000 USDT)

| Item | USDT |
|---|---:|
| Price moves of all trades (before costs) | −2,791 |
| Fees and slippage-inclusive fees | −1,522 |
| Funding (net received) | +35 |
| **Net** | **−4,278** |
| of which LONG trades | −2,242 |
| of which SHORT trades | −2,036 |

- 186 trades, 81 winners (43.5%), average net −23.00 USDT per trade.
- Exits: 97 stops (close beyond EMA 13), 82 targets (close at EMA 55),
  7 opposite crosses.
- The rule loses **before** costs, in both directions and in every year.
  Costs only make it worse.

## What this means

- Hypothesis 5 is rejected. The setup from the trading-group post
  ("5 EMA crossed above 21 EMA, targeting the 55") has no edge on BTC and
  ETH 6h, mechanically traded with realistic costs.
- The development segment (2020-07 to 2023-12) pointed the same way
  (−55.85%, Sharpe −1.74; see
  [development run](ema-cross-6h-v1-development-run.md)). The two periods
  agree, so this is not one unlucky stretch.
- Nothing changes in the product. The daily trend rule v1 stays the only rule
  that decides. The EMA chart (PR #204) stays on the dashboard as a visual tool
  only, with its note that the cross strategy has not passed an exam; it now
  has failed one.
- Per the pre-registration, this hold-out is now used for this family. A
  modified version (different periods, stops or filters) would be a new
  hypothesis with its own registration and would need a hold-out that has
  not been used for this strategy, so it could not be judged on
  2024-01..2026-11.

PAPER research only: public data, no credentials, no orders.
