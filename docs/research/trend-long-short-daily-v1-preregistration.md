# Daily trend long/short (BTC, ETH perpetuals): pre-registration v1

**Status: pre-registered before any data for this strategy has been retrieved
or inspected.** This protocol is immutable. Any change to the rules,
parameters, universe, costs, splits or gates needs a new config ID, a new PR
and a hold-out that has not been used.

- **Config ID:** `TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1`
- **Registered:** 2026-11-28, on `main` at `fd85d5a`
- **Strategy code:** not written yet. The implementation PR must cite this
  document and must not change it.

## Why this hypothesis

AdvancedStrategy (1h, many filters) is NO_GO on SOLUSDT (run #788) and on 9
symbols with 399 OOS trades (multi-symbol v2, run #14). Its P&L was negative
even before fees, and turnover made costs about 0.13R per trade. This
experiment tests a different, deliberately simple family: slow daily trend
following with few position changes. It is not a variant of AdvancedStrategy,
and nothing below was selected using #788 or v2 data.

**Hypothesis:** a fixed daily trend rule, long in up-trends and short in
down-trends on BTC and ETH perpetuals, earns a positive risk-adjusted return
after fees, slippage and funding. It should also have a smaller drawdown than
buying and holding the same assets over an untouched hold-out.

## Universe and instruments

- Binance USDT-margined perpetual futures **BTCUSDT** and **ETHUSDT** only.
  The universe is fixed: no substitutions or additions, and no exclusions
  after results are seen.
- Shorting needs a short-able instrument, so both legs use perpetual futures
  prices. Spot prices are not mixed in.

## Data (public, read-only, checksummed)

- Source: Binance public historical data at `data.binance.vision`, monthly
  files `futures/um/monthly/klines/<SYMBOL>/1d/` and
  `futures/um/monthly/fundingRate/<SYMBOL>/`, each verified against its
  published `.CHECKSUM` (SHA-256). These are static public files. No
  credentials or account or order endpoints are used.
- Daily candles are UTC days (00:00Z open). Only closed days are used.
- Funding: actual historical 8h funding rates. Long positions pay positive
  funding and short positions receive it; negative funding is the reverse.
  Funding is charged on the notional at each funding timestamp.
- **Fail closed:** a missing month, a checksum mismatch, a gap in daily
  candles, missing funding, or non-finite or non-positive prices abort scoring
  and publish BLOCKED/NO_GO. Nothing is interpolated or substituted, and there
  is no fallback to an assumed funding rate.

## Fixed rules

Evaluated per symbol at each daily close `t`:

1. For each lookback `L` in {50, 100, 200} days, `vote_L = +1` if
   `close_t > SMA_L(close)_t`, else `-1`.
2. `trend_t = vote_50 + vote_100 + vote_200`, so it is always in {-3, -1, +1, +3}.
3. Target direction: LONG if `trend_t > 0`, SHORT if `trend_t < 0`. Three
   votes cannot tie. The three lookbacks are fixed conventional values. They
   are not optimized, and the ensemble exists to avoid choosing one of them.
4. Volatility targeting: `vol_t` is the standard deviation of the last 30
   daily close-to-close log returns × √365. Target notional per sleeve is
   `sleeve_equity × min(1.0, 0.20 / vol_t)`. Leverage never exceeds 1.0×.
5. Execution: changes decided at close `t` are filled at the open of day `t+1`.
6. Rebalancing to limit turnover: trade only when the direction flips, or when
   the current notional differs from the target by more than 25% of the target.
7. No discretionary stop, no profit target, no pyramiding.

Portfolio: 10,000 USDT of PAPER capital, split 50/50 into a BTC sleeve and an
ETH sleeve at the start of each evaluation period. The sleeves are not
rebalanced against each other. Equity is marked to market daily from closes,
net of costs and funding. This is a real portfolio equity curve, not a sum of
independent simulations.

## Costs (conservative, frozen)

- Fee 0.10% of notional per side. This is above Binance's standard
  USDT-M taker fee, on purpose.
- Adverse slippage 0.05% per side on every fill.
- Actual historical funding, as above.
- Isolated 1.0× short loses 100% of the sleeve if the price doubles. The
  simulator must model this liquidation and must not cap losses. Planned
  volatility is not a maximum loss.

All money calculations use `Decimal`. The published ledger must pass an
independent reconciliation of fills, fees, funding and equity.

## Data split (chronological)

| Segment | Dates (UTC, inclusive) | Use |
|---|---|---|
| Warm-up | from first available day to 2020-06-30 | indicators only, no trades |
| Development | 2020-07-01 to 2023-12-31 | code verification. Results published, never used to change v1 |
| **Hold-out** | **2024-01-01 to 2026-11-27** | **evaluated once; decides GO/NO_GO** |
| Forward PAPER | from 2026-12-01, at least 90 days | required before any further step, even if GO |

If the development results tempt a change to any rule or parameter, that
change becomes a new version (v2) with its own pre-registration and a new
hold-out. The v1 hold-out result stands either way.

## Benchmarks (computed on the same hold-out, same costs)

- **Buy & hold:** 50/50 BTC and ETH perpetual long at 1.0×, entered once, with
  funding charged.
- **Long/flat variant:** the same rules, except SHORT becomes flat. Reported
  only. It does not enter the decision and must not be swapped in after the
  results are seen.

## GO/NO_GO gates (hold-out, long/short portfolio)

All must pass:

1. Net return after fees, slippage and funding > 0.
2. Annualized Sharpe ratio (daily returns, √365, risk-free = 0) ≥ 0.50.
3. Sharpe ≥ the buy & hold benchmark Sharpe.
4. Maximum drawdown ≤ 35% and ≤ 0.75 × the buy & hold maximum drawdown.
5. At least 10 completed direction changes across both sleeves.
6. At least 2 of the 3 calendar segments (2024, 2025, 2026 to 11-27) have net
   return > 0.
7. Ledger reconciliation status is `RECONCILED`.

Missing or non-finite metrics fail closed. Report everything: per-sleeve and
portfolio equity, every fill, fees, funding paid or received, long-leg and
short-leg P&L, the benchmarks, per-year results and the decision, including NO_GO.

## Known limitations (stated in advance)

- About 3 years of hold-out with a slow rule gives few independent
  decisions. A GO is weak evidence, not proof. That is why forward PAPER is
  mandatory.
- Daily-open fills ignore intraday gaps and liquidity. Perpetual funding
  history does not cover pre-listing periods.
- Two highly correlated assets give limited diversification.
- The hold-out is unused for this strategy, but its general market history is
  public knowledge. Part of it (2025-09 to 2026-11, 1h) was also used in
  AdvancedStrategy tests. Only the forward PAPER period is truly unseen.
- A GO authorizes only continued PAPER evaluation. It does not authorize
  DEMO, TESTNET or LIVE trading.

## Safety

PAPER research only. Public read-only historical data only. No exchange
credentials, no account or order endpoints, no DEMO/TESTNET/LIVE orders, no
real funds.
