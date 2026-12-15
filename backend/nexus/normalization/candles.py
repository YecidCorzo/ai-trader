"""Normalised candles and a data-quality report that never repairs data.

All times are UTC epoch milliseconds. Problems (duplicates, gaps, wrong order,
impossible OHLC, non-finite or non-positive prices, still-forming candles) are
*reported* and, when strict, raise ``DataQualityError``. Nothing is
interpolated, filled or dropped silently.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from ..errors import DataQualityError
from ..reproducibility import sha256_json

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000,
    "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000,
}
INSTRUMENT_TYPES = ("spot", "perpetual", "stock", "index")


@dataclass(frozen=True)
class Candle:
    venue: str
    instrument_type: str
    symbol: str
    interval: str
    open_time_ms: int
    close_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    taker_buy_base_volume: float | None = None   # Binance klines field 9 (bar-level delta proxy)
    trades: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def interval_ms(interval: str) -> int:
    try:
        return INTERVAL_MS[interval]
    except KeyError as error:
        raise DataQualityError(f"Intervalo no soportado: {interval}") from error


def from_binance_kline(row, *, venue: str, instrument_type: str, symbol: str, interval: str) -> Candle:
    """Binance kline row → Candle. Malformed rows raise DataQualityError."""
    if instrument_type not in INSTRUMENT_TYPES:
        raise DataQualityError(f"Tipo de instrumento desconocido: {instrument_type}")
    try:
        candle = Candle(
            venue=venue, instrument_type=instrument_type, symbol=symbol, interval=interval,
            open_time_ms=int(row[0]), close_time_ms=int(row[6]),
            open=float(row[1]), high=float(row[2]), low=float(row[3]), close=float(row[4]),
            volume=float(row[5]),
            trades=int(row[8]) if len(row) > 8 else None,
            taker_buy_base_volume=float(row[9]) if len(row) > 9 else None,
        )
    except (TypeError, ValueError, IndexError) as error:
        raise DataQualityError("Vela de Binance con formato inválido") from error
    return candle


def _candle_problems(candle: Candle) -> list[str]:
    prices = (candle.open, candle.high, candle.low, candle.close)
    problems = []
    if not all(math.isfinite(p) for p in prices + (candle.volume,)):
        problems.append("valor no finito")
    elif any(p <= 0 for p in prices):
        problems.append("precio no positivo")
    elif candle.high < max(candle.open, candle.close, candle.low) or candle.low > min(candle.open, candle.close):
        problems.append("OHLC incoherente")
    if math.isfinite(candle.volume) and candle.volume < 0:
        problems.append("volumen negativo")
    if candle.taker_buy_base_volume is not None and math.isfinite(candle.volume) and not (
            0 <= candle.taker_buy_base_volume <= candle.volume * (1 + 1e-9)):
        problems.append("volumen taker fuera de rango")
    return problems


def quality_report(candles: list, *, interval: str, now_ms: int) -> dict:
    """Coverage and quality of a candle series (ascending order expected)."""
    step = interval_ms(interval)
    issues: list[dict] = []
    duplicates = gaps = missing = out_of_order = misaligned = forming = invalid = interval_mismatch = 0
    seen = set()
    previous = None
    for index, candle in enumerate(candles):
        if candle.interval != interval:
            interval_mismatch += 1
            issues.append({"index": index, "issue": "intervalo distinto", "interval": candle.interval,
                           "expected_interval": interval})
        if candle.open_time_ms in seen:
            duplicates += 1
            issues.append({"index": index, "issue": "vela duplicada", "open_time_ms": candle.open_time_ms})
        seen.add(candle.open_time_ms)
        if candle.open_time_ms % step:
            misaligned += 1
        if candle.close_time_ms > now_ms:
            forming += 1
            issues.append({"index": index, "issue": "vela todavía abierta", "open_time_ms": candle.open_time_ms})
        for problem in _candle_problems(candle):
            invalid += 1
            issues.append({"index": index, "issue": problem, "open_time_ms": candle.open_time_ms})
        if previous is not None:
            delta = candle.open_time_ms - previous.open_time_ms
            if delta < 0:
                out_of_order += 1
                issues.append({"index": index, "issue": "orden temporal incorrecto"})
            elif delta > step:
                gaps += 1
                missing += delta // step - 1
                issues.append({"index": index, "issue": "hueco", "missing_candles": delta // step - 1,
                               "after_open_time_ms": previous.open_time_ms})
        previous = candle
    empty = not candles
    if empty:
        issues.append({"index": None, "issue": "sin datos: la serie no tiene velas"})
    ok = not (empty or interval_mismatch or duplicates or gaps or out_of_order or forming or invalid
              or misaligned)
    first = candles[0].open_time_ms if candles else None
    last = candles[-1].open_time_ms if candles else None
    expected = (last - first) // step + 1 if candles else 0
    return {
        "ok": ok, "empty": empty, "rows": len(candles), "first_open_time_ms": first, "last_open_time_ms": last,
        "expected_rows": expected, "coverage": round(len(seen) / expected, 6) if expected else 0.0,
        "interval_mismatch": interval_mismatch, "duplicates": duplicates, "gaps": gaps, "missing_candles": missing,
        "out_of_order": out_of_order, "misaligned": misaligned, "forming": forming,
        "invalid_values": invalid, "issues": issues[:200], "repaired": False,
    }


def require_quality(report: dict) -> None:
    if report.get("empty"):
        raise DataQualityError("Sin datos de mercado: la serie está vacía")
    if not report["ok"]:
        raise DataQualityError(
            "Datos de mercado con problemas de calidad: "
            f"{report.get('interval_mismatch', 0)} con otro intervalo, {report['duplicates']} duplicadas, {report['gaps']} huecos, "
            f"{report['out_of_order']} fuera de orden, {report['forming']} abiertas, "
            f"{report['invalid_values']} valores inválidos, {report['misaligned']} desalineadas"
        )


def candles_sha256(candles: list) -> str:
    return sha256_json([c.to_dict() for c in candles])


def check_period(report: dict, *, period_start_ms: int, period_end_ms: int, interval: str) -> dict:
    """Require the series to cover exactly [start, end): first and last candle in place.

    Returns a new report; ``ok`` becomes False if the requested period is not
    fully covered (missing candles at either edge are reported, not filled).
    """
    step = interval_ms(interval)
    expected_first, expected_last = period_start_ms, period_end_ms - step
    report = dict(report, issues=list(report["issues"]))
    complete = (report["first_open_time_ms"] == expected_first and report["last_open_time_ms"] == expected_last)
    if not complete:
        report["issues"].append({"issue": "periodo incompleto", "expected_first_open_time_ms": expected_first,
                                 "expected_last_open_time_ms": expected_last,
                                 "first_open_time_ms": report["first_open_time_ms"],
                                 "last_open_time_ms": report["last_open_time_ms"]})
    report["period_complete"] = complete
    report["expected_rows"] = (period_end_ms - period_start_ms) // step
    report["coverage"] = round(report["rows"] / report["expected_rows"], 6) if report["expected_rows"] else 0.0
    report["ok"] = bool(report["ok"] and complete)
    return report
