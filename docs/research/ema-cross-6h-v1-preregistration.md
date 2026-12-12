# EMA 5/21 cross toward EMA 55, 6h (BTC, ETH perpetuals): pre-registration v1

**Status: pre-registered before any data for this strategy has been retrieved
or inspected.** This protocol is immutable. Any change to the rules,
parameters, universe, costs, splits or gates needs a new config ID, a new PR
and a hold-out that has not been used for this strategy.

- **Config ID:** `EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1`
- **Registered:** 2026-12-12, on `main` at `5c0f149`
- **Strategy code:** not written yet. The implementation PR must cite this
  document and must not change it.
- **Hypotheses registry:** row 5 of [hypotheses-registry.md](hypotheses-registry.md),
  added in the same PR as this document.

## Why this hypothesis

The owner saw a public trading-group post (2026-12-09) on a BTC 6h chart:
"red 5 EMA crossed above yellow 21 EMA, targeting the green 55". The rule is
a common short-term setup: after a move away from the 55-period EMA, a fresh
5/21 cross is read as momentum turning back toward it. PR #204 added that
chart to the dashboard as a visual tool only. This experiment tests whether
the setup, traded mechanically with costs, has an edge.

It is a different family from the daily trend rule v1 (slow SMA votes,
volatility targeting) and from AdvancedStrategy (1h, many filters). Nothing
below was selected using v1, #788 or v2 results. The parameters come from the
post itself (5, 21, 55) plus one stop chosen in conversation before any data
was looked at (EMA 13). They are conventional values and are **not
optimized**. No variant will be tried on the hold-out.

**Hypothesis:** on BTC and ETH perpetuals, entering on a closed-candle EMA 5/21
cross when price is on the far side of the EMA 55, and exiting at the EMA 55
(target) or on a close beyond the EMA 13 (stop), earns a positive
risk-adjusted return after fees, slippage and funding, with a smaller
drawdown than buying and holding the same assets over the hold-out.

## Universe and instruments

- Binance USDT-margined perpetual futures **BTCUSDT** and **ETHUSDT** only,
  the same universe as v1. It is fixed: no substitutions or additions, and no
  exclusions after results are seen.
- Both directions use perpetual futures prices. Spot prices are not mixed in.

## Data (public, read-only, checksummed)

- Source: `data.binance.vision`, monthly files
  `futures/um/monthly/klines/<SYMBOL>/6h/` and
  `futures/um/monthly/fundingRate/<SYMBOL>/`, each verified against its
  published `.CHECKSUM` (SHA-256). No credentials, account or order endpoints.
- 6h candles open at 00:00, 06:00, 12:00 and 18:00 UTC. Only closed candles
  are used for decisions.
- Funding: actual historical rates, charged on the notional at each funding
  timestamp. Long positions pay positive funding and short positions receive
  it; negative funding is the reverse.
- **Fail closed:** a missing month, a checksum mismatch, a missing or
  duplicated 6h candle, a UTC day without funding, or non-finite or
  non-positive prices abort scoring and publish BLOCKED/NO_GO. Nothing is
  interpolated or substituted.

## Indicators

`EMA_n` is the standard recursive exponential moving average of 6h closes
with multiplier `2 / (n + 1)`, seeded with the first close of the loaded
history (the same formula as `backend/indicators/ema.py`). Periods used:
5, 13, 21 and 55. The EMA 200 shown on the dashboard chart is **not** part of
the rule. History is loaded from 2020-01-01, so every EMA has more than
three times its period of warm-up before the first decision.

## Fixed rules

Evaluated per symbol at each 6h close `t`. A "cross up" at `t` means
`EMA5[t-1] <= EMA21[t-1]` and `EMA5[t] > EMA21[t]`; a "cross down" is the
mirror image.

**Entries** (only when the sleeve is flat before the decision at `t`):

1. LONG if there is a cross up at `t` **and** `close[t] < EMA55[t]`
   (the target is above the price).
2. SHORT if there is a cross down at `t` **and** `close[t] > EMA55[t]`
   (the target is below the price).

**Exits** (checked at every close after the entry fill, first match wins):

| Order | LONG exits when | SHORT exits when | Name |
|---:|---|---|---|
| 1 | `close[t] >= EMA55[t]` | `close[t] <= EMA55[t]` | target |
| 2 | `close[t] < EMA13[t]` | `close[t] > EMA13[t]` | stop |
| 3 | `EMA5[t] < EMA21[t]` | `EMA5[t] > EMA21[t]` | opposite cross |

**Execution and sizing:**

- Every decision taken at close `t` is filled at the open of candle `t+1`.
- No reversal in one step: a sleeve that exits at `t` is flat at `t+1` and
  can only enter again on a later cross.
- Entry size: notional = 1.0 × sleeve equity at the decision close
  (`quantity = equity / close[t]`). No volatility targeting, no leverage
  above 1.0×, no pyramiding, no partial exits, no discretionary changes.
- The stop and target are evaluated on closes only. There are no intrabar
  stop orders, so a loss can exceed the distance to the EMA 13.

Portfolio: 10,000 USDT of PAPER capital, split 50/50 into a BTC sleeve and an
ETH sleeve at the start of each evaluation period. The sleeves are not
rebalanced against each other.

## Costs (conservative, frozen, identical to v1)

- Fee 0.10% of notional per side.
- Adverse slippage 0.05% per side on every fill.
- Actual historical funding. A funding event at a candle's open is applied
  before that candle's fill; events inside the candle are applied after it.
  The notional uses the candle's open price.
- Isolated 1.0×: a sleeve is liquidated (equity to zero, sleeve stays flat)
  when its equity at the candle's worst price (low for LONG, high for SHORT)
  is at or below a 0.5% maintenance margin. Losses are not capped.
- On the last day of a period an open position is valued at net liquidation:
  closing price with adverse slippage and the exit fee.

All money calculations use `Decimal`. The published ledger must pass an
independent reconciliation of fills, fees, funding and equity.

## Metrics

Equity is marked at every 6h close. Risk metrics use **daily** equity (the
last 6h close of each UTC day) so they are directly comparable with v1 and
the benchmark: daily returns, Sharpe annualized with √365, risk-free = 0,
maximum drawdown on daily equity. A trade is one entry fill plus its exit
fill (or a liquidation, or the end-of-period valuation).

## Data split (chronological)

| Segment | Dates (UTC, inclusive) | Use |
|---|---|---|
| Warm-up | 2020-01-01 to 2020-06-30 | indicators only, no trades |
| Development | 2020-07-01 to 2023-12-31 | code verification. Results published, never used to change these rules |
| **Hold-out** | **2024-01-01 to 2026-11-30** | **evaluated once; decides GO/NO_GO** |
| Forward PAPER | from the day after a GO, at least 90 days | required before any further step, even if GO |

Development runs download data only up to 2023-12-31. If the development
results tempt a change to any rule or parameter, that change becomes a new
version (v2) with its own pre-registration. The v1 hold-out result stands
either way.

## Benchmarks (same hold-out, same costs)

- **Buy & hold:** 50/50 BTC and ETH perpetual long at 1.0×, entered once,
  with funding charged.
- **Long-only variant:** the same rules with SHORT entries ignored. Reported
  only; it does not enter the decision and must not be swapped in afterwards.

## GO/NO_GO gates (hold-out, long/short portfolio)

All must pass:

1. Net return after fees, slippage and funding > 0.
2. Annualized Sharpe ratio ≥ 0.50.
3. Sharpe ≥ the buy & hold benchmark Sharpe.
4. Maximum drawdown ≤ 35% and ≤ 0.75 × the buy & hold maximum drawdown.
5. At least 30 completed trades across both sleeves.
6. At least 2 of the 3 calendar segments (2024, 2025, 2026 to 11-30) have net
   return > 0.
7. Ledger reconciliation status is `RECONCILED` for every sleeve.

Missing or non-finite metrics fail closed. Report everything: per-sleeve and
portfolio equity, every fill with its exit reason (target, stop, opposite
cross, liquidation, end of period), fees, slippage, funding, long and short
P&L, win rate, the benchmarks, per-year results and the decision, including
NO_GO.

**Multiple testing:** this is the fifth hypothesis in the registry. If the
result is GO, the deflated Sharpe check used for v1
([trend-long-short-v1-deflated-sharpe.md](trend-long-short-v1-deflated-sharpe.md))
is repeated with the updated trial count and published before forward PAPER
starts. It is reported, not a gate, because it was not a gate for v1 either.

## Known limitations (stated in advance)

- Short-term 6h setups trade far more often than v1, so costs weigh much more.
  A thin gross edge can turn negative after fees and slippage.
- Exits on closes ignore intrabar moves; fills at the next open ignore gaps
  and liquidity.
- Two highly correlated assets give limited diversification.
- The hold-out is unused **for this strategy**, but its market history is
  public, it was the v1 hold-out, and the chart that inspired the rule
  (posted 2026-12-09) shows roughly the last two weeks of the hold-out. The
  owner and Claude have seen that chart. Only the forward PAPER period is
  truly unseen.
- A GO authorizes only continued PAPER evaluation and showing the rule on the
  dashboard as a labelled second opinion next to v1. It never replaces v1 and
  does not authorize DEMO, TESTNET or LIVE trading.

## Safety

PAPER research only. Public read-only historical data only. No exchange
credentials, no account or order endpoints, no DEMO/TESTNET/LIVE orders, no
real funds.
