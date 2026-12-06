"""Buy plan for one stock, explained for beginners ("Modo Montrose", PAPER only).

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


def _es(value):
    """Number with two decimals and a decimal comma, as the page shows it in Spanish."""
    return f"{value:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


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


def build_stock_plan(candles: list, *, capital: float, risk: float = DEFAULT_RISK,
                     fee_rate: float = DEFAULT_FEE_RATE) -> dict:
    """Decision, reasons and a sized plan from completed daily candles."""
    if not (isinstance(capital, (int, float)) and math.isfinite(capital) and capital > 0):
        raise StockPlanError("El capital debe ser un número mayor que 0")
    if not (0 < risk <= MAX_RISK):
        raise StockPlanError("El riesgo por operación debe estar entre 0 y 1%")
    if not (0 <= fee_rate < 0.01):
        raise StockPlanError("La comisión debe estar entre 0 y 1%")
    if len(candles) < max(LOOKBACKS) + 1:
        raise StockPlanError("Historia insuficiente: hacen falta al menos 201 días de cotización")
    closes = [c.close for c in candles]
    if any(not (value > 0) for value in closes[-max(LOOKBACKS):]):
        raise StockPlanError("Precios no válidos en la historia")

    last = closes[-1]
    averages = {f"sma{n}": sum(closes[-n:]) / n for n in LOOKBACKS}
    votes = [last > averages[f"sma{n}"] for n in LOOKBACKS]
    up_votes = sum(votes)
    rsi = calculate_rsi(closes, 14)
    atr = _wilder_atr(candles)
    vol = _annual_vol(closes)

    reasons = [
        f"El precio está por encima de {up_votes} de sus 3 medias (50, 100 y 200 días). "
        + ("Eso indica tendencia alcista." if up_votes >= 2 else "Eso indica que no hay tendencia alcista."),
        f"RSI {rsi:.0f}: " + ("ha subido muy rápido, suele venir un respiro." if rsi > RSI_TOO_HIGH
                              else "el impulso es normal, no está sobrecalentada." if rsi >= 30
                              else "ha caído mucho; en tendencia bajista eso puede seguir."),
        f"Se mueve de media {_es(atr)} al día (ATR) y alrededor de un {vol * 100:.0f}% al año (volatilidad).",
    ]
    if up_votes < 2:
        decision, headline = "NO COMPRAR", "No compres: la tendencia no es alcista."
    elif rsi > RSI_TOO_HIGH:
        decision, headline = "ESPERAR", "Espera: la tendencia es buena, pero subió demasiado rápido."
    else:
        decision, headline = "COMPRAR", "Buen momento para comprar según la regla."

    entry = last
    stop = entry - STOP_ATR * atr
    sized = None
    if stop <= 0 and up_votes >= 2:
        raise StockPlanError("La volatilidad es demasiado alta para colocar un stop")
    if stop > 0:
        target = entry + TARGET_R * (entry - stop)
        # Loss at the stop per share, including buy and sell fees.
        loss_per_share = (entry - stop) + fee_rate * (entry + stop)
        by_risk = math.floor(capital * risk / loss_per_share)
        by_cash = math.floor(capital / (entry * (1 + fee_rate)))
        shares = max(0, min(by_risk, by_cash))
        fees = shares * fee_rate * (entry + target)
        plan = {
            "entry": _r(entry), "stop": _r(stop), "target": _r(target),
            "shares": shares,
            "cost": _r(shares * entry),
            "max_loss": _r(shares * loss_per_share),
            "potential_gain": _r(shares * (target - entry) - fees),
            "fees_estimate": _r(fees),
            "risk_percent": _r(risk * 100),
            "limited_by": "capital" if by_cash < by_risk else "riesgo",
            # Capital needed for one share: 1 share within the risk limit and within the cash.
            "min_capital_one_share": math.ceil(max(loss_per_share / risk, entry * (1 + fee_rate))),
            "explanation": (
                f"Compra {shares} {'acción' if shares == 1 else 'acciones'} cerca de {_es(entry)}. Si baja a {_es(stop)} vende "
                f"(pierdes como máximo {_es(shares * loss_per_share)}, el {_pct1(risk)}% de tu capital). "
                f"Si sube a {_es(target)} vende con ganancia (2 veces lo que arriesgas)."
            ) if shares > 0 else (
                f"Con {_es(capital)} no alcanza para 1 acción sin perder más del {_pct1(risk)}% de tu capital "
                f"si salta el stop ({_es(stop)}). Necesitarías unos "
                f"{_es(math.ceil(max(loss_per_share / risk, entry * (1 + fee_rate))))} en la cuenta demo."),
        }
        sized = plan
    # The AI only proposes a plan when the trend is up. When it is not, the same sizing is
    # offered as the person's own plan ("Yo compraría igual"), so a contrarian buy still has a stop.
    plan = sized if up_votes >= 2 else None
    contrarian_plan = None if decision == "COMPRAR" else sized

    return {
        "decision": decision,
        "headline": headline,
        "reasons": reasons,
        "indicators": {
            "last_close": _r(last), **{k: _r(v) for k, v in averages.items()},
            "votes": up_votes, "rsi14": _r(rsi, 1), "atr14": _r(atr),
            "annual_vol_percent": _r(vol * 100, 1),
        },
        "plan": plan,
        "contrarian_plan": contrarian_plan,
        "validation": "en_prueba",
        "validation_text": ("Regla en prueba: copiada de la estrategia de tendencia de cripto y nunca "
                            "probada con acciones. No le des la misma confianza."),
    }
