"""Buy plan for one stock, explained for beginners ("Trading Faro", PAPER only).

The AI prepares the ticket; the person approves or rejects it on the page.
Nothing here places, changes or closes any order.

Rule (LONG only, *en prueba*: never backtested on stocks):

* Trend: the last close is compared with its 50, 100 and 200-day averages,
  the same three votes as the crypto trend rule. Two or more votes above
  means an up-trend.
* COMPRAR when the trend is up and RSI(14) is at most 75.
* ESPERAR when the trend is up but RSI(14) is above 75 (it rose too fast).
* NO COMPRAR when the trend is not up (stocks are not shorted here).
* Stop 2 ATR(14) below the entry, target at 2R, size so the loss at the stop
  (fees included) is at most the chosen share of the capital.
"""
from __future__ import annotations

import math

try:
    from backend.indicators.rsi import calculate_rsi
except ImportError:
    from indicators.rsi import calculate_rsi

LOOKBACKS = (50, 100, 200)
RSI_TOO_HIGH = 75.0
RSI_TOO_LOW = 25.0
ATR_PERIOD = 14
STOP_ATR = 2.0
TARGET_R = 2.0
VOL_WINDOW = 30
TRADING_DAYS = 252
DEFAULT_FEE_RATE = 0.001   # 0.1% per side, a typical demo-broker assumption
DEFAULT_RISK = 0.01        # 1% of capital lost at the stop
MAX_RISK = 0.01            # same limit as the PAPER backtests



def _pct1(fraction):
    """A fraction as a percentage with one decimal and a decimal comma (0.01 -> "1,0")."""
    return f"{fraction * 100:.1f}".replace(".", ",")


def _es(value, digits=2):
    """Number with a decimal comma, as the page shows it in Spanish (two decimals by default)."""
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _price_digits(value, digits=None):
    """Decimals for a price: 2 from 1 upwards and 6 below 1, unless the market sets its own."""
    if digits is not None:
        return digits
    return 2 if abs(value) >= 1 else 6


def _rp(value, digits=None):
    return None if value is None else round(value, _price_digits(value, digits))


class StockPlanError(ValueError):
    pass


def _wilder_atr(candles, period=ATR_PERIOD):
    ranges = [max(c.high - c.low, abs(c.high - p.close), abs(c.low - p.close))
              for p, c in zip(candles, candles[1:])]
    if len(ranges) < period:
        raise StockPlanError("Historia insuficiente para el ATR")
    atr = sum(ranges[:period]) / period
    for value in ranges[period:]:
        atr = (atr * (period - 1) + value) / period
    return atr


def _annual_vol(closes):
    returns = [math.log(b / a) for a, b in zip(closes[-VOL_WINDOW - 1:], closes[-VOL_WINDOW:])]
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(variance) * math.sqrt(TRADING_DAYS)


def _r(value, digits=2):
    return None if value is None else round(value, digits)


def _units(value, fractional):
    return math.floor(value * 1e6) / 1e6 if fractional else math.floor(value)


def _sized_plan(entry, stop, *, direction, capital, risk, fee_rate, fractional, unit_names, price_digits=None):
    """Size one trade so the loss at the stop (fees included) is at most capital * risk."""
    one, many = unit_names
    sign = 1 if direction == "LONG" else -1
    target = entry + sign * TARGET_R * abs(entry - stop)
    loss_per_unit = abs(entry - stop) + fee_rate * (entry + stop)
    by_risk = _units(capital * risk / loss_per_unit, fractional)
    by_cash = _units(capital / (entry * (1 + fee_rate)), fractional)
    units = max(0, min(by_risk, by_cash))
    fees = units * fee_rate * (entry + target)
    min_capital = math.ceil(max(loss_per_unit / risk, entry * (1 + fee_rate))) if not fractional else None
    shown = f"{units:g}" if fractional else str(units)
    verb = "Compra" if direction == "LONG" else "Abre un SHORT de"
    out_bad = "baja" if direction == "LONG" else "sube"
    out_good = "sube" if direction == "LONG" else "baja"
    pd = _price_digits(entry, price_digits)
    if units > 0:
        explanation = (
            f"{verb} {shown} {one if units == 1 else many} cerca de {_es(entry, pd)}. Si {out_bad} a {_es(stop, pd)} cierra "
            f"(pierdes como máximo {_es(units * loss_per_unit)}, el {_pct1(risk)}% de tu capital). "
            f"Si {out_good} a {_es(target, pd)} cierra con ganancia (2 veces lo que arriesgas).")
    else:
        explanation = (f"Con {_es(capital)} no alcanza para 1 {one} sin perder más del {_pct1(risk)}% de tu capital "
                       f"si salta el stop ({_es(stop, pd)})."
                       + (f" Necesitarías unos {_es(min_capital)} en la cuenta demo." if min_capital else ""))
    return {
        "direction": direction,
        "entry": _rp(entry, price_digits), "stop": _rp(stop, price_digits), "target": _rp(target, price_digits),
        "shares": units, "cost": _r(units * entry),
        "max_loss": _r(units * loss_per_unit),
        "potential_gain": _r(units * abs(target - entry) - fees),
        "fees_estimate": _r(fees),
        "risk_percent": _r(risk * 100),
        "limited_by": "capital" if by_cash < by_risk else "riesgo",
        "min_capital_one_share": min_capital,
        "explanation": explanation,
    }


def build_stock_plan(candles: list, *, capital: float, risk: float = DEFAULT_RISK,
                     fee_rate: float = DEFAULT_FEE_RATE, bar_label: str = "días",
                     periods_per_year: int = TRADING_DAYS, allow_short: bool = False,
                     fractional: bool = False, unit_names=("acción", "acciones"),
                     force_direction: str | None = None, price_digits: int | None = None,
                     validation_text: str = ("Regla en prueba: copiada de la estrategia de tendencia de cripto y nunca "
                                             "probada con acciones. No le des la misma confianza.")) -> dict:
    """Decision, reasons and a sized plan from completed candles of any timeframe.

    Stocks (default): LONG only, COMPRAR / ESPERAR / NO COMPRAR. Crypto (``allow_short``):
    LONG / SHORT / ESPERAR with fractional units. ``bar_label`` names the candles in the texts.
    """
    if not (isinstance(capital, (int, float)) and math.isfinite(capital) and capital > 0):
        raise StockPlanError("El capital debe ser un número mayor que 0")
    if not (0 < risk <= MAX_RISK):
        raise StockPlanError("El riesgo por operación debe estar entre 0 y 1%")
    if not (0 <= fee_rate < 0.01):
        raise StockPlanError("La comisión debe estar entre 0 y 1%")
    if len(candles) < max(LOOKBACKS) + 1:
        raise StockPlanError(f"Historia insuficiente: hacen falta al menos 201 velas ({bar_label})")
    closes = [c.close for c in candles]
    if any(not (value > 0) for value in closes[-max(LOOKBACKS):]):
        raise StockPlanError("Precios no válidos en la historia")

    last = closes[-1]
    averages = {f"sma{n}": sum(closes[-n:]) / n for n in LOOKBACKS}
    votes = [last > averages[f"sma{n}"] for n in LOOKBACKS]
    up_votes = sum(votes)
    rsi = calculate_rsi(closes, 14)
    atr = _wilder_atr(candles)
    vol = _annual_vol(closes) * math.sqrt(periods_per_year / TRADING_DAYS)
    per_bar = "al día" if bar_label == "días" else "por vela"

    reasons = [
        f"El precio está por encima de {up_votes} de sus 3 medias (50, 100 y 200 {bar_label}). "
        + ("Eso indica tendencia alcista." if up_votes >= 2 else "Eso indica que no hay tendencia alcista."),
        f"RSI {rsi:.0f}: " + ("ha subido muy rápido, suele venir un respiro." if rsi > RSI_TOO_HIGH
                              else "el impulso es normal, no está sobrecalentada." if rsi >= 30
                              else "ha caído mucho; en tendencia bajista eso puede seguir."),
        f"Se mueve de media {_es(atr)} {per_bar} (ATR) y alrededor de un {vol * 100:.0f}% al año (volatilidad).",
    ]
    if up_votes >= 2:
        if rsi > RSI_TOO_HIGH:
            decision, headline = "ESPERAR", "Espera: la tendencia es buena, pero subió demasiado rápido."
        else:
            decision = "LONG" if allow_short else "COMPRAR"
            headline = "Tendencia alcista: la regla está en LONG." if allow_short else "Buen momento para comprar según la regla."
    elif allow_short:
        if rsi < RSI_TOO_LOW:
            decision, headline = "ESPERAR", "Espera: la tendencia es bajista, pero cayó demasiado rápido para entrar en SHORT."
        elif last - TARGET_R * STOP_ATR * atr <= 0:
            decision, headline = "ESPERAR", "Espera: la volatilidad es tan alta que el objetivo del SHORT quedaría por debajo de cero."
        else:
            decision, headline = "SHORT", "Tendencia bajista: la regla está en SHORT."
    else:
        decision, headline = "NO COMPRAR", "No compres: la tendencia no es alcista."

    if force_direction is not None:
        # The validated trend strategy (BTC/ETH, daily) already decided the direction; this rule only
        # adds a protective stop at 2 ATR, targets and the size for the risk limit.
        if not allow_short or force_direction not in ("LONG", "SHORT"):
            raise StockPlanError("Dirección no válida")
        if force_direction == "SHORT" and last - TARGET_R * STOP_ATR * atr <= 0:
            raise StockPlanError("La volatilidad es demasiado alta para un SHORT con objetivo por encima de cero")
        decision = force_direction
        headline = f"Estrategia de tendencia validada: {force_direction}."
    sizing = dict(capital=capital, risk=risk, fee_rate=fee_rate, fractional=fractional, unit_names=unit_names,
                  price_digits=price_digits)
    entry = last
    long_stop = entry - STOP_ATR * atr
    if long_stop <= 0 and decision in ("COMPRAR", "LONG"):
        raise StockPlanError("La volatilidad es demasiado alta para colocar un stop")
    long_plan = _sized_plan(entry, long_stop, direction="LONG", **sizing) if long_stop > 0 else None
    if decision == "SHORT":
        plan = _sized_plan(entry, entry + STOP_ATR * atr, direction="SHORT", **sizing)
    elif decision in ("COMPRAR", "LONG") or (decision == "ESPERAR" and up_votes >= 2):
        plan = long_plan   # for ESPERAR this is a reference only
    else:
        plan = None
    # When the AI does not open a LONG, the same LONG sizing is the person's own plan
    # ("Yo compraría igual"), so a contrarian buy still has a stop.
    contrarian_plan = None if decision in ("COMPRAR", "LONG") else long_plan

    return {
        "decision": decision,
        "headline": headline,
        "reasons": reasons,
        "indicators": {
            "last_close": _rp(last, price_digits), **{k: _rp(v, price_digits) for k, v in averages.items()},
            "votes": up_votes, "rsi14": _r(rsi, 1), "atr14": _rp(atr, _price_digits(last, price_digits)),
            "annual_vol_percent": _r(vol * 100, 1),
        },
        "plan": plan,
        "contrarian_plan": contrarian_plan,
        "validation": "en_prueba",
        "validation_text": validation_text,
    }
