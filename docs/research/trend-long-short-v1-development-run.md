# Trend long/short v1: development segment result (informational)

**Status: informational only.** The pre-registration says development results
are published and never used to change v1. This is not the GO/NO_GO decision:
only the single hold-out evaluation decides.

- **Config:** `TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1`
- **Run:** GitHub Actions `46199197589`, commit `e585e42`, 2026-11-28/29
- **Data:** `data.binance.vision` monthly USDT-M files 2020-01 to 2023-12,
  every archive SHA-256 verified. Hold-out data was not downloaded.
- **Segment:** 2020-07-19 to 2023-12-31. The start date deviates from the
  pre-registered 2020-07-01 for the reason recorded in
  [`TREND_LONG_SHORT_V1.md`](../TREND_LONG_SHORT_V1.md).
- **Capital:** 10,000 USDT PAPER, 50/50 BTC and ETH sleeves.
- **Costs:** 0.10% fee and 0.05% slippage per side, plus actual funding.

## Result

| Variant | Net return | Sharpe | Max drawdown | Direction changes | Ledger |
|---|---:|---:|---:|---:|---|
| **Long/short (strategy)** | **+85.9%** | **1.03** | **22.2%** | 90 | RECONCILED |
| Long/flat (reported only) | +103.9% | 1.37 | 18.7% | 0 (90 exposure changes) | RECONCILED |
| Buy & hold perpetual 1.0× | −100% (both sleeves liquidated in 2022) | −17.0 | 100% | 0 | RECONCILED |

Long/short by year: 2020 (from 07-19) +46.5%, 2021 +13.6%, 2022 +2.1%,
2023 +9.3%.

Costs for long/short: fees 608.08 USDT and net funding paid 2,105.61 USDT.

Gate check, informational only: all 7 pass (`INFORMATIONAL_GO`).

## How to read this honestly

1. **The benchmark comparison is weak in this segment.** The pre-registered
   benchmark holds a 1.0× perpetual long without rebalancing. During the
   2020–2021 rally its notional grew several times over and it paid about
   9,600 (BTC) and 20,200 (ETH) USDT of funding. In the 2022 decline both
   sleeves hit the liquidation threshold. That is how such a position behaves
   under the stated model, but it makes gates 3 and 4 (Sharpe and drawdown
   against buy & hold) easy to pass here. Treat them as uninformative for
   this segment. They will be applied unchanged to the hold-out.

   *Independent check (TradingCalc `liquidation_safety`, isolated, mmr
   0.5%):* a 1.0× short entered at 100 liquidates at 199.005, the same
   threshold as the simulator (`200 / 1.005`). A 1.0× long cannot be
   liquidated without funding (liquidation price 0). So the benchmark's
   liquidation comes only from cumulative funding, which TradingCalc does not
   model.
2. **In this segment the short side reduced results.** Long/flat beat
   long/short on return, Sharpe and drawdown. It is reported only and cannot
   replace the pre-registered strategy after seeing results. A long/flat
   hypothesis would need its own v2 pre-registration and a new hold-out.
3. **The sample is small:** one cycle (2020–2021 bull, 2022 bear, 2023
   recovery) and 90 direction changes across two highly correlated assets.
   A positive development result is common for trend rules over this period
   and is not evidence of future profitability.
4. **Bug found and fixed before this run.** Earlier development runs failed
   closed:
   - `46198177538`: the 2019-12 file does not exist.
   - `46198900018`: the ledger replay failed on LONG/SHORT flips because of a
     last-digit rounding mismatch.

   Both were fixed with regression tests before this run. No rule, parameter,
   cost or gate was changed.

## Next step

Hold-out evaluation (2024-01-01 to 2026-11-27), once, after review and merge
to `main`. It is possible only after Binance publishes the 2026-11 monthly
files. Then at least 90 days of forward PAPER.

PAPER research only. No credentials, no orders, no LIVE authorization.
