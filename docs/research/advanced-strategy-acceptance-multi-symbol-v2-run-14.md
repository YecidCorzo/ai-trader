# AdvancedStrategy multi-symbol acceptance v2 — run #14

**Decision: NO_GO (4/7 criteria passed).**

- **Config:** `ADV-MULTI-9USDT-1H-10000-5000-1000-1000-1000-v2` (pre-registered in
  [advanced-strategy-acceptance-multi-symbol-v2-preregistration.md](./advanced-strategy-acceptance-multi-symbol-v2-preregistration.md))
- **Universe:** BTC, ETH, BNB, XRP, ADA, DOGE, LINK, LTC, AVAX (USDT pairs), 1h
- **History:** 10,000 closed candles per symbol, timestamp alignment passed,
  candle open times UTC 2025-09-25T04:00Z to 2026-11-15T19:00Z
- **Code:** commit `afd8309e90110cf6cda264ce0467f4044c6ddcd6`
- **Run:** GitHub Actions run `43756080071` (run number 14), workflow
  `AdvancedStrategy multi-symbol real-history acceptance`, 2026-11-15
- **Costs:** fee 0.10% per side, slippage 0.05% per side, risk 1% per trade,
  10,000 USDT virtual capital per independent symbol/fold simulation

Run #13 (`43756070045`, commit `9f1c2d6`) on the same day produced identical
aggregate figures.

## Aggregate OOS result

| Metric | Result |
|---|---:|
| OOS trades | 399 |
| Net P&L (sum of 34 independent symbol/fold simulations) | -5,636.90 USDT |
| Expectancy per trade | -14.13 USDT |
| Profit factor | 0.724 |
| P&L after slippage, before fees | -2,647.11 USDT |
| Fees | 2,989.79 USDT |
| Max individual symbol/fold drawdown | 10.07% |
| Average cost | 0.126R |

## GO/NO-GO criteria

| Criterion | Actual | Required | Passed |
|---|---:|---|---|
| oos_trade_count | 399 | >= 100 | YES |
| positive_oos_expectancy | -14.127578 | > 0 after fees and slippage | NO |
| oos_profit_factor | 0.724434 | >= 1.20 | NO |
| maximum_fold_drawdown | 10.07 | <= 15.0% | YES |
| walk_forward_fold_count | 4 | >= 4 | YES |
| minimum_trades_per_fold | [116, 60, 132, 91] | every fold >= 25 | YES |
| walk_forward_stability | 1 of 4 folds stable (25%) | >= 75% | NO |

## Fold results

| Fold | Trades | Net P&L | Expectancy | Profit factor | Max DD |
|---:|---:|---:|---:|---:|---:|
| 1 | 116 | -1,051.58 | -9.07 | 0.816 | 8.57% |
| 2 | 60 | +559.74 | +9.33 | 1.203 | 5.78% |
| 3 | 132 | -3,312.47 | -25.09 | 0.545 | 10.07% |
| 4 | 91 | -1,832.60 | -20.14 | 0.609 | 8.11% |

## Interpretation

Unlike SOLUSDT run #788 (40 trades), this sample is large enough to pass the
trade-count gates, and it still fails on expectancy, profit factor and
stability. The strategy loses on both sides (LONG 168 trades, -1,603 USDT;
SHORT 231 trades, -4,034 USDT) and in 3 of 4 folds.

P&L is already negative **before fees**, so lowering costs alone would not
make this rule set profitable on this sample. The breakdowns above are
descriptive. They do not justify tuning parameters on this holdout.

**Conclusion: the current AdvancedStrategy has no demonstrated edge.** It stays
PAPER-only and must not be promoted. Any new candidate needs a new
pre-registered experiment ID and a fresh, untouched OOS holdout.

## Ledger reconciliation

`reconcile_pooled_multi_symbol_ledger()` in
`backend/services/backtest_reconciliation.py` re-derives every published money
figure from the 399 trade rows with `Decimal`. The checks cover per-trade
identity, the balance chain within each of the 34 symbol/fold simulations,
symbol summaries, fold totals and aggregates. Result: **RECONCILED**. Maximum
residuals are 1e-8 (trade identity) and 3e-8 (balance chain). Recomputed net
P&L is -5,636.90366852 USDT and fees are 2,989.79209246 USDT. A regression
test pins this in `tests/test_multi_symbol_v2_run_14_artifact.py`.

## Provenance of the JSON

The adjacent
[`advanced-strategy-acceptance-multi-symbol-v2-run-14.json`](./advanced-strategy-acceptance-multi-symbol-v2-run-14.json)
is the report the runner printed to the job log of run `43756080071`. The
runner prints exactly the serialized report it writes to the artifact. It was
copied verbatim (log timestamps stripped) because the artifact blob host was
not reachable from the environment that published it. SHA-256 of the file:
`35e5770c07251add70793016ed1a2a65c60c0facaf0ec5827b72fb3a80838b82`.

To compare independently, download the artifact
`advanced-strategy-acceptance-multi-symbol-v2-14` from that run while it is
retained. The JSON objects must be identical.

## Safety

PAPER research only. Public Binance market data only. No exchange
credentials, no DEMO/TESTNET/LIVE orders, no real funds. A NO_GO is a valid
result and is published as-is.
