"""Lab Cuantitativo, fase 1: detector de régimen de mercado (PAPER, experimental).

A 3-state Gaussian hidden Markov model (diagonal covariance) fitted with
Baum-Welch on two daily features:

* the 20-day trailing log return (where the market is heading), and
* the log of the 20-day realised volatility (how nervous it is).

States are named by their mean 20-day return: ``alcista`` (highest),
``lateral`` and ``bajista`` (lowest). The regime of a day comes from the
*filtered* probabilities (forward algorithm). The timeline and the crisis
table use parameters fitted on the whole history, so they are descriptive;
only the hold-out test is free of look-ahead (model fitted before the test).

Pure Python on purpose: the backend has no numpy dependency.

This module decides nothing on its own. It reports the regime, what the
regime would allow (LONG, SHORT or stay out) and an honest hold-out test in
which the model is trained only on data before the test period.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

STATES = ("alcista", "lateral", "bajista")
STATE_NAMES = {
    "alcista": "Tendencia alcista",
    "lateral": "Lateral",
    "bajista": "Tendencia bajista",
}
ACTIONS = {"alcista": "LONG", "lateral": "NO OPERAR", "bajista": "SHORT"}

WINDOW = 20                 # days in the trailing return and volatility
MIN_CONFIDENCE = 0.60       # below this the regime is "incierto": stay out
HOLDOUT_DAYS = 365          # last year is never seen while training the test model
MIN_TRAIN_DAYS = 500
MAX_ITER = 200
TOL = 1e-7
VAR_FLOOR = 1e-3            # on standardised features
COST_PER_SIDE = 0.001       # 0.1 % per side, same as the rest of AI Trader
PERIODS_PER_YEAR = 365

CRISES = (
    ("Fondo del mercado bajista de 2018", "2018-11-20"),
    ("Desplome por la COVID", "2020-03-12"),
    ("Caída de mayo de 2021", "2021-05-19"),
    ("Hundimiento de Terra/LUNA", "2022-05-12"),
    ("Quiebra de FTX", "2022-11-09"),
)


class RegimeError(ValueError):
    """Not enough or malformed data to fit the regime model."""


# ---------------------------------------------------------------- data

def parse_daily_candles(rows: list) -> list:
    """Binance kline rows -> [(YYYY-MM-DD, close)] in time order, deduplicated."""
    out = {}
    for row in rows:
        try:
            day = datetime.fromtimestamp(int(row[0]) / 1000, tz=timezone.utc).date().isoformat()
            close = float(row[4])
        except (TypeError, ValueError, IndexError) as error:
            raise RegimeError("Velas diarias con formato inválido") from error
        if not close > 0 or not math.isfinite(close):
            raise RegimeError("Velas diarias con un precio no válido")
        out[day] = close
    return sorted(out.items())


def build_features(closes: list) -> list:
    """Per day t >= WINDOW: (trailing log return, log realised volatility)."""
    if len(closes) <= WINDOW + 1:
        raise RegimeError("Faltan velas para calcular el régimen")
    logs = [math.log(c) for c in closes]
    rets = [0.0] + [logs[i] - logs[i - 1] for i in range(1, len(logs))]
    feats = []
    for t in range(WINDOW, len(closes)):
        window = rets[t - WINDOW + 1:t + 1]
        trend = logs[t] - logs[t - WINDOW]
        vol = math.sqrt(sum(r * r for r in window) / WINDOW)
        feats.append((trend, math.log(max(vol, 1e-6))))
    return feats


def _standardiser(feats: list):
    dims = len(feats[0])
    means = [sum(f[d] for f in feats) / len(feats) for d in range(dims)]
    stds = []
    for d in range(dims):
        var = sum((f[d] - means[d]) ** 2 for f in feats) / len(feats)
        stds.append(math.sqrt(var) if var > 0 else 1.0)
    return lambda f: tuple((f[d] - means[d]) / stds[d] for d in range(dims))


# ---------------------------------------------------------------- HMM

def _log_gauss(x, mean, var):
    total = 0.0
    for d in range(len(x)):
        total += -0.5 * (math.log(2 * math.pi * var[d]) + (x[d] - mean[d]) ** 2 / var[d])
    return total


def _emissions(obs, model):
    k = len(model["start"])
    rows = []
    for x in obs:
        logs = [_log_gauss(x, model["means"][j], model["vars"][j]) for j in range(k)]
        top = max(logs)
        rows.append(([math.exp(v - top) for v in logs], top))
    return rows


def _forward(obs, model):
    """Scaled forward pass: filtered probabilities and log-likelihood."""
    k = len(model["start"])
    trans = model["trans"]
    emis = _emissions(obs, model)
    alphas, scales, loglik = [], [], 0.0
    prev = None
    for t, (e, top) in enumerate(emis):
        if prev is None:
            a = [model["start"][j] * e[j] for j in range(k)]
        else:
            a = [sum(prev[i] * trans[i][j] for i in range(k)) * e[j] for j in range(k)]
        s = sum(a)
        if not s > 0:
            a, s = [1.0 / k] * k, 1.0
        a = [v / s for v in a]
        loglik += math.log(s) + top
        alphas.append(a)
        scales.append(s)
        prev = a
    return alphas, scales, emis, loglik


def filtered_probabilities(obs, model):
    return _forward(obs, model)[0]


def _initial_model(obs, k):
    # Deterministic start: split the days into k groups by trend tercile.
    order = sorted(range(len(obs)), key=lambda i: obs[i][0])
    dims = len(obs[0])
    means, variances = [], []
    for g in range(k):
        idx = order[g * len(order) // k:(g + 1) * len(order) // k]
        m = [sum(obs[i][d] for i in idx) / len(idx) for d in range(dims)]
        v = [max(sum((obs[i][d] - m[d]) ** 2 for i in idx) / len(idx), VAR_FLOOR) for d in range(dims)]
        means.append(m)
        variances.append(v)
    trans = [[0.95 if i == j else 0.05 / (k - 1) for j in range(k)] for i in range(k)]
    return {"start": [1.0 / k] * k, "trans": trans, "means": means, "vars": variances}


def fit_hmm(obs: list, k: int = 3) -> dict:
    """Baum-Welch on standardised observations. Deterministic."""
    if len(obs) < 3 * k:
        raise RegimeError("Faltan datos para entrenar el modelo")
    model = _initial_model(obs, k)
    dims = len(obs[0])
    previous = -math.inf
    iterations = 0
    for iterations in range(1, MAX_ITER + 1):
        alphas, scales, emis, loglik = _forward(obs, model)
        n = len(obs)
        # backward pass, same scaling
        betas = [None] * n
        betas[-1] = [1.0] * k
        for t in range(n - 2, -1, -1):
            e = emis[t + 1][0]
            nxt = betas[t + 1]
            betas[t] = [sum(model["trans"][i][j] * e[j] * nxt[j] for j in range(k)) / scales[t + 1]
                        for i in range(k)]
        gammas = []
        for t in range(n):
            g = [alphas[t][j] * betas[t][j] for j in range(k)]
            s = sum(g) or 1.0
            gammas.append([v / s for v in g])
        xi_sum = [[0.0] * k for _ in range(k)]
        for t in range(n - 1):
            e = emis[t + 1][0]
            denom = 0.0
            cell = [[0.0] * k for _ in range(k)]
            for i in range(k):
                for j in range(k):
                    v = alphas[t][i] * model["trans"][i][j] * e[j] * betas[t + 1][j]
                    cell[i][j] = v
                    denom += v
            denom = denom or 1.0
            for i in range(k):
                for j in range(k):
                    xi_sum[i][j] += cell[i][j] / denom
        # M-step
        start = gammas[0]
        trans = []
        for i in range(k):
            row_total = sum(xi_sum[i]) or 1.0
            trans.append([max(v / row_total, 1e-6) for v in xi_sum[i]])
            s = sum(trans[i])
            trans[i] = [v / s for v in trans[i]]
        means, variances = [], []
        for j in range(k):
            w = sum(g[j] for g in gammas) or 1e-12
            m = [sum(gammas[t][j] * obs[t][d] for t in range(n)) / w for d in range(dims)]
            v = [max(sum(gammas[t][j] * (obs[t][d] - m[d]) ** 2 for t in range(n)) / w, VAR_FLOOR)
                 for d in range(dims)]
            means.append(m)
            variances.append(v)
        model = {"start": [max(v, 1e-6) for v in start], "trans": trans, "means": means, "vars": variances}
        s = sum(model["start"])
        model["start"] = [v / s for v in model["start"]]
        if loglik - previous < TOL * max(1.0, abs(loglik)):
            break
        previous = loglik
    # name states by mean trend: highest -> alcista
    order = sorted(range(k), key=lambda j: model["means"][j][0], reverse=True)
    model["labels"] = {order[0]: "alcista", order[-1]: "bajista"}
    for j in order[1:-1]:
        model["labels"][j] = "lateral"
    model["iterations"] = iterations
    return model


# ---------------------------------------------------------------- regime model

def train_regime_model(feats: list) -> dict:
    scale = _standardiser(feats)
    model = fit_hmm([scale(f) for f in feats])
    model["scale"] = scale
    return model


def regimes_for(feats: list, model: dict) -> list:
    """Per day: (regime key or 'incierto', probabilities by regime key)."""
    probs = filtered_probabilities([model["scale"](f) for f in feats], model)
    out = []
    for p in probs:
        by_key = {key: 0.0 for key in STATES}
        for j, value in enumerate(p):
            by_key[model["labels"][j]] += value
        best = max(STATES, key=lambda key: by_key[key])
        out.append((best if by_key[best] >= MIN_CONFIDENCE else "incierto", by_key))
    return out


def regime_position(regime: str) -> int:
    return {"alcista": 1, "bajista": -1}.get(regime, 0)


# ---------------------------------------------------------------- metrics

def strategy_metrics(daily_returns: list, positions: list) -> dict:
    """Position decided at close t earns the return t -> t+1, minus costs."""
    equity, peak, max_dd = 1.0, 1.0, 0.0
    pnl, changes, previous = [], 0, 0
    for pos, r in zip(positions, daily_returns):
        cost = abs(pos - previous) * COST_PER_SIDE
        if pos != previous:
            changes += 1
        day = pos * r - cost
        pnl.append(day)
        equity *= (1 + day)
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)
        previous = pos
    n = len(pnl)
    mean = sum(pnl) / n if n else 0.0
    var = sum((p - mean) ** 2 for p in pnl) / (n - 1) if n > 1 else 0.0
    sharpe = mean / math.sqrt(var) * math.sqrt(PERIODS_PER_YEAR) if var > 0 else 0.0
    return {
        "total_return_pct": round((equity - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe": round(sharpe, 2),
        "changes": changes,
        "days_in_market": sum(1 for p in positions if p != 0),
    }


def holdout_test(days: list, closes: list, feats: list) -> dict | None:
    """Train before the last HOLDOUT_DAYS, test on them (never seen)."""
    offset = WINDOW  # feats[i] belongs to day index i + WINDOW
    n_feats = len(feats)
    split = n_feats - HOLDOUT_DAYS
    if split < MIN_TRAIN_DAYS:
        return None
    model = train_regime_model(feats[:split])
    # Filter over the whole series with frozen parameters: day t only uses data <= t.
    regimes = regimes_for(feats, model)
    test_idx = list(range(split, n_feats - 1))
    rets = [closes[i + offset + 1] / closes[i + offset] - 1 for i in test_idx]
    base = [regime_position(regimes[i][0]) for i in test_idx]
    strategies = [
        ("comprar_y_mantener", "Comprar y mantener", [1] * len(test_idx)),
        ("filtro_regimen", "Filtro de régimen (LONG alcista, SHORT bajista)", base),
        ("inverso", "Inverso del filtro (control de calidad)", [-p for p in base]),
    ]
    results = []
    for key, name, positions in strategies:
        results.append({"key": key, "name": name, **strategy_metrics(rets, positions)})
    by_key = {r["key"]: r for r in results}
    filt, hold, inv = by_key["filtro_regimen"], by_key["comprar_y_mantener"], by_key["inverso"]
    beats_hold = filt["sharpe"] > hold["sharpe"]
    beats_inverse = filt["sharpe"] > inv["sharpe"]
    if beats_hold and beats_inverse:
        verdict = ("En este año no visto, el filtro de régimen tuvo mejor relación ganancia/riesgo "
                   "que comprar y mantener y que su inverso. Es una sola prueba: aún no demuestra una ventaja.")
    elif beats_inverse:
        verdict = ("El filtro fue mejor que su inverso, pero no mejor que comprar y mantener. "
                   "Por ahora el régimen sirve como contexto, no como estrategia.")
    else:
        verdict = ("El filtro no fue mejor que su inverso en este año no visto: el régimen, solo, "
                   "no da ventaja. No se debe operar con él.")
    return {
        "start": days[split + offset],
        "end": days[n_feats - 1 + offset],
        "days": len(test_idx),
        "cost_per_side_pct": COST_PER_SIDE * 100,
        "strategies": results,
        "verdict": verdict,
    }


# ---------------------------------------------------------------- report

def _regime_stats(days, closes, regimes):
    offset = WINDOW
    stats = {}
    for key in STATES + ("incierto",):
        idx = [i for i, (r, _) in enumerate(regimes) if r == key and i + offset + 1 < len(closes)]
        rets = [closes[i + offset + 1] / closes[i + offset] - 1 for i in idx]
        runs, current = [], 0
        for r, _ in regimes:
            if r == key:
                current += 1
            elif current:
                runs.append(current)
                current = 0
        if current:
            runs.append(current)
        mean = sum(rets) / len(rets) if rets else 0.0
        var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1) if len(rets) > 1 else 0.0
        stats[key] = {
            "key": key,
            "name": STATE_NAMES.get(key, "Incierto"),
            "share_days_pct": round(100 * len(idx) / max(len(regimes), 1), 1),
            "next_day_return_pct": round(mean * 100, 3),
            "annual_vol_pct": round(math.sqrt(var * PERIODS_PER_YEAR) * 100, 1),
            "avg_duration_days": round(sum(runs) / len(runs), 1) if runs else 0.0,
        }
    return [stats[k] for k in STATES + ("incierto",)]


def _transitions(model):
    out = {}
    for i, from_key in model["labels"].items():
        row = {key: 0.0 for key in STATES}
        for j, to_key in model["labels"].items():
            row[to_key] += model["trans"][i][j]
        out[from_key] = {key: round(value * 100, 1) for key, value in row.items()}
    return out


def build_regime_report(symbol: str, label: str, candle_rows: list) -> dict:
    series = parse_daily_candles(candle_rows)
    if len(series) < WINDOW + MIN_TRAIN_DAYS // 2:
        raise RegimeError("Faltan velas diarias para este mercado")
    days = [d for d, _ in series]
    closes = [c for _, c in series]
    feats = build_features(closes)
    model = train_regime_model(feats)
    regimes = regimes_for(feats, model)
    today_regime, today_probs = regimes[-1]
    if today_regime == "incierto":
        action = "NO OPERAR"
        reason = ("El modelo no está seguro de la fase actual (ninguna supera el "
                  f"{int(MIN_CONFIDENCE * 100)} %). Cuando duda, no se opera.")
    else:
        action = ACTIONS[today_regime]
        reason = {
            "alcista": "El mercado está en una fase alcista: el régimen permitiría operaciones LONG.",
            "lateral": "El mercado va de lado: en esta fase las señales fallan más, así que no se opera.",
            "bajista": "El mercado está en una fase bajista: el régimen permitiría operaciones SHORT.",
        }[today_regime]
    offset = WINDOW
    timeline = [
        {"date": days[i + offset], "close": closes[i + offset], "regime": regimes[i][0]}
        for i in range(len(regimes))
    ]
    by_day = {row["date"]: row["regime"] for row in timeline}
    crises = [
        {"name": name, "date": day, "regime": by_day[day],
         "regime_name": STATE_NAMES.get(by_day[day], "Incierto")}
        for name, day in CRISES if day in by_day
    ]
    return {
        "symbol": symbol,
        "label": label,
        "mode": "paper",
        "experimental": True,
        "as_of": days[-1],
        "today": {
            "regime": today_regime,
            "name": STATE_NAMES.get(today_regime, "Incierto"),
            "probabilities": {key: round(value * 100, 1) for key, value in today_probs.items()},
            "action": action,
            "reason": reason,
            "close": closes[-1],
        },
        "regimes": _regime_stats(days, closes, regimes),
        "transitions": _transitions(model),
        "timeline": timeline,
        "crises": crises,
        "holdout": holdout_test(days, closes, feats),
        "settings": {
            "window_days": WINDOW,
            "states": len(STATES),
            "min_confidence_pct": int(MIN_CONFIDENCE * 100),
            "holdout_days": HOLDOUT_DAYS,
            "iterations": model["iterations"],
        },
    }
