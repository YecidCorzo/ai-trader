# AI Trader "Brain" v1: DRAFT design

**Status: DRAFT for the owner's review. Nothing has been trained, and no data
has been looked at for this design.** It becomes binding only when renamed
`…-preregistration.md` and merged before any training run. It builds on, and
replaces, the ML filter draft in PR #149 (`ml-exposure-filter-v0-draft.md`).

## Resumen en español (para el dueño)

- La regla v1 sigue decidiendo **LONG o SHORT**. La IA nunca cambia la
  dirección y nunca sube el riesgo por encima de v1.
- La IA hace **una sola cosa**: decidir cada día si usar el **100 %, el 50 %
  o el 0 %** del tamaño que pide la regla, según cómo está el mercado
  (tendencia, lateral o pánico) y lo bien que le ha ido a la regla en
  situaciones parecidas.
- Aprende cada mes, pero un modelo nuevo **solo sustituye al anterior si gana
  en datos que no ha visto**. Si no gana, se descarta.
- Una IA de lenguaje (como ChatGPT) **solo explica** las decisiones en
  español. Nunca decide.
- El objetivo realista es **perder menos en las malas rachas** (menos caída
  máxima) sin perder mucha ganancia. No es duplicar la rentabilidad.
- Solo se usa en el panel si supera un examen con datos futuros (mínimo 180
  días en PAPER).

## Design principle: small and checkable

Daily crypto data gives about 2,300 days per asset, and far fewer independent
episodes. A large model on that data memorizes the past. The design therefore
has **one** learned component with a narrow job, wrapped in parts that are not
learned:

| Part | Learned? | Job | Can it increase risk? |
|---|---|---|---|
| 1. v1 rule | No (frozen) | Direction (LONG/SHORT) and base size | — |
| 2. Regime features | No (fixed formulas) | Describe the market: trend strength, choppiness, stress | No |
| 3. Confidence model | **Yes** | Probability that v1's current trade pays over the next 10 days → size ×1.0, ×0.5 or ×0 | **No** (max ×1.0) |
| 4. Risk guard | No | 1x cap, daily-close exit, degradation monitor; overrides everything | No |
| 5. Champion/challenger | No (procedure) | Monthly retrain; a challenger replaces the champion only after winning on unseen days | No |
| 6. Explainer (LLM) | Pre-trained, not ours | Writes the reason in Spanish from the numbers | No: text only |

## 2. Regime features (fixed in advance, information up to close t only)

- **Trend strength:** the v1 votes; the close's distance to SMA 50/100/200 in
  %; the efficiency ratio over 30 days (|net move| / sum of |daily moves|),
  which is low in choppy markets.
- **Stress:** 30-day annualized volatility; the 10-day/60-day volatility
  ratio; the 60-day maximum drawdown; RSI-14.
- **Crowding:** mean funding rate over 7 and 30 days.
- **Rule health:** the v1 sleeve's own return over the last 60 days.

A readable label (tendencia / lateral / pánico) is derived from these with
fixed thresholds, **for the explanation only**. The model uses the numbers,
not the label.

## 3. Confidence model

- **Label:** `y_t = 1` if v1's sleeve equity at the close of `t + 10` is above
  its equity at the close of `t`, net of all costs, from the reconciled v1
  ledger. Otherwise 0.
- **Primary model (decides):** L2-regularized logistic regression on
  standardized features, `C = 0.1`, fixed in advance and not tuned.
- **Mapping:** `p ≥ 0.55` → ×1.0; `0.40 ≤ p < 0.55` → ×0.5; `p < 0.40` → ×0
  (flat). The multiplier applies to v1's target quantity: it never flips
  direction and never exceeds ×1.0. To limit turnover, the multiplier changes
  only when the new value persists for 2 consecutive closes.
- **Reported only:** a small gradient-boosted tree (depth ≤ 3, ≤ 100 trees).
  It can never replace the primary after results are seen.
- **Universe:** BTC and ETH. SOL only if its pre-registered transfer exam is a
  GO, and only as a separate evaluation.

## 4. Risk guard (unchanged from v1, never learned)

Leverage ≤ 1.0x, exit only on the daily close, liquidation modelled, and the
degradation monitor (OK/WARN/REDUCE/HALT) can force ×0. The AI cannot override
any of it.

## 5. Learning without self-deception (champion/challenger)

1. **Research (informational):** purged, expanding walk-forward on 2020-07-19
   to 2026-11-27. Test folds of 180 days, with the 10 label days plus a 5-day
   embargo purged from training. Reported: Brier score against the base rate,
   AUC, and the Sharpe, max drawdown and net return of filtered v1 against
   plain v1 in each fold. **This cannot promote the model.**
2. **Freeze:** the first champion is trained once, then its weights are hashed
   and committed.
3. **Forward exam:** it runs next to plain v1 in the daily forward PAPER
   record. It is accepted after **at least 180 forward days** only if:
   - filtered Sharpe ≥ plain v1 Sharpe;
   - filtered max drawdown ≤ plain v1 max drawdown;
   - its Brier score beats the base rate;
   - its ledger reconciles.
4. **Monthly challenger:** retrained on all data to date and frozen. It runs
   forward in shadow mode and replaces the champion only after beating it on
   the same ≥ 90 unseen forward days, under the same criteria. A challenger
   that loses is recorded and discarded.
5. **Never:** change features, horizon, thresholds or `C` after seeing forward
   results. Any such change is a new design version with its own forward
   exam.

## The owner's demo journal

The owner's own trades are too few to train on. They are used to measure the
gap between the rule and real execution (entry delay, fees, skipped days),
which the dashboard reports. They are not used as training labels.

## 6. Explainer

An LLM receives only the day's numbers: v1 direction, regime features, `p`,
the multiplier and the reason. It writes 2–3 sentences in Spanish. If it is
unavailable, the dashboard shows a fixed template instead. Its text never
feeds back into any decision.

## What "success" means (stated now)

- **Expected at best:** a smaller max drawdown at a similar Sharpe. With the
  v1 hold-out at a 28% max drawdown, a credible win looks like 20–24%.
- **Likely failure mode:** the model mostly says ×1.0 and adds nothing. That
  is an acceptable, honest outcome, and v1 then stays as it is.

## Dependencies and safety

- Dependency: `scikit-learn`, pinned. The LLM explainer is optional and
  display-only.
- PAPER only: no credentials, no orders. Acceptance authorizes only showing
  the multiplier in the dashboard for demo practice.
