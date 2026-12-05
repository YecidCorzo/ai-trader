"""Descriptive volatility and risk profile from closed daily candles.

Read-only market statistics for the dashboard. They describe the past and do
not predict returns. Higher volatility means bigger moves both ways, wider
stops and more cost per unit of risk. It does not mean more profit.
"""
from __future__ import annotations

import math

DAYS_PER_YEAR = 365


def _closes(candles):
    return [float(c["close"]) for c in candles]


def _annualized_vol(closes, window):
    if len(closes) < window + 1:
        return None
    returns = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - window, len(closes))]
    mean = sum(returns) / window
    variance = sum((r - mean) ** 2 for r in returns) / (window - 1)
    return math.sqrt(variance) * math.sqrt(DAYS_PER_YEAR) * 100


def _wilder_atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    true_ranges = []
    for previous, current in zip(candles, candles[1:]):
        high, low, prev_close = float(current["high"]), float(current["low"]), float(previous["close"])
        true_ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    atr = sum(true_ranges[:period]) / period
    for value in true_ranges[period:]:
        atr = (atr * (period - 1) + value) / period
    return atr


def _period_return(closes, days):
    if len(closes) < days + 1:
        return None
    return (closes[-1] / closes[-1 - days] - 1) * 100


def _max_drawdown(closes):
    peak, worst = closes[0], 0.0
    for value in closes:
        peak = max(peak, value)
        worst = max(worst, (peak - value) / peak)
    return worst * 100


def volatility_history(candles: list, window: int = 30, days: int = 365) -> list:
    """Rolling annualized volatility and daily move, one point per closed day.

    For each of the last ``days`` closes: the sample standard deviation of the
    previous ``window`` daily log returns times sqrt(365) (the same formula the
    trend rule uses to size, here on the dashboard's spot candles), and that day's close-to-close move in percent.
    Descriptive only: it describes the past and does not predict anything.
    """
    closes = _closes(candles)
    points = []
    for index in range(max(window, len(closes) - days), len(closes)):
        vol = _annualized_vol(closes[: index + 1], window)
        points.append({
            "time": int(candles[index]["time"]),
            "vol_30d": _round(vol),
            "move": _round((closes[index] / closes[index - 1] - 1) * 100),
        })
    return points


def _round(value, digits=2):
    return None if value is None else round(value, digits)


def volatility_profile(candles: list) -> dict:
    """Profile from chronological closed daily candles (dicts with OHLC)."""
    if len(candles) < 31:
        raise ValueError("Se necesitan al menos 31 velas diarias cerradas")
    for candle in candles:
        values = [float(candle[key]) for key in ("open", "high", "low", "close")]
        if not all(math.isfinite(v) and v > 0 for v in values):
            raise ValueError("Vela diaria con precios no válidos")
    closes = _closes(candles)
    last_close = closes[-1]
    atr = _wilder_atr(candles)
    recent = candles[-30:]
    daily_ranges = [(float(c["high"]) - float(c["low"])) / float(c["close"]) * 100 for c in recent]
    moves_90 = [abs(closes[i] / closes[i - 1] - 1) * 100 for i in range(max(1, len(closes) - 90), len(closes))]
    year = closes[-366:] if len(closes) >= 366 else closes
    vol_30 = _annualized_vol(closes, 30)
    if vol_30 is None:
        level = "unknown"
    elif vol_30 < 40:
        level = "baja"
    elif vol_30 < 80:
        level = "media"
    else:
        level = "alta"
    return {
        "last_close": last_close,
        "candles_used": len(candles),
        "realized_vol_30d_annual_percent": _round(vol_30),
        "realized_vol_90d_annual_percent": _round(_annualized_vol(closes, 90)),
        "atr_14d_percent_of_price": _round(atr / last_close * 100 if atr else None),
        "average_daily_range_30d_percent": _round(sum(daily_ranges) / len(daily_ranges)),
        "largest_daily_move_90d_percent": _round(max(moves_90)),
        "return_30d_percent": _round(_period_return(closes, 30)),
        "return_90d_percent": _round(_period_return(closes, 90)),
        "return_365d_percent": _round(_period_return(closes, 365)),
        "max_drawdown_365d_percent": _round(_max_drawdown(year)),
        "volatility_level": level,
        "volatility_level_rule": "30d annualized: <40% baja, 40-80% media, >=80% alta",
        "interpretation": (
            "Volatilidad histórica descriptiva. Más volatilidad implica movimientos "
            "más grandes en ambos sentidos y stops más amplios; no implica más ganancia."
        ),
    }
