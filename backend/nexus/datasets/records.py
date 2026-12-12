"""Canonical records of market data, as stored in snapshots.

Prices and volumes keep the exact decimal text published by the source (no
float rounding), times are UTC epoch milliseconds. The same records feed the
quality checks through ``Candle`` objects.

Kline record fields (Binance spot and USDT-M perpetual share the layout)::

    open_time_ms, close_time_ms, open, high, low, close,
    volume                  base-asset volume
    quote_volume            quote-asset (USDT) volume
    taker_buy_base_volume   base volume where the buyer was the aggressor
    taker_buy_quote_volume  same, in quote asset
    trades                  number of trades

Funding record fields: ``funding_time_ms`` (real event time, UTC ms) and
``rate`` (decimal text, per funding interval).
"""
from __future__ import annotations

import math
from collections import Counter
from decimal import Decimal, InvalidOperation

from ..errors import DataQualityError
from ..normalization.candles import Candle

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
KLINE_FIELDS = ("open_time_ms", "close_time_ms", "open", "high", "low", "close", "volume",
                "quote_volume", "taker_buy_base_volume", "taker_buy_quote_volume", "trades")


def _decimal_text(value, label: str) -> str:
    text = str(value).strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise DataQualityError(f"{label} no es numérico: {value!r}") from None
    if not number.is_finite():
        raise DataQualityError(f"{label} no es finito")
    return text


def timestamp_ms(value, label: str) -> int:
    """Integer UTC milliseconds; microsecond stamps (Binance 2025+) are converted."""
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise DataQualityError(f"{label} no es un timestamp") from None
    if not number.is_finite() or number != number.to_integral_value() or number <= 0:
        raise DataQualityError(f"{label} no es un timestamp válido")
    stamp = int(number)
    if stamp >= 10**15:
        if stamp % 1000:
            raise DataQualityError(f"{label} en microsegundos no alinea a milisegundos")
        stamp //= 1000
    return stamp


def kline_record(row, label: str = "vela") -> dict:
    """Binance kline row (API JSON or archive CSV) → canonical record."""
    if len(row) < 11:
        raise DataQualityError(f"{label}: faltan columnas ({len(row)} de 11)")
    record = {
        "open_time_ms": timestamp_ms(row[0], f"{label} open_time"),
        "close_time_ms": timestamp_ms(row[6], f"{label} close_time"),
        "open": _decimal_text(row[1], f"{label} open"),
        "high": _decimal_text(row[2], f"{label} high"),
        "low": _decimal_text(row[3], f"{label} low"),
        "close": _decimal_text(row[4], f"{label} close"),
        "volume": _decimal_text(row[5], f"{label} volume"),
        "quote_volume": _decimal_text(row[7], f"{label} quote_volume"),
        "trades": int(Decimal(str(row[8]).strip())),
        "taker_buy_base_volume": _decimal_text(row[9], f"{label} taker_buy_base_volume"),
        "taker_buy_quote_volume": _decimal_text(row[10], f"{label} taker_buy_quote_volume"),
    }
    return record


def record_to_candle(record: dict, *, venue: str, instrument_type: str, symbol: str, interval: str) -> Candle:
    return Candle(
        venue=venue, instrument_type=instrument_type, symbol=symbol, interval=interval,
        open_time_ms=record["open_time_ms"], close_time_ms=record["close_time_ms"],
        open=float(record["open"]), high=float(record["high"]), low=float(record["low"]),
        close=float(record["close"]), volume=float(record["volume"]),
        taker_buy_base_volume=float(record["taker_buy_base_volume"]), trades=record["trades"],
    )


def funding_record(time_ms: int, rate) -> dict:
    return {"funding_time_ms": int(time_ms), "rate": _decimal_text(rate, "funding rate")}


def funding_quality_report(records: list, *, period_start_ms: int, period_end_ms: int) -> dict:
    """Quality of funding events in [start, end): order, duplicates, values, daily coverage."""
    issues = []
    times = [r["funding_time_ms"] for r in records]
    duplicates = len(times) - len(set(times))
    out_of_order = sum(1 for a, b in zip(times, times[1:]) if b < a)
    outside = sum(1 for t in times if not period_start_ms <= t < period_end_ms)
    invalid = 0
    for index, record in enumerate(records):
        rate = float(record["rate"])
        if not math.isfinite(rate) or abs(rate) >= 0.1:
            invalid += 1
            issues.append({"index": index, "issue": "tasa de funding fuera de rango"})
    covered_days = {t // DAY_MS for t in times}
    expected_days = list(range(period_start_ms // DAY_MS, (period_end_ms - 1) // DAY_MS + 1)) if records else []
    missing_days = [d for d in expected_days if d not in covered_days]
    for day in missing_days[:50]:
        issues.append({"issue": "día sin funding", "day_ms": day * DAY_MS})
    intervals = Counter(round((b - a) / HOUR_MS, 3) for a, b in zip(sorted(set(times)), sorted(set(times))[1:]))
    empty = not records
    if empty:
        issues.append({"index": None, "issue": "sin datos: no hay eventos de funding"})
    if duplicates:
        issues.append({"issue": "eventos duplicados", "count": duplicates})
    if out_of_order:
        issues.append({"issue": "orden temporal incorrecto", "count": out_of_order})
    if outside:
        issues.append({"issue": "eventos fuera del periodo", "count": outside})
    ok = not (empty or duplicates or out_of_order or outside or invalid or missing_days)
    return {
        "ok": ok, "empty": empty, "rows": len(records),
        "first_time_ms": min(times) if times else None, "last_time_ms": max(times) if times else None,
        "duplicates": duplicates, "out_of_order": out_of_order, "outside_period": outside,
        "invalid_values": invalid, "missing_days": len(missing_days),
        "observed_intervals_hours": {str(k): v for k, v in sorted(intervals.items())},
        "issues": issues[:200], "repaired": False,
    }
