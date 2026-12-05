# SOLUSDT transfer exam of the v1 rule: result

- **Exam:** `TREND-LS-V1-TRANSFER-SOLUSDT-PERP-1D`
  (`trend-long-short-v1-sol-transfer-preregistration.md`, including amendment 1)
- **Run:** GitHub Actions 47545438536, 2026-12-05, from main. This was the
  single evaluation. The earlier run 47531671379 was BLOCKED at data
  validation and computed nothing.
- **Period:** 2021-04-02 to 2026-11-27 (data from the 2020-09-14 listing).
  Five days absent from Binance's monthly archives were taken from the official
  daily archives: 2022-02-26/27/28 and 2022-04-01/02.

## Decision: **NO_GO** (4 of 7 gates)

| Gate | Result | Required | Passed |
|---|---|---|---|
| Net return > 0 | +27.97% | > 0 | yes |
| Sharpe ≥ 0.50 | 0.308 | ≥ 0.50 | **no** |
| Sharpe ≥ buy & hold | 0.308 vs −30.08 | ≥ | yes |
| Max drawdown | 47.34% | ≤ 35% and ≤ 0.75 × B&H | **no** |
| Direction changes | 101 | ≥ 10 | yes |
| Positive calendar years | 3 of 6 | ≥ 2 of 3 | **no** |
| Ledger reconciled | RECONCILED | RECONCILED | yes |

| Portfolio | Net return | Sharpe | Max drawdown |
|---|---|---|---|
| v1 long/short | +27.97% | 0.308 | 47.34% |
| Long/flat (reported only) | +74.69% | 0.715 | 33.68% |
| Buy & hold, 1x perpetual | −100.00% | −30.08 | 100.00% |

Long/short by calendar year:

| Year | Return |
|---|---|
| 2021 | +35.56% |
| 2022 | +0.79% |
| 2023 | −12.83% |
| 2024 | −18.81% |
| 2025 | −0.93% |
| 2026 | +33.60% |

Informational, 2024-01-01 to 2026-11-27: long/short +7.71% (max drawdown
41.92%); buy & hold −51.79%.

## Buy & hold at −100% (checked, not a data error)

A diagnostic re-run of the published computation (branch
`diag/sol-vision-gap-20261205`; not a new evaluation) shows the following:

- The 1x perpetual buy & hold, entered at 19.05 on 2021-04-02, paid SOL's high
  2021–2022 funding.
- That funding drained its margin, so its liquidation price had risen to about
  16.29.
- It was liquidated on **2022-11-09**, the FTX collapse, when SOL traded from
  23.82 down to 9.42 within the day.
- That candle is the only one in the exam period whose low is below half its
  close. It matches the real event.

The v1 long/short sleeve was never liquidated. The NO_GO does not depend on
the buy & hold figure: the minimum Sharpe, the absolute 35% drawdown limit and
the yearly gate fail on their own.

## Consequence (as pre-registered)

- SOL keeps showing "sin señal" in the dashboard.
- The v1 rule is **not** adjusted for SOL.
- Long/flat looking better here is an observation made after the fact. It is
  not a candidate. Using it for SOL would need a new strategy with its own
  pre-registration and data it has never seen, and no untouched SOL history
  remains.
- BTC and ETH are unaffected: their v1 hold-out GO stands.

PAPER research only.
