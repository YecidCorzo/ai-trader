# Trend long/short v1: deflated Sharpe of the hold-out (descriptive)

- **Issue:** #175. **Run:** GitHub Actions 47582832118 (2026-12-06), `scripts/run_trend_ls_v1_dsr.py`.
- **What it is:** a re-analysis of the **already evaluated** hold-out (run
  47062635950, GO). The same long/short daily returns are rebuilt from the
  same checksummed files. The Sharpe matches the published 0.5176 exactly (the
  script fails otherwise). No gate is re-run, no decision is produced, and **the
  GO and v1 do not change**.
- **Method:** Bailey & López de Prado probabilistic and deflated Sharpe
  (`backend/services/deflated_sharpe.py`), cross-checked against an independent
  implementation (TradingCalc `workflow.run_dsr` 2.17.0) in the tests.
  Assumption: the other trials are modeled as noise with the same length and
  shape (V = this series' Sharpe estimator variance), because the earlier
  trials (1h, other assets) have no comparable Sharpe.

## Result

1,062 daily returns · annualized Sharpe 0.5176 · skew 0.13 · kurtosis 6.97 (fat tails).

| Trials (N) | Best-of-N Sharpe expected by luck (annualized) | DSR |
|---:|---:|---:|
| 1 | 0.000 | 0.812 |
| 2 | 0.304 | 0.642 |
| **3** | **0.500** | **0.512** |
| 4 | 0.616 | 0.433 |
| 5 | 0.699 | 0.379 |
| 10 | 0.922 | 0.245 |
| 20 | 1.113 | 0.155 |
| 50 | 1.333 | 0.082 |

DSR is the probability that the true Sharpe is above what the best of N
noise trials would show. The [registry](hypotheses-registry.md) documents
**at least 3** trials that led to v1, plus unknown informal ones.

## Honest reading

1. **On its own, the hold-out is moderately convincing.** If v1 had been the
   only idea ever tested, there would be about an 81% probability that its true
   Sharpe is above 0.
2. **Once the earlier failed ideas are counted, it is close to a coin flip.**
   With 3 documented trials, DSR ≈ 0.51. With more informal trials it drops
   further. The 0.518 Sharpe is roughly what the best of 3 random strategies
   would show.
3. **Consequences.** None for the rules: the GO was pre-registered and stands.
   But it supports what the hold-out document already said: this is a thin
   pass, not proof. The 90 days of forward PAPER and the degradation monitor
   (#176) are what will actually tell. **No LIVE trading** follows from this.
4. **Going forward:** every new hypothesis is added to the registry **before**
   it is evaluated, so the count stays honest.
