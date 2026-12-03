"""Entry/exit history of the trend long/short v1 rule, for display only.

Reads public, read-only Binance USDT-M daily klines (``GET /fapi/v1/klines``,
market data only: no credentials, account or order endpoints). It replays the
pre-registered v1 signal (``trend_long_short.trend_signal``) to list when the
rule switched between LONG and SHORT.

It is not a backtest and reports no profit figures. It shows what the rule
says and when, so a person can follow it in PAPER. Signals are decided at the
daily close (00:00 UTC) and executed at the next open.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext

from .binance_vision_data import DAY_MS, DailyCandle, VisionDataError
from .trend_long_short import _CONTEXT, LOOKBACKS, SYMBOLS, trend_signal

KLINES_URL = "https://fapi.binance.com/fapi/v1/klines"
HISTORY_DAYS = 500

# v1 hold-out (pre-registered, evaluated once). Until that evaluation is
# recorded, entries and exits executed inside it are hidden, so the result is
# not seen early. Forward signals (from 2026-11-28) are always shown for
# manual PAPER/demo practice. Set to True only in the PR that publishes the
# hold-out result.
HOLDOUT_LAST_DAY = "2026-11-27"
HOLDOUT_EVALUATED = True  # evaluated 2026-12-03, run 47062635950 (GO)


def _day(open_time: int) -> str:
    return str(datetime.fromtimestamp(open_time / 1000, timezone.utc).date())


def parse_perp_klines(rows, now_ms: int) -> list:
    """Closed, contiguous daily candles as ``DailyCandle`` (Decimal prices)."""
    if not isinstance(rows, list):
        raise VisionDataError("Respuesta de velas inválida")
    candles = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 7:
            raise VisionDataError("Vela incompleta")
        try:
            open_time, close_time = int(row[0]), int(row[6])
            o, h, l, c = (Decimal(str(row[i])) for i in range(1, 5))
        except (InvalidOperation, TypeError, ValueError):
            raise VisionDataError("Vela con valores no numéricos") from None
        if close_time >= now_ms:
            continue  # still forming: never used for a decision
        if open_time % DAY_MS or not all(v.is_finite() and v > 0 for v in (o, h, l, c)):
            raise VisionDataError("Vela diaria inválida")
        if h < max(o, c) or l > min(o, c):
            raise VisionDataError("OHLC incoherente")
        candles.append(DailyCandle(open_time, o, h, l, c))
    for previous, current in zip(candles, candles[1:]):
        if current.open_time - previous.open_time != DAY_MS:
            raise VisionDataError("Hueco en las velas diarias")
    return candles


def fetch_perp_daily_candles(symbol: str, *, http_get=None, now_ms: int | None = None) -> list:
    if symbol not in SYMBOLS:
        raise VisionDataError("La estrategia solo está definida para BTCUSDT y ETHUSDT")
    if http_get is None:
        import requests
        http_get = requests.get
    now_ms = now_ms if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    try:
        response = http_get(KLINES_URL, params={"symbol": symbol, "interval": "1d",
                                                "limit": HISTORY_DAYS}, timeout=10)
        if response.status_code != 200:
            raise VisionDataError(f"Binance respondió {response.status_code}")
        rows = response.json()
    except VisionDataError:
        raise
    except Exception as error:  # network or JSON failures: fail closed
        raise VisionDataError(f"Datos de Binance no disponibles: {type(error).__name__}") from None
    return parse_perp_klines(rows, now_ms)


def exit_level(closes: list, direction: int) -> Decimal:
    """Exact close at the next daily decision that flips the v1 direction.

    For lookback L, the next close c is above its own SMA_L exactly when
    c > mean(last L-1 closes). A flip needs 2 of the 3 votes to change, so the
    level is the median of the three thresholds. A LONG flips to SHORT on a
    close strictly below it; a SHORT flips to LONG on a close strictly above it.
    """
    with localcontext(_CONTEXT):
        thresholds = sorted(
            sum(closes[-(lookback - 1):], Decimal("0")) / Decimal(lookback - 1)
            for lookback in LOOKBACKS
        )
    return thresholds[1]


def chart_indicators(candles: list, first: int) -> dict:
    """SMA 50/100/200 (exactly as the rule computes them) and RSI(14), for display."""
    closes = [float(c.close) for c in candles]
    times = [c.open_time // 1000 for c in candles]
    lines = {}
    for lookback in LOOKBACKS:
        series, running = [], sum(closes[:lookback])
        for index in range(lookback - 1, len(closes)):
            if index >= lookback:
                running += closes[index] - closes[index - lookback]
            if index >= first:
                series.append({"time": times[index], "value": round(running / lookback, 2)})
        last = series[-1]["value"] if series else None
        lines[f"sma{lookback}"] = {"points": series,
                                  "vote": None if last is None else ("LONG" if closes[-1] > last else "SHORT")}
    try:
        from backend.indicators.rsi import calculate_rsi_series
    except ImportError:
        from indicators.rsi import calculate_rsi_series
    rsi = calculate_rsi_series(closes, 14)  # aligned with closes; None during warm-up
    lines["rsi14"] = {"points": [{"time": times[i], "value": round(value, 2)}
                                 for i, value in enumerate(rsi) if i >= first and value is not None]}
    return lines


def signal_history(candles: list, symbol: str) -> dict:
    """Replay v1 direction changes over the available closed candles."""
    first = max(LOOKBACKS) - 1
    if len(candles) <= first + 1:
        raise VisionDataError("Historia insuficiente para calcular la señal (mínimo 201 días)")
    closes = [c.close for c in candles]
    events, previous = [], None
    for index in range(first, len(candles)):
        signal = trend_signal(closes, index)
        direction = "LONG" if signal.direction > 0 else "SHORT"
        if direction != previous:
            execute = index + 1
            events.append({
                "decided_at_close_of": _day(candles[index].open_time),
                "execute_on": _day(candles[index].open_time + DAY_MS),
                "execution_open": str(candles[execute].open) if execute < len(candles) else None,
                "direction": direction,
                "closes_previous": previous,
                "votes": list(signal.votes),
                "leverage": str(signal.leverage),
            })
            previous = direction
    last = trend_signal(closes, len(candles) - 1)
    last_close_day = candles[-1].open_time
    replayed = events[1:]
    hidden = 0
    if not HOLDOUT_EVALUATED:
        visible = [e for e in replayed if e["execute_on"] > HOLDOUT_LAST_DAY]
        hidden = len(replayed) - len(visible)
        replayed = visible
    current_since = events[-1]["execute_on"]
    entry_price = events[-1]["execution_open"]
    if not HOLDOUT_EVALUATED and current_since <= HOLDOUT_LAST_DAY:
        current_since = "antes del 2026-11-28 (oculto hasta el examen final)"
        entry_price = None
    level = exit_level(closes, last.direction)
    return {
        "symbol": symbol,
        "config_id": "TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1",
        "as_of_close": _day(last_close_day),
        "next_decision_utc": datetime.fromtimestamp((last_close_day + 2 * DAY_MS) / 1000,
                                                    timezone.utc).isoformat(),
        "current": {
            "direction": "LONG" if last.direction > 0 else "SHORT",
            "votes": list(last.votes),
            "annual_vol": str(last.annual_vol),
            "leverage": str(last.leverage),
            "since_execute_on": current_since,
            # True only on the day a new direction must be executed at the open.
            "new_entry_today": events[-1]["decided_at_close_of"] == _day(last_close_day),
            "entry_price": entry_price,
            "exit_level": str(level),
            "exit_rule": (
                ("Cambia a SHORT si el próximo cierre diario es inferior a " if last.direction > 0
                 else "Cambia a LONG si el próximo cierre diario es superior a ")
                + f"{level:.2f}"
            ),
            "last_close": str(closes[-1]),
        },
        # Only the replayed window (first decision after a 200-day warm-up),
        # without hold-out-period events until the hold-out is evaluated.
        "events": replayed,
        "hidden_holdout_events": hidden,
        "holdout_evaluated": HOLDOUT_EVALUATED,
        "first_decision": events[0] if HOLDOUT_EVALUATED else None,
        "candles": [{"time": c.open_time // 1000, "open": float(c.open), "high": float(c.high),
                     "low": float(c.low), "close": float(c.close)}
                    for c in candles[first:]],
        # Chart lines: the rule's own SMAs (aligned with "candles") and RSI(14).
        "indicators": chart_indicators(candles, first),
        "mode": "paper",
        "live_trading_authorized": False,
        "notes": [
            "Señal de una estrategia aún no validada: examen final pendiente y luego 90 días de PAPER.",
            "Se decide con el cierre diario (00:00 UTC) y se ejecuta en la apertura siguiente.",
            "No muestra resultados ni ganancias; solo cuándo cambió la dirección.",
        ],
    }
