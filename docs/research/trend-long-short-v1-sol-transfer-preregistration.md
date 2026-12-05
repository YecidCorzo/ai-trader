# Transfer exam: trend long/short v1 rule, unchanged, on SOLUSDT (pre-registration)

**Status: pre-registered before any SOLUSDT daily data for this rule has been
retrieved or inspected.** This document is immutable. Any change to the rule,
costs, period or gates needs a new exam ID and a new PR, and the result of
this exam stands either way.

- **Exam ID:** `TREND-LS-V1-TRANSFER-SOLUSDT-PERP-1D`
- **Rule under test:** `TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1`
  (`docs/research/trend-long-short-daily-v1-preregistration.md`), **with no
  change at all** to its signal, sizing, rebalancing, execution, costs or
  liquidation model
- **Registered:** 2026-12-05, branched from `main` at `43a39a3`
- **Why:** the owner asked why the dashboard gives no SOL entries. The answer
  is that v1 was only tested on BTC and ETH. This exam checks, once and
  honestly, whether the same rule also holds on SOL before SOL gets any
  entries.

## Question

Does the v1 rule, applied unchanged to the Binance USDT-margined perpetual
**SOLUSDT**, pass the same seven GO/NO_GO gates that v1 passed on BTC and ETH?

## Data (public, read-only, checksummed; fail closed)

- Source: `data.binance.vision`, monthly files
  `futures/um/monthly/klines/SOLUSDT/1d/` and
  `futures/um/monthly/fundingRate/SOLUSDT/`, each verified against its
  published `.CHECKSUM` (SHA-256). No credentials, no account or order
  endpoints.
- **Data start:** the first daily candle in the `2020-09` klines archive (the
  perpetual was listed during that month). This is defined before seeing any
  file. If the `2020-09` archive is missing, the exam is BLOCKED; no other
  month is searched for.
- **Data end:** 2026-11-27 (the same end as the v1 hold-out).
- Candles must be contiguous from data start to data end. Funding must cover
  every day of the evaluation period. Any gap, checksum mismatch or invalid
  price makes the run BLOCKED, with nothing interpolated or substituted.

## Evaluation period

- **Warm-up:** the first 200 days from data start (SMA-200 needs 200 closes).
  Indicators only, no trades. This is the same rule the v1 development segment
  used to pick its first day.
- **Exam:** from data start + 200 days to **2026-11-27**, evaluated **once**.
  The rule was never developed, tuned or checked on SOL, so the whole period
  is out of sample for the rule.
- **Informational only:** the same metrics for 2024-01-01 to 2026-11-27 (the
  v1 hold-out window), for comparison with BTC/ETH. They do not enter the
  decision.

## Portfolio and costs

- 10,000 USDT of PAPER capital in **one SOL sleeve**. (v1 split 10,000 into
  two sleeves; with one instrument the whole capital goes to it. Sizing per
  sleeve is otherwise identical: `min(1.0, 0.20 / vol_30d)`.)
- Fee 0.10% and slippage 0.05% per side, actual historical funding,
  liquidation at 0.5% maintenance margin, last day at net liquidation, Decimal
  arithmetic, independent ledger reconciliation. All as in v1.

## Benchmarks (same period, same costs)

- **Buy & hold:** SOLUSDT perpetual long at 1.0x, entered once, funding
  charged.
- **Long/flat:** same rule, SHORT becomes flat. Reported only.

## GO/NO_GO gates (all must pass; identical to v1)

1. Net return after fees, slippage and funding > 0.
2. Annualized Sharpe (daily, √365, risk-free 0) ≥ 0.50.
3. Sharpe ≥ the buy & hold Sharpe.
4. Maximum drawdown ≤ 35% and ≤ 0.75 × the buy & hold maximum drawdown.
5. At least 10 completed direction changes.
6. At least 2 of every 3 calendar years in the period have net return > 0
   (partial first and last years count as years, as in v1).
7. Ledger reconciliation status is `RECONCILED`.

Missing or non-finite metrics fail closed.

## What each outcome means (decided now)

- **GO:** SOL may be added to the dashboard as its own sleeve, for demo
  practice only, in a separate PR. It then also enters the forward PAPER
  record. This authorizes nothing beyond PAPER and demo practice.
- **NO_GO:** SOL keeps showing "sin señal". The rule is **not** adjusted to
  make SOL pass. Any SOL-specific idea would be a new strategy with its own
  pre-registration and its own untouched data.
- **BLOCKED** (data problem): not an evaluation. It may be re-run only after
  the data problem is fixed, and the report must say so.

## Amendment 1 (2026-12-05, before any evaluation)

The first dispatch (run 47531671379) stopped at data validation, before any
simulation or metric was computed: BLOCKED with "falta o se duplica la vela
del 2022-02-26". A timestamps-only diagnostic (no prices, run 47531838849)
found that Binance's **monthly** `SOLUSDT-1d-2022-02` archive has 25 rows and
lacks 2022-02-26, 27 and 28. Binance's official **daily** archives for those
days exist. BTC and ETH have all 28 rows. A second timestamps-only check of every month
(run 47532040399) found one more gap, 2022-04-01 and 2022-04-02 in the April monthly
archive, also present as daily archives. Funding archives cover every day.

Data fix, decided without seeing any result: a day that is absent from its
monthly klines archive is taken from the official daily klines archive for
that day (`futures/um/daily/klines/SOLUSDT/1d/`), verified against its own
`.CHECKSUM`. Days present in the monthly archive are never replaced. Nothing
is interpolated, and a day missing from both archives is still BLOCKED. The
report lists every day taken from a daily archive. The rule, period, costs,
capital and gates are unchanged, and the exam is still evaluated once.

## Single evaluation

The exam runs only via the `trend-ls-v1-sol-exam.yml` workflow. It is
dispatched by hand from `main` with the confirmation text
`EVALUATE_SOL_EXAM_ONCE`. The workflow refuses to run again once a successful
run exists. The full report is published whatever the result.

## Known limitations (stated in advance)

- SOL is strongly correlated with BTC and ETH, so this is not independent
  evidence that trend-following works in general.
- SOL's general price history (the 2021 rally, the 2022 collapse) is public
  knowledge. The rule's parameters were fixed on 2026-11-28 for BTC/ETH and
  are not changed here, which limits but does not remove that bias.
- The earlier AdvancedStrategy NO_GO on SOLUSDT (run #788, 1-hour bars) is a
  different strategy. It was not used to choose anything here.
- Daily-open fills ignore intraday gaps and the thinner liquidity SOL had in
  2020–2021.
- About 5.5 years with a slow rule is still a limited number of decisions. A
  GO is evidence, not proof.

## Safety

PAPER research only. No exchange credentials, no orders, no live endpoints.
A GO does not authorize DEMO, TESTNET or LIVE trading.
