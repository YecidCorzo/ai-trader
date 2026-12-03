# Trend long/short v1: single hold-out evaluation

**Decision: GO (7/7 gates).** This authorizes **only** the next pre-registered
step: at least 90 days of forward PAPER/demo. It is not evidence of future
profitability, and it does not authorize LIVE trading.

- **Config:** `TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1`
  ([pre-registration](trend-long-short-daily-v1-preregistration.md))
- **Run:** GitHub Actions `47062635950` (workflow run #7), workflow_dispatch on
  `main` at `9fc126b`, 2026-12-03 08:00 UTC
- **Earlier attempt:** `46830641803` (2026-12-02) was BLOCKED. The 2026-11
  monthly file was not yet published, so no decision was produced and that
  run does not count as the evaluation.
- **Rules, costs and gates:** unchanged since pre-registration. No commit
  after `6125605` touched the rules; later commits fixed implementation bugs,
  each with a regression test, and added descriptive tooling.
- **Hold-out:** 2024-01-01 to 2026-11-27. Data comes from checksummed
  `data.binance.vision` monthly files.
- **Capital and costs:** 10,000 USDT PAPER, 50/50 BTC and ETH. Fee 0.10% and
  slippage 0.05% per side, plus actual funding.

## Result

| Variant | Net return | Sharpe | Max drawdown | 2024 | 2025 | 2026 (to 11-27) |
|---|---:|---:|---:|---:|---:|---:|
| **Long/short (decides)** | **+26.54%** | **0.518** | **28.32%** | +0.48% | +7.65% | +16.98% |
| Long/flat (reported only) | +17.71% | 0.468 | 19.12% | +16.34% | +2.70% | −1.48% |
| Buy & hold perpetual 1.0× (benchmark) | −25.56% | 0.136 | 67.67% | +64.59% | −15.10% | −46.73% |

| Gate | Actual | Required | Pass |
|---|---|---|---|
| Net return > 0 | +26.54% | > 0 | ✅ |
| Sharpe ≥ 0.50 | 0.518 | ≥ 0.50 | ✅ |
| Sharpe ≥ buy & hold | 0.518 vs 0.136 | ≥ | ✅ |
| Max drawdown | 28.3% vs 67.7% | ≤ 35% and ≤ 0.75 × B&H | ✅ |
| Direction changes | 98 | ≥ 10 | ✅ |
| Positive calendar years | 3/3 | ≥ 2 of 3 | ✅ |
| Ledger reconciliation | RECONCILED (6/6 sleeves) | RECONCILED | ✅ |

**Costs** (long/short): gross +3,896.86 USDT, slippage −260.72, fees −521.45,
funding −460.98, net **+2,653.71 USDT**.

The trade journal has 100 trades. LONG: 50 trades, +1,754.25, 18% winners.
SHORT: 50 trades, +899.46, 24% winners. The worst trade was an ETH SHORT in
May 2024 at −485.54, with a 27.8% adverse excursion.

## Honest reading

1. **The margin is thin.** The Sharpe of 0.518 is just above the 0.50 gate,
   and 2024 was almost flat (+0.48%). This is a pass, not strong evidence.
2. **The benchmark is weak.** A 1.0× perpetual held without rebalancing paid
   about 3,240 USDT of funding, and BTC and ETH fell in 2025–2026. That makes
   gates 3 and 4 easy to pass. A spot holder would have had no funding cost.
3. **Shorts helped here, the opposite of the development segment.** Long/flat
   was worse on return and Sharpe. So the planned v2 idea ("remove or halve
   the shorts") is **not supported** by this hold-out. Evidence is mixed
   across segments, and v1 stays as pre-registered.
4. **Expect discomfort.** Only about 20% of trades win, and the drawdown
   reached 28%. Following it manually requires discipline.
5. **Disclosure:** the hold-out's market history is public knowledge, and a
   diagnostic printed two raw 2026-10 BTC kline rows on 2026-11-28 (see
   [`TREND_LONG_SHORT_V1.md`](../TREND_LONG_SHORT_V1.md)). No strategy figure
   was computed on hold-out data before this run.

## Next step (pre-registered)

At least 90 days of forward PAPER/demo from 2026-12-01, monitored with the
degradation monitor, then a written review. Any change to the rules is a new
version with its own pre-registration.

Run summary as printed by the runner:
[`trend-long-short-v1-holdout-run-summary.json`](trend-long-short-v1-holdout-run-summary.json).
The full report and journal are in the workflow artifact
`trend-long-short-v1-holdout-7` (retained for 90 days).

PAPER research only. No credentials, no orders, no LIVE authorization.
