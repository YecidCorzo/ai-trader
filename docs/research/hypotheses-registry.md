# Registry of evaluated hypotheses (append only)

Every strategy hypothesis evaluated on data counts as a "trial": the more of
them we test, the more likely it is that one passes by luck. This registry
lists **all** of them, including failures. Rows are only ever appended, never
removed or edited, except to add a link.

| # | Date | Hypothesis / config | Data | Result | Link |
|---:|---|---|---|---|---|
| 0 | before 2026-11 | Early EMA/RSI/MACD/ATR/VWAP signals and dashboard backtests (`EmaRsiStrategy`, ad-hoc backtests and walk-forwards). Not pre-registered; how many variants were looked at was not recorded | SOL/USDT and others, 5m–1h | Not formally evaluated. Unknown number of informal trials | `backend/strategies/`, `backend/services/backtest_service.py` |
| 1 | 2026-11 | AdvancedStrategy `SOLUSDT-1H-10000-5000-1000-1000-1000-v1` | SOL/USDT 1h, 4 OOS folds | **NO_GO** (2/7) | [run #788](advanced-strategy-acceptance-SOLUSDT-1h-run-788.md) |
| 2 | 2026-11 | AdvancedStrategy multi-symbol `ADV-MULTI-9USDT-1H-…-v2` | 9 USDT pairs, 1h | **NO_GO** | [run #14](advanced-strategy-acceptance-multi-symbol-v2-run-14.md) |
| 3 | 2026-12-03 | Trend long/short `TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1` | BTC+ETH perps 1d, hold-out 2024-01..2026-11 | **GO** (7/7, thin margin) | [hold-out](trend-long-short-v1-holdout-run.md) |
| 4 | 2026-12-05 | Transfer exam of the unchanged v1 rule to SOLUSDT | SOL perp 1d | **NO_GO** (4/7) | [result](trend-long-short-v1-sol-transfer-result.md) |
| 5 | 2026-12-12 | EMA 5/21 cross toward EMA 55, stop EMA 13 `EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1` | BTC+ETH perps 6h, hold-out 2024-01..2026-11 | Pending (registered, not evaluated) | [pre-registration](ema-cross-6h-v1-preregistration.md), [hold-out result](ema-cross-6h-v1-holdout-run.md) |
| 5 (result) | 2026-12-13 | Single hold-out evaluation of row 5 (same trial, not a new one) | BTC+ETH perps 6h, 2024-01-01..2026-11-30 | **NO_GO** (2/7) | [hold-out](ema-cross-6h-v1-holdout-run.md) |

Row 4 tested the **already chosen** rule on another coin, so it did not select
v1 and does not add to v1's selection count. It does count for the family:
the rule did not transfer.

**Trials that led to choosing v1: at least 3** (rows 1–3), plus an unknown
number of informal ones (row 0). Any new hypothesis is added here **before**
it is evaluated.
