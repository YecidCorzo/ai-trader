# Trend long/short v1: implementation and run procedure

Implements the pre-registered protocol in
[`docs/research/trend-long-short-daily-v1-preregistration.md`](research/trend-long-short-daily-v1-preregistration.md)
(`TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1`). The pre-registration is
authoritative. This file only records how it is implemented.

PAPER research only. No credentials, no account or order endpoints, no
DEMO/TESTNET/LIVE orders.

## Components

| File | Role |
|---|---|
| `backend/services/binance_vision_data.py` | Downloads monthly `data.binance.vision` USDT-M perpetual files (1d klines, fundingRate), verifies each `.CHECKSUM` (SHA-256), parses to `Decimal` and fails closed on gaps, duplicates, missing funding days or invalid values |
| `backend/services/trend_long_short.py` | Signal (SMA 50/100/200 votes, 30-day volatility), sleeve simulator, independent ledger replay, portfolio metrics and the 7 gates |
| `scripts/run_trend_long_short_v1.py` | Runner: writes the full JSON report and prints a summary |
| `.github/workflows/trend-long-short-v1.yml` | CI execution (development by branch push; hold-out by manual dispatch on `main`) |

## Implementation details fixed before any data retrieval

The pre-registration leaves these open. They are fixed here and covered by
tests:

- **Data start:** 2020-01-01, the first monthly file published on
  `data.binance.vision` for both perpetuals (verified 2026-11-28). The warm-up
  runs up to each segment start. At least 200 daily closes are required
  before the first decision.
- **Funding timing:** an event at exactly 00:00:00 UTC applies to the position
  held before that day's open fill. Later events that day apply to the
  position after the fill. The notional of every event uses that day's open.
- **Liquidation:** a sleeve is liquidated when its equity at the day's worst
  price (low for LONG, high for SHORT) is at or below a 0.5% maintenance
  margin. The forced close is set where equity is zero, so the whole sleeve is
  lost, and the sleeve then stays flat.
- **Funding coverage:** every input funding event in the period must appear
  in the ledger exactly once, in intra-day order.
- **End of period:** the last day is valued at net liquidation, closing at the
  close with adverse slippage and the exit fee.
- **Volatility:** sample standard deviation (n-1) of 30 daily log returns × √365.
- **Rebalancing:** the target quantity is computed at the close and filled
  unchanged at the next open.
- **Direction changes (gate 5):** fills that move a position from LONG to
  SHORT or the reverse. Moves to or from flat are reported separately as
  `exposure_changes`.
- **Calendar segments (gate 6):** each calendar year inside the segment,
  measured from the previous year-end equity (or initial capital). A year
  passes if its return is above 0; at least 2 of 3 must pass.
- **Arithmetic:** `Decimal` with 34 significant digits, round half even.

## Deviations from the pre-registration (recorded, not hidden)

1. **Development segment start: 2020-07-19 instead of 2020-07-01.** Monthly
   USDT-M files on `data.binance.vision` start in 2020-01. The first CI run
   (Actions run `46198177538`) failed closed with a 404 for 2019-12.
   2020-01-01 to 2020-06-30 is 182 days, fewer than the 200 that SMA-200
   needs, and mixing in spot data is excluded by the pre-registration. The
   development segment is informational only. **The hold-out period, rules,
   costs and gates are unchanged.**
2. **Hold-out exposure during a data-format check.** To confirm file
   availability and format, a temporary read-only diagnostic workflow (Actions
   run `46198423289`) listed the published files and printed the first two
   rows of the 2026-10 BTCUSDT daily klines. Those rows are raw prices inside
   the hold-out window. No strategy, signal or performance figure was
   computed on hold-out data. It is disclosed here because the hold-out is
   meant to be unseen.

## Reconciliation (gate 7)

`reconcile_sleeve_ledger()` replays every sleeve ledger against the raw
candles and funding. It checks:
- each fill price equals the open with adverse slippage;
- each fee equals 0.10% of the fill notional;
- each funding event exists in the data and is charged on the actual position
  at that day's open;
- each liquidation is justified by the day's worst price;
- cash, position and equity match the published daily rows exactly.

Any mismatch makes the run `BLOCKED` (exit code 1).

## How to run

Development segment (informational, data up to 2023-12-31 only; hold-out data
is never downloaded):

```sh
git push origin HEAD:research/trend-ls-v1-development-run-<date>
```

The workflow uploads `trend-long-short-v1-development-<run>` and prints the
summary in the job log.

Hold-out (evaluated **once**, only after this code is merged to `main`):

- GitHub → Actions → *Trend long/short v1* → *Run workflow* on `main` with
  confirmation `EVALUATE_HOLDOUT_ONCE`.
- The monthly November 2026 funding and kline files must already be
  published. Until then the run fails closed as `BLOCKED` without producing a
  decision. Run it after Binance publishes them, normally in the first days
  of December 2026.
- Publish the result as-is, GO or NO_GO, under `docs/research/`.
- **Single-evaluation guard:** the workflow refuses a dispatch run when any of
  these is true:
  - it is not on `main`;
  - the confirmation text is wrong;
  - it is a re-run (`run_attempt > 1`);
  - an earlier dispatch run of this workflow already succeeded.

  A successful dispatch run means a completed evaluation. A BLOCKED run (for
  example, data not yet published) exits 1, so it does not use up the single
  evaluation.

  This is a process control, not a cryptographic one: a repository admin
  could delete workflow runs. Treat any second hold-out result as invalid.

Locally:

```sh
PYTHONPATH=backend python scripts/run_trend_long_short_v1.py --segment development \
  --output artifacts/trend_long_short_v1_development.json
```

## Known limitations

- Fills at the daily open ignore intraday gaps and liquidity.
- Funding notional uses the day's open, not the mark at each funding time.
- The data source and its checksums come from Binance. The loader verifies
  integrity, not correctness against other venues.
- The decision applies to PAPER evaluation only.

## Learning loop: journal, loss analysis and degradation monitor

`backend/services/strategy_journal.py` records what happened. It never changes
v1 rules or decisions.

- **Trade journal:** each holding segment (from one change of position sign
  to the next, a liquidation or the end of the period) records:
  - direction, dates and holding days;
  - net P&L as the exact change in sleeve equity;
  - fees, slippage and funding, with flip fills split between the old and new
    trade;
  - maximum adverse and favorable excursion;
  - the entry signal features (votes, volatility, leverage).

  The journal must account for every fee and funding unit, and its P&L must
  add up to the sleeve P&L, or it raises an error.
- **Loss breakdown:** groups trades by direction, by entry-volatility tercile
  (low, mid, high), by exit reason and by symbol.
- **Degradation monitor:** compares realized daily returns with a reference
  distribution. The thresholds are fixed and declared in advance:
  - `REDUCE` (exposure 0.5) if drawdown exceeds 1.0× the reference maximum
    drawdown, or if the cumulative z-score is below −2;
  - `HALT` (exposure 0) above 1.5× the reference drawdown, or a z-score below −3;
  - `WARN` for a z-score below −1;
  - the z-score is used only with at least 30 days of data.

  The monitor only recommends. Applying a recommendation to forward PAPER
  needs an explicit, versioned decision.

The runner adds a `learning` section to every completed report and writes
`<output>.journal.md`, which the workflow uploads with the JSON.

Lessons from the journal are **not** applied to v1. A candidate change becomes
a new pre-registered version that is evaluated only on data it has not seen.

### "Salud de la estrategia" panel (display only)

`GET /api/strategy-health` shows the forward PAPER degradation monitor on the
dashboard as a traffic light with beginner explanations (issue #176). The
forward record logic lives in `backend/services/trend_forward_record.py`,
shared unchanged with `scripts/run_trend_ls_v1_forward.py`; its only addition
is `reference_daily` (mean and standard deviation of the reference daily
returns) for the ±2σ "normal band". Before 30 forward days an `OK` is shown as
"aún pocos datos" (grey); drawdown alarms are shown whenever they fire.

The first call of each UTC day rebuilds the record from verified archives
(1–2 minutes) and is then cached in memory; a `BLOCKED` record is not cached
and returns 503. The panel opens or closes nothing and changes no rule,
parameter or threshold.

### "Rachas y tamaño" box (display only)

`/api/trend-signals` also returns `streaks` (issue #177, `backend/services/losing_streaks.py`):
closed trades rebuilt from the dashboard's direction changes (next daily open,
v1 exposure at entry, v1 fee and slippage, **no funding**, so approximate), the
longest losing streak and what it cost with v1 sizing, and the exact probability
of runs of 5, 10 or 15 losses in 100 trades at the development-run win rate
(24%, PR #150). The dashboard shows what such a streak does to the demo capital
at 1%, 3% and 5% risk per trade. It changes nothing in v1 sizing (20% volatility
target, capped at 1.0x).

### Demo journal: plan adherence (display only)

Each demo trade opened in the journal now stores what the rule said that day:
direction, entry day, the rule's entry price and the suggested cost (issue #178).
After closing, `ruleComparison` in `frontend/demo_journal.js` splits the
difference from the rule into:

- **Entry:** the price difference against the rule's open, including days of delay.
- **Exit:** the price difference against the rule's own exit, which is the next
  direction change. While the rule has not exited, it is shown as "pendiente".
- **Fees:** the difference against the backtest model of 0.15% per side.
  Funding is shown separately.

Trades against the rule are counted as a whole. Older trades without rule data
are not compared. This is local to the browser and changes no rule.

## Dashboard panel (entries and exits) and the hold-out

`GET /api/trend-signals` and the dashboard panel show the v1 direction changes
for BTC and ETH so a person can follow them manually in a demo or PAPER
account. Until the single hold-out evaluation is recorded
(`HOLDOUT_EVALUATED = False` in `backend/services/trend_signal_history.py`),
entries and exits executed on or before 2026-11-27 are hidden. Only the
current position and changes from 2026-11-28 onward are shown. The PR that
publishes the hold-out result sets the flag to `True`.

**Update 2026-12-03:** the hold-out was evaluated once (run `47062635950`, GO 7/7; see
[`research/trend-long-short-v1-holdout-run.md`](research/trend-long-short-v1-holdout-run.md)).
`HOLDOUT_EVALUATED` is now `True`, so the panel shows the full history.

### Entry guidance in the panel (display only, not part of v1)

The panel's daily instruction comes from `directAction` in
`frontend/demo_journal.js`. It never changes the rule, its sizing or its
backtest. It only advises whether a person who has **no** position should open
one today, measured from the price they would enter at now:

| Situation (rule direction stays the same) | Panel says |
| --- | --- |
| Exit within 25% of the price and RSI not extreme | `ENTRA YA` with the rule's size |
| Exit 25–40% away, or RSI beyond 30/70 in the rule's direction | `ENTRA CON LA MITAD … o ESPERA` |
| Exit 40% or more away, or RSI below 20 (SHORT) / above 80 (LONG) | `ESPERA` only, no size offered |

A position already open in the rule's direction is always `MANTÉN`. With the
opposite position open and the move too stretched, the panel says to close it
and wait. These thresholds are prudence, not tested evidence: waiting can miss
a move that would have paid.

Since 2026-12-05 the panel is laid out as one decision box, three facts (price
now, the rule's exit with its distance, and the person's own open trade), the
Bitunix steps for today's action only, and the journal. Size, risk, Take
Profit, RSI/MACD context and the chart are collapsed under "Ver más".

The "📘 Aprende" box (`explainToday` in `frontend/demo_journal.js`) explains,
with the day's numbers, why the panel says what it says, why the rule is LONG
or SHORT (the three moving-average votes), the RSI, the distance to the exit
as a possible loss, how to read the chart, 1X leverage and the daily close.
Each topic is its own collapsed dropdown. It is educational text only.

The "Volatilidad y comparar mercados" section draws the rolling 30-day
annualized volatility (`volatility_history` in
`backend/services/market_volatility.py`, same formula as the rule's sizing,
on the dashboard's spot candles; no look-ahead) for the last year, with each
day's move as bars, and one dropdown chart per coin on a shared scale. A
beginner dropdown explains what high or low volatility means using the coin's
own number. Descriptive only.

### SOLUSDT transfer exam

`docs/research/trend-long-short-v1-sol-transfer-preregistration.md`
pre-registers a single exam of the unchanged v1 rule on SOLUSDT (one sleeve,
listing + 200 days to 2026-11-27, same gates). It runs only via
`trend-ls-v1-sol-exam.yml`, dispatched from main with
`EVALUATE_SOL_EXAM_ONCE`, and refuses to run again after a completed exam.
Result (run 47545438536): **NO_GO**, 4/7 gates (`docs/research/trend-long-short-v1-sol-transfer-result.md`). SOL keeps showing "sin señal".
