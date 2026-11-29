"""Plain-language market context for the daily trend panel (informational only).

RSI(14), MACD(12, 26, 9) on closed daily candles and the current perpetual
funding rate. None of this changes the v1 LONG/SHORT decision, its size or its
exit. It only describes the market around it, the way an experienced trader
would comment on a signal.
"""
from __future__ import annotations

import math

try:
    from backend.indicators.macd import calculate_macd
    from backend.indicators.rsi import calculate_rsi_series
except ImportError:  # backend/ as the app directory
    from indicators.macd import calculate_macd
    from indicators.rsi import calculate_rsi_series

PREMIUM_INDEX_URL = "https://fapi.binance.com/fapi/v1/premiumIndex"
RSI_LOW, RSI_HIGH = 30.0, 70.0


def fetch_funding_rate(symbol: str, *, http_get=None):
    """Current funding rate per 8h as float, or None if unavailable (fail soft)."""
    if http_get is None:
        import requests
        http_get = requests.get
    try:
        response = http_get(PREMIUM_INDEX_URL, params={"symbol": symbol}, timeout=10)
        if response.status_code != 200:
            return None
        rate = float(response.json()["lastFundingRate"])
        return rate if math.isfinite(rate) and abs(rate) < 0.1 else None
    except Exception:
        return None


def market_context(closes: list, direction: str, funding_rate=None) -> dict:
    values = [float(value) for value in closes]
    if len(values) < 40:
        raise ValueError("Historia insuficiente para el contexto")
    is_long = direction == "LONG"

    rsi = calculate_rsi_series(values, 14)[-1]
    if rsi < RSI_LOW:
        rsi_state = "bajo"
        rsi_note = "El precio ha bajado mucho y rápido (sobrevendido)."
    elif rsi > RSI_HIGH:
        rsi_state = "alto"
        rsi_note = "El precio ha subido mucho y rápido (sobrecomprado)."
    else:
        rsi_state = "normal"
        rsi_note = "Ni demasiado subido ni demasiado bajado."

    caution = None
    if not is_long and rsi < RSI_LOW:
        caution = ("La regla dice SHORT, pero el precio ya bajó mucho. Es fácil que rebote: "
                   "un trader con experiencia entraría con menos o esperaría. La regla no cambia.")
    elif is_long and rsi > RSI_HIGH:
        caution = ("La regla dice LONG, pero el precio ya subió mucho. Es fácil que corrija: "
                   "un trader con experiencia entraría con menos o esperaría. La regla no cambia.")

    histogram = calculate_macd(values)["histogram"]
    previous = calculate_macd(values[:-1])["histogram"]
    in_favour = histogram > 0 if is_long else histogram < 0
    strengthening = abs(histogram) > abs(previous) and (histogram > 0) == (previous > 0)
    if in_favour and strengthening:
        macd_note = "La tendencia va a favor de la regla y gana fuerza."
    elif in_favour:
        macd_note = "La tendencia va a favor de la regla, pero pierde fuerza."
    else:
        macd_note = "El impulso reciente va en contra de la regla: la tendencia se está cansando."

    funding_note = None
    if funding_rate is not None:
        pays = funding_rate > 0 if is_long else funding_rate < 0
        percent = abs(funding_rate) * 100
        funding_note = (("Pagas" if pays else "Cobras") +
                        f" aprox. {percent:.4f}% de tu posición cada 8 horas (funding).")

    return {
        "rsi_14": round(rsi, 1),
        "rsi_state": rsi_state,
        "rsi_note": rsi_note,
        "macd_histogram": histogram,
        "macd_in_favour": bool(in_favour),
        "macd_note": macd_note,
        "funding_rate_8h": funding_rate,
        "funding_note": funding_note,
        "caution": caution,
        "informational_only": True,
    }
