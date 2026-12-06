"""Plan of three staggered entries and one stop, built from past crises (PAPER only).

The idea: instead of guessing the bottom, buy in three parts. The levels come
from real data, not from intuition:

* 1st entry: today's price.
* 2nd entry: the typical depth of the past falls that went deeper than today's
  (median of their maximum drawdowns from the peak).
* 3rd entry: the deepest of those past falls.
* Without enough deeper falls, each missing entry is 15% below the previous one.
* Stop: 5 points (of drawdown from the peak) below the 3rd entry, or 7.5%
  below it when that would be too close to zero. Below it the
  whole position is closed; no entry is ever planned under the stop.

If a swing low of the candles lies within 3% above a level, the level is moved
just above that support. Capital is split 30% / 30% / 40% by money, and the
whole plan is sized so that, if all three entries fill and the stop is hit,
the loss (fees included) is at most the chosen share of the capital.

Nothing here places, changes or closes any order.
"""
from __future__ import annotations

import math
import statistics

WEIGHTS = (0.30, 0.30, 0.40)
DEFAULT_RISK = 0.01
MAX_RISK = 0.01
DEFAULT_FEE_RATE = 0.001
STOP_GAP_POINTS = 5.0      # stop sits this many drawdown points below the 3rd entry
MIN_GAP_POINTS = 3.0       # entries are at least this many drawdown points apart
FALLBACK_STEP = 0.15       # 15% lower per entry when there are not enough deeper past falls
SNAP_PCT = 0.03            # snap to a swing low lying within 3% above a level
MIN_STOP_DRAWDOWN = -97.0



def _pct1(fraction):
    """A fraction as a percentage with one decimal and a decimal comma (0.01 -> "1,0")."""
    return f"{fraction * 100:.1f}".replace(".", ",")


def _es(value):
    """Number with two decimals and a decimal comma, as the page shows it in Spanish."""
    return f"{value:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


class LadderError(ValueError):
    pass


def _price(peak, drawdown_pct):
    return peak * (1 + drawdown_pct / 100)


def _drawdown(peak, price):
    return (price / peak - 1) * 100


def _rp(price):
    """Round a price: 2 decimals from 1 upwards, 6 below 1, so cheap assets keep distinct levels."""
    return round(price, 2 if price >= 1 else 6)


def _floor_units(value, fractional):
    if fractional:
        return math.floor(value * 1e6) / 1e6
    return math.floor(value)


def build_ladder(history: dict, *, capital: float, risk: float = DEFAULT_RISK,
                 fee_rate: float = DEFAULT_FEE_RATE, weights=WEIGHTS) -> dict:
    """Three entries, one stop, sizes and scenarios from a /api/history/compare result."""
    if not (isinstance(capital, (int, float)) and math.isfinite(capital) and capital > 0):
        raise LadderError("El capital debe ser un número mayor que 0")
    if not (0 < risk <= MAX_RISK):
        raise LadderError("El riesgo total debe estar entre 0 y 1%")
    current = history.get("current") or {}
    peak = current.get("peak")
    phase = history.get("phase") or {}
    last = phase.get("last") or current.get("last")
    if not (peak and last and peak > 0 and last > 0):
        raise LadderError("Faltan precios para calcular las entradas")
    fractional = bool(history.get("is_crypto"))
    current_dd = _drawdown(peak, last)

    deeper = sorted(e["max_drawdown_pct"] for e in history.get("episodes") or []
                    if e.get("max_drawdown_pct") is not None and e["max_drawdown_pct"] < current_dd - MIN_GAP_POINTS)
    # Levels from past crises are in drawdown points from the peak; fallbacks are in % below the previous entry.
    if deeper:
        dd2 = min(statistics.median(deeper), current_dd - MIN_GAP_POINTS)
        level2 = _price(peak, dd2)
        source2 = f"Caída media de las {len(deeper)} crisis que bajaron más que hoy ({dd2:.0f}% desde el máximo)."
    else:
        level2 = last * (1 - FALLBACK_STEP)
        source2 = (f"Ninguna crisis comparada cayó más que esto: se usa un {FALLBACK_STEP * 100:.0f}% "
                   "por debajo de hoy.")
    if len(deeper) >= 2:
        dd3 = min(deeper[0], _drawdown(peak, level2) - MIN_GAP_POINTS)
        level3 = _price(peak, dd3)
        deepest = next(e for e in history["episodes"] if e.get("max_drawdown_pct") == deeper[0])
        source3 = f"La caída más fuerte comparada: {deepest['name']} ({deeper[0]:.0f}%)."
    else:
        level3 = level2 * (1 - FALLBACK_STEP)
        source3 = f"No hay una segunda crisis más profunda: se usa un {FALLBACK_STEP * 100:.0f}% por debajo de la 2.ª."
    stop_dd = _drawdown(peak, level3) - STOP_GAP_POINTS
    stop = _price(peak, stop_dd)
    if stop <= 0 or stop_dd < MIN_STOP_DRAWDOWN or stop >= level3 * 0.99:
        stop = level3 * (1 - FALLBACK_STEP / 2)
    stop_dd = _drawdown(peak, stop)
    if not (level3 > stop > 0):
        raise LadderError("No queda espacio para escalonar con un stop")
    levels = [last, level2, level3]
    sources = ["Precio de hoy.", source2, source3]

    # Move the 2nd and 3rd entries just above a nearby support (swing low of the candles).
    lows = [p["price"] for p in ((history.get("structure") or {}).get("points") or []) if p.get("kind") == "low"]
    for i in (1, 2):
        near = [low for low in lows if levels[i] <= low <= levels[i] * (1 + SNAP_PCT) and low < levels[i - 1] * 0.99]
        if near:
            support = min(near)
            levels[i] = support * 1.005
            sources[i] += f" Ajustada justo encima del soporte de las velas ({_es(support)})."
    if not (levels[0] > levels[1] > levels[2] > stop > 0):
        raise LadderError("No se pudieron ordenar las entradas por encima del stop")

    # Size the whole plan so the loss with all three entries filled is at most capital * risk.
    loss_per_money = sum(w * ((1 - stop / e) + fee_rate * (1 + stop / e)) for w, e in zip(weights, levels))
    budget = min(capital * risk / loss_per_money, capital / (1 + fee_rate))
    units = [_floor_units(w * budget / e, fractional) for w, e in zip(weights, levels)]

    entries, scenarios = [], []
    total_units = total_cost = 0.0
    for i, (price, unit) in enumerate(zip(levels, units)):
        total_units += unit
        total_cost += unit * price
        entries.append({
            "n": i + 1, "price": _rp(price), "drawdown_pct": round(_drawdown(peak, price), 1),
            "weight_pct": round(weights[i] * 100), "units": unit, "cost": round(unit * price, 2),
            "source": sources[i],
        })
        if total_units > 0:
            average = total_cost / total_units
            loss = total_cost - total_units * stop + fee_rate * (total_cost + total_units * stop)
            back_to_first = total_units * levels[0] - total_cost - fee_rate * (total_cost + total_units * levels[0])
            scenarios.append({
                "filled": i + 1, "units": round(total_units, 6), "average": _rp(average),
                "cost": round(total_cost, 2), "loss_at_stop": round(loss, 2),
                "gain_if_back_to_first": round(back_to_first, 2),
            })
    # Smallest capital that buys at least one unit at every entry (whole shares) within the same rules.
    min_budget = max(e / w for w, e in zip(weights, levels)) if not fractional else 0.0
    min_capital = max(min_budget * loss_per_money / risk, min_budget * (1 + fee_rate)) if not fractional else None
    enough = total_units > 0 and all(u > 0 for u in units)
    worst = scenarios[-1]["loss_at_stop"] if scenarios else 0.0
    if total_units <= 0:
        explanation = (f"Las 3 entradas y el stop salen de las crisis históricas, pero con {_es(capital)} no alcanza "
                       f"para comprar ni una {'unidad' if fractional else 'acción'} sin perder más del "
                       f"{_pct1(risk)}% de tu capital si salta el stop.")
    else:
        explanation = (
            f"Compra en 3 partes ({', '.join(str(round(w * 100)) for w in weights)}% del dinero). "
            f"Si entran las 3 y cae hasta el stop ({_es(stop)}), pierdes como máximo {_es(worst)}, "
            f"el {_pct1(risk)}% de tu capital. No se planifica ninguna entrada por debajo del stop.")
    if not enough and min_capital is not None:
        explanation += (f" Para comprar al menos 1 acción en cada entrada necesitarías unos "
                        f"{_es(math.ceil(min_capital))} en la cuenta demo.")
    return {
        "entries": entries,
        "stop": {"price": _rp(stop), "drawdown_pct": round(stop_dd, 1),
                 "source": "Justo por debajo de la 3.ª entrada. Si cierra por debajo, se vende todo."},
        "scenarios": scenarios,
        "capital": capital, "risk_percent": round(risk * 100, 2), "max_loss": worst,
        "unit_name": "monedas" if fractional else "acciones",
        "enough": enough,
        "min_capital": None if min_capital is None else math.ceil(min_capital),
        "explanation": explanation,
        "warning": ("Escalonar solo funciona con el stop decidido desde el principio. Las crisis pasadas "
                    "orientan, pero esta caída puede ser más profunda que todas ellas."),
    }
