"""Probabilistic and Deflated Sharpe Ratio (Bailey & López de Prado, 2012/2014). Descriptive only.

All Sharpe ratios here are per period (daily, not annualized) unless a name says
``annualized``. Kurtosis is the raw fourth standardized moment (normal = 3).

PSR(SR*) = Φ( (SR − SR*) · √(T − 1) / √(1 − γ3·SR + (γ4 − 1)/4 · SR²) )

Expected maximum Sharpe of N independent trials of pure noise:
SR0 = √V · ((1 − γ)·Φ⁻¹(1 − 1/N) + γ·Φ⁻¹(1 − 1/(N·e))), with γ the Euler–Mascheroni constant.

The variance V of the Sharpe estimates across trials is unknown for this
project's heterogeneous trials, so V is taken as the estimator variance of
this series, (1 − γ3·SR + (γ4 − 1)/4 · SR²)/(T − 1). That models the other
trials as noise with the same length and shape, a common assumption when the
trials' own Sharpe ratios are not comparable. DSR = PSR(SR0).
"""
from __future__ import annotations

import math
from statistics import NormalDist

EULER_GAMMA = 0.5772156649015329
_NORMAL = NormalDist()


def moments(returns: list) -> dict:
    values = [float(r) for r in returns]
    n = len(values)
    if n < 3:
        raise ValueError("Se necesitan al menos 3 retornos")
    mean = sum(values) / n
    centered = [v - mean for v in values]
    m2 = sum(c * c for c in centered) / n
    if m2 == 0:
        raise ValueError("Retornos sin variación")
    sample_std = math.sqrt(sum(c * c for c in centered) / (n - 1))
    skew = (sum(c ** 3 for c in centered) / n) / m2 ** 1.5
    kurtosis = (sum(c ** 4 for c in centered) / n) / m2 ** 2
    return {"n": n, "mean": mean, "std": sample_std, "sharpe": mean / sample_std,
            "skew": skew, "kurtosis": kurtosis}


def sharpe_estimator_variance(sharpe: float, skew: float, kurtosis: float, n: int) -> float:
    return (1 - skew * sharpe + (kurtosis - 1) / 4 * sharpe ** 2) / (n - 1)


def probabilistic_sharpe(sharpe: float, benchmark: float, skew: float, kurtosis: float, n: int) -> float:
    return _NORMAL.cdf((sharpe - benchmark) / math.sqrt(sharpe_estimator_variance(sharpe, skew, kurtosis, n)))


def expected_max_sharpe(trials: int, variance: float) -> float:
    if trials < 1:
        raise ValueError("Al menos 1 prueba")
    if trials == 1:
        return 0.0
    z1 = _NORMAL.inv_cdf(1 - 1 / trials)
    z2 = _NORMAL.inv_cdf(1 - 1 / (trials * math.e))
    return math.sqrt(variance) * ((1 - EULER_GAMMA) * z1 + EULER_GAMMA * z2)


def deflated_sharpe(returns: list, trials_list, periods_per_year: int = 365) -> dict:
    m = moments(returns)
    variance = sharpe_estimator_variance(m["sharpe"], m["skew"], m["kurtosis"], m["n"])
    rows = []
    for trials in trials_list:
        sr0 = expected_max_sharpe(trials, variance)
        rows.append({"trials": trials, "sr0_daily": sr0,
                     "sr0_annualized": sr0 * math.sqrt(periods_per_year),
                     "dsr": probabilistic_sharpe(m["sharpe"], sr0, m["skew"], m["kurtosis"], m["n"])})
    return {
        "observations": m["n"], "sharpe_daily": m["sharpe"],
        "sharpe_annualized": m["sharpe"] * math.sqrt(periods_per_year),
        "skew": m["skew"], "kurtosis": m["kurtosis"],
        "psr_vs_zero": probabilistic_sharpe(m["sharpe"], 0.0, m["skew"], m["kurtosis"], m["n"]),
        "trials": rows,
        "assumption": "V = varianza del estimador de Sharpe de esta serie (las otras pruebas se modelan como ruido).",
    }
