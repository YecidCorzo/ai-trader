# EMA cross 6h v1: development run (informational)

- **Config:** `EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1`
  ([pre-registration](ema-cross-6h-v1-preregistration.md))
- **Run:** GitHub Actions run 48974504727 (push to
  `research/ema-cross-6h-v1-development-run-1`), 2026-12-12, at `53498d0`.
  Data downloaded only up to 2023-12-31.
- **Period:** 2020-07-01 to 2023-12-31. Status `COMPLETED`, decision
  `INFORMATIONAL_NO_GO`. Informational only: it did not change any rule and
  did not decide anything.
- **Summary as printed by the run:**
  [ema-cross-6h-v1-development-run-summary.json](ema-cross-6h-v1-development-run-summary.json).

| Portfolio | Net return | Sharpe | Max drawdown | 2020 (from Jul) | 2021 | 2022 | 2023 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Rule, long/short | −55.85% | −1.738 | 60.02% | +1.8% | −16.9% | −35.4% | −19.2% |
| Rule, long only | −29.36% | −0.976 | 35.91% | +4.0% | −6.8% | −23.4% | −4.8% |
| Buy & hold, 1× perpetual | −100% | −16.78 | 100% | +198.5% | +159.1% | −100% | −100% |

Long/short: 214 trades, 87 winners (40.7%). Price moves before costs
−4,039 USDT, fees −1,604, funding +58 net received; LONG −2,271, SHORT
−3,313. Exits: 117 stops, 91 targets, 6 opposite crosses. Ledgers
reconciled for every sleeve.

Buy & hold was liquidated in both sleeves in 2022 after paying about
30,900 USDT of funding through 2021, the same behaviour reported in the v1
[development run](trend-long-short-v1-development-run.md) (−100%, Sharpe
−17.0). The gates were evaluated only on the hold-out
([result](ema-cross-6h-v1-holdout-run.md)).
