"""Advice for a position that is already open ("Mi posición abierta", PAPER only).

The entry signal answers "should someone enter now?". Once a trade is open the question is
different: keep it, protect it, take profit or close it. This module answers that question from
the person's entry and stop, the current price, the ATR and the current signal on the same
timeframe. It never moves a stop further away and never sends an order.
"""
from __future__ import annotations

import math

TRAIL_ATR = 2.0          # trailing stop distance, same as the initial stop of the plans
BREAKEVEN_MIN_ATR = 0.5  # only suggest a break-even stop once price is this far in profit
TAKE_PROFIT_R = 1.0      # from 1R in profit and a signal against: secure part of the gain

ACTIONS = {
    "CERRADA": "El SL ya se ha tocado",
    "PON UN SL": "Tu operación no tiene stop",
    "MANTENER": "Mantén la operación",
    "PROTEGER": "Protege la operación",
    "ASEGURAR": "Asegura parte de la ganancia",
    "VIGILAR": "Vigila: la señal va en contra",
    "CERRAR": "Valora cerrar",
}


class PositionError(ValueError):
    pass


def _es(value):
    if value is None:
        return "–"
    digits = 2 if abs(value) >= 1 else 6
    text = f"{value:,.{digits}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _round(value):
    return None if value is None else round(value, 2 if abs(value) >= 1 else 6)


def _signal_side(signal: str) -> int:
    """+1 bullish, -1 bearish, 0 neutral."""
    if signal in ("LONG", "COMPRAR"):
        return 1
    if signal in ("SHORT", "NO COMPRAR"):
        return -1
    return 0


def review_position(*, direction: str, entry: float, last: float, atr: float, signal: str,
                    stop: float | None = None, quantity: float | None = None,
                    support: float | None = None, resistance: float | None = None) -> dict:
    """What to do with an open LONG or SHORT. ``signal`` is the current decision on the same timeframe."""
    if direction not in ("LONG", "SHORT"):
        raise PositionError("La dirección debe ser LONG o SHORT")
    for name, value in (("entrada", entry), ("precio actual", last), ("ATR", atr)):
        if not (isinstance(value, (int, float)) and math.isfinite(value) and value > 0):
            raise PositionError(f"El valor de {name} no es válido")
    if stop is not None and not (math.isfinite(stop) and stop > 0):
        raise PositionError("El SL no es válido")
    if quantity is not None and not (math.isfinite(quantity) and quantity > 0):
        raise PositionError("La cantidad no es válida")

    s = 1 if direction == "LONG" else -1
    move = s * (last - entry)                      # profit per unit, negative when losing
    move_pct = move / entry * 100
    trailing = last - s * TRAIL_ATR * atr          # 2 ATR behind the current price

    def tighter(a, b):
        """The more protective of two stops (higher for LONG, lower for SHORT)."""
        return max(a, b) if s == 1 else min(a, b)

    risk = s * (entry - stop) if stop is not None else None   # > 0 while the stop is still a loss
    r_multiple = move / risk if risk and risk > 0 else None
    side = _signal_side(signal)
    against = side == -s
    agrees = side == s
    signal_text = ("La señal actual va a favor de tu operación." if agrees else
                   "La señal actual va en contra de tu operación." if against else
                   "La señal actual es neutral (esperar).")
    steps: list = []
    suggested = stop
    above_below = "por debajo de" if s == 1 else "por encima de"

    if stop is not None and s * (last - stop) <= 0:
        action = "CERRADA"
        steps = [f"El precio ({_es(last)}) ya está en tu SL ({_es(stop)}) o lo ha pasado.",
                 "Si la operación sigue abierta en tu exchange, ciérrala: el plan ya dijo «salir».",
                 "No la reabras por impulso: espera a una señal nueva."]
    elif stop is None:
        suggested = entry - s * TRAIL_ATR * atr
        if s * (last - suggested) <= 0:
            action = "CERRAR"
            suggested = None
            steps = ["Tu operación no tiene SL y el precio ya se ha alejado más de 2 ATR de tu entrada en contra.",
                     "Valora cerrarla ahora: sin SL la pérdida no tiene límite."]
        else:
            action = "PON UN SL"
            steps = [f"Pon un SL en {_es(suggested)} (2 ATR {above_below} tu entrada) en tu exchange.",
                     "Sin SL una sola vela grande puede borrar muchas ganancias."]
    elif against and r_multiple is not None and r_multiple >= TAKE_PROFIT_R or against and risk is not None and risk <= 0:
        action = "ASEGURAR"
        suggested = tighter(stop, tighter(entry, trailing))
        steps = ["Vas ganando y la señal se ha girado en contra.",
                 f"Opción 1: cierra la mitad ahora y {'sube' if s == 1 else 'baja'} el SL del resto a {_es(suggested)}.",
                 "Opción 2: ciérrala entera y guarda la ganancia."]
    elif against and move >= BREAKEVEN_MIN_ATR * atr:
        action = "PROTEGER"
        suggested = tighter(stop, entry)
        steps = ["Vas ganando un poco y la señal se ha girado en contra.",
                 f"Mueve el SL a tu entrada ({_es(suggested)}): así, como mucho, sales sin perder.",
                 "Si prefieres no arriesgar nada, cerrar también es válido."]
    elif against:
        action = "VIGILAR"
        steps = [("Vas perdiendo" if move < 0 else "Estás casi en tu entrada") + " y la señal va en contra.",
                 f"Mantén tu SL en {_es(stop)}: tu pérdida máxima ya está limitada. No lo alejes.",
                 "Si no estás tranquilo, cerrar ahora es válido: perderías menos que en el SL."]
    else:
        action = "MANTENER"
        steps = [signal_text + " Deja que el plan trabaje.", f"Tu SL sigue en {_es(stop)}."]
        if r_multiple is not None and r_multiple >= TAKE_PROFIT_R or risk is not None and risk <= 0:
            better = tighter(stop, tighter(entry, trailing))
            if better != stop:
                suggested = better
                steps.append(f"Ya vas ganando bastante: puedes subir el SL a {_es(better)} para no devolverlo todo."
                             if s == 1 else
                             f"Ya vas ganando bastante: puedes bajar el SL a {_es(better)} para no devolverlo todo.")

    if action not in ("CERRADA", "CERRAR"):
        if s == 1 and support is not None and support < last:
            steps.append(f"Soporte cercano en {_es(support)}: si el precio cierra por debajo, la subida se debilita.")
        if s == -1 and resistance is not None and resistance > last:
            steps.append(f"Resistencia cercana en {_es(resistance)}: si el precio cierra por encima, la bajada se debilita.")

    pnl = loss_at_stop = None
    if quantity is not None:
        pnl = move * quantity
        if stop is not None:
            loss_at_stop = s * (stop - entry) * quantity

    return {
        "action": action,
        "headline": ACTIONS[action],
        "steps": steps,
        "signal": signal,
        "signal_text": signal_text,
        "direction": direction,
        "entry": _round(entry),
        "last": _round(last),
        "stop": _round(stop),
        "suggested_stop": _round(suggested),
        "stop_changed": suggested is not None and stop is not None and _round(suggested) != _round(stop),
        "move_percent": round(move_pct, 2),
        "r_multiple": None if r_multiple is None else round(r_multiple, 2),
        "atr": _round(atr),
        "pnl": None if pnl is None else round(pnl, 2),
        "result_at_stop": None if loss_at_stop is None else round(loss_at_stop, 2),
        "mode": "paper",
    }
