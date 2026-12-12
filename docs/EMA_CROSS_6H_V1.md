# EMA cross 6h v1: implementation notes

PAPER research only. The rules, costs, data split and gates are fixed by the
pre-registration and are not repeated or changed here:
[docs/research/ema-cross-6h-v1-preregistration.md](research/ema-cross-6h-v1-preregistration.md)
(config `EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1`, hypothesis 5 in the
[registry](research/hypotheses-registry.md)).

Nothing in this experiment is used by the dashboard, the daily trend rule v1,
the PAPER ledger or the MCP server.

## Files

| File | Role |
|---|---|
| `backend/services/binance_vision_intraday.py` | Loads checksummed 6h klines and funding from `data.binance.vision`. Reuses the validation of `binance_vision_data.py` without changing it. |
| `backend/services/ema_cross_6h.py` | Rules, simulator, independent ledger reconciliation, trade list, metrics and gates. |
| `scripts/run_ema_cross_6h_v1.py` | Runs one segment and writes the JSON report plus a `.trades.md` list of every trade. |
| `.github/workflows/ema-cross-6h-v1.yml` | Development runs on push; the single hold-out evaluation by manual dispatch from `main`. |
| `tests/test_ema_cross_6h.py` | Loader, rules, simulator, reconciliation, gates and runner guards. |

## Details the pre-registration leaves open (fixed before any data was retrieved)

- EMAs are computed in `Decimal` (34 digits) with the same recursive formula
  as `backend/indicators/ema.py`, seeded with the first close from
  2020-01-01. Development and hold-out runs therefore see identical EMA values
  wherever their data overlap.
- The first decision is taken at the close of the last warm-up candle, so a
  cross on that close can be filled at the first open of the segment (as in v1).
- Fees, slippage, maintenance margin and capital are imported from
  `trend_long_short.py`, so they are identical to v1 by construction.
- Daily risk metrics reuse v1's `portfolio_metrics` on the equity at each
  18:00 UTC candle close.
- A trade's net P&L is the price move times quantity, minus both fees and the
  funding paid while it was open. Flat sleeves pay no funding, so the sum of
  trade P&L equals the sleeve's equity change.
- The reconciliation also rejects any fill that is not an entry from flat or
  an exit to flat, so a same-step reversal cannot slip in.

## How to run

Development (informational, downloads data only up to 2023-12-31): push a
branch named `research/ema-cross-6h-v1-development-run-<anything>`, or locally:

```sh
PYTHONPATH=backend python scripts/run_ema_cross_6h_v1.py --segment development \
  --output artifacts/ema_cross_6h_v1_development.json
```

Hold-out (once, decides GO/NO_GO): GitHub → Actions → *EMA cross 6h v1* →
*Run workflow* on `main`, typing `EVALUATE_HOLDOUT_ONCE`. The workflow refuses
a second successful evaluation, a re-run attempt and any branch other than
`main`.
