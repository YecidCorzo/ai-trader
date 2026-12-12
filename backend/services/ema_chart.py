"""EMA chart data (5/13/21/55/200) for the read-only dashboard.

Visual tool only: nothing here feeds a trading rule, the trend strategy, the
PAPER ledger or the MCP server. It turns Binance klines into candles, EMA
lines and EMA 5/21 crossover markers, like a TradingView chart.

* EMAs are computed over every candle, including the one still forming, as
  charting platforms do. The forming candle and its EMA values are marked
  ``closed: False`` because they still change until the candle closes.
* Crossovers are only reported between two closed candles, so a marker never
  appears and then disappears.
* EMA points are hidden until each line has had ``WARMUP_FACTOR`` times its
  period of history, so a short history never shows an unreliable line.
"""
from __future__ import annotations

from indicators.ema import calculate_ema_series

EMA_PERIODS = (5, 13, 21, 55, 200)
FAST_PERIOD = 5
SLOW_PERIOD = 21
CHART_INTERVALS = ("1h", "4h", "6h", "1d")
DEFAULT_INTERVAL = "6h"
DISPLAY_CANDLES = 300
WARMUP_FACTOR = 3
FETCH_CANDLES = DISPLAY_CANDLES + WARMUP_FACTOR * max(EMA_PERIODS)  # 900, one request


class EmaChartError(ValueError):
    """Raised when the candle payload cannot be turned into a chart."""


def _parse(rows, now_ms):
    candles = []
    for row in rows:
        try:
            candle = {
                "time": int(row[0]) // 1000,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "close_time_ms": int(row[6]),
            }
        except (TypeError, ValueError, IndexError) as error:
            raise EmaChartError("Velas con formato inválido") from error
        candle["closed"] = candle["close_time_ms"] <= now_ms
        candles.append(candle)
    candles.sort(key=lambda item: item["time"])
    # Only the very last candle can still be forming.
    for candle in candles[:-1]:
        candle["closed"] = True
    return candles


def _order_label(values):
    ordered = [values[str(period)] for period in EMA_PERIODS]
    if any(value is None for value in ordered):
        return "INCOMPLETO"
    if all(a > b for a, b in zip(ordered, ordered[1:])):
        return "ALCISTA_ORDENADO"
    if all(a < b for a, b in zip(ordered, ordered[1:])):
        return "BAJISTA_ORDENADO"
    return "MIXTO"


def build_ema_chart(rows, now_ms, display=DISPLAY_CANDLES):
    """Return candles, EMA lines and 5/21 crossovers for the last ``display`` candles."""
    if not rows:
        raise EmaChartError("No hay velas para dibujar")
    candles = _parse(rows, now_ms)
    closes = [candle["close"] for candle in candles]
    first_shown = max(0, len(candles) - display)

    lines = {}
    raw = {}
    for period in EMA_PERIODS:
        series = calculate_ema_series(closes, period)
        raw[period] = series
        start = max(first_shown, WARMUP_FACTOR * period - 1)
        lines[str(period)] = [
            {"time": candles[i]["time"], "value": round(series[i], 8)}
            for i in range(start, len(candles))
        ]

    def ready(period, index):
        return index >= WARMUP_FACTOR * period - 1

    crosses = []
    closed_indexes = [i for i, candle in enumerate(candles) if candle["closed"]]
    for prev, cur in zip(closed_indexes, closed_indexes[1:]):
        if cur < first_shown or not (ready(SLOW_PERIOD, prev)):
            continue
        before = raw[FAST_PERIOD][prev] - raw[SLOW_PERIOD][prev]
        after = raw[FAST_PERIOD][cur] - raw[SLOW_PERIOD][cur]
        if before <= 0 < after:
            direction = "UP"
        elif before >= 0 > after:
            direction = "DOWN"
        else:
            continue
        crosses.append({"time": candles[cur]["time"], "direction": direction,
                        "close": candles[cur]["close"]})

    def snapshot(index):
        values = {
            str(period): (round(raw[period][index], 8) if ready(period, index) else None)
            for period in EMA_PERIODS
        }
        return {"time": candles[index]["time"], "close": candles[index]["close"],
                "ema": values, "order": _order_label(values)}

    last_closed = snapshot(closed_indexes[-1]) if closed_indexes else None
    forming = candles[-1] if not candles[-1]["closed"] else None

    shown = candles[first_shown:]
    return {
        "periods": list(EMA_PERIODS),
        "candles": [
            {key: candle[key] for key in ("time", "open", "high", "low", "close", "volume", "closed")}
            for candle in shown
        ],
        "ema": lines,
        "crosses": crosses,
        "last_closed": last_closed,
        "forming": (
            {"time": forming["time"], "close_time_ms": forming["close_time_ms"],
             "ms_to_close": max(0, forming["close_time_ms"] + 1 - now_ms)}
            if forming else None
        ),
    }
