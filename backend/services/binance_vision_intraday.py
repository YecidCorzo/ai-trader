"""Read-only loader for 6h perpetual klines from data.binance.vision.

Used only by the pre-registered EMA cross 6h v1 experiment
(``docs/research/ema-cross-6h-v1-preregistration.md``). It reads static monthly
USDT-M perpetual files:

* ``futures/um/monthly/klines/<SYMBOL>/6h/<SYMBOL>-6h-YYYY-MM.zip``
* ``futures/um/monthly/fundingRate/<SYMBOL>/<SYMBOL>-fundingRate-YYYY-MM.zip``

It reuses the checksum, CSV and funding validation of
``services.binance_vision_data`` without changing that module, so the daily v1
experiment is unaffected. Missing files, checksum mismatches, malformed rows,
missing or duplicated 6h candles, days without funding and non-finite or
non-positive prices raise ``VisionDataError``. Nothing is interpolated.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from services.binance_vision_data import (
    BASE_URL, DAY_MS, Fetch, FundingEvent, VisionDataError,
    _day_ms, _decimal, _months, _require_symbol, _rows, _timestamp_ms,
    default_fetch, extract_single_csv, funding_url, parse_funding_csv,
    validate_funding_coverage, verify_checksum,
)

INTERVAL = "6h"
BAR_MS = 6 * 3_600_000
BARS_PER_DAY = DAY_MS // BAR_MS


@dataclass(frozen=True)
class Bar:
    open_time: int  # UTC milliseconds at 00:00, 06:00, 12:00 or 18:00
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    @property
    def day(self) -> date:
        return datetime.fromtimestamp(self.open_time / 1000, timezone.utc).date()


def kline_6h_url(symbol: str, year: int, month: int) -> str:
    _require_symbol(symbol)
    name = f"{symbol}-{INTERVAL}-{year:04d}-{month:02d}.zip"
    return f"{BASE_URL}/klines/{symbol}/{INTERVAL}/{name}"


def parse_6h_kline_csv(text: str, url: str) -> list[Bar]:
    rows = _rows(text)
    if rows and rows[0][0].strip().lower() == "open_time":
        rows = rows[1:]
    if not rows:
        raise VisionDataError(f"Sin velas en {url}")
    bars = []
    for number, row in enumerate(rows, start=1):
        if len(row) < 6:
            raise VisionDataError(f"Fila {number} incompleta en {url}")
        label = f"{url} fila {number}"
        open_time = _timestamp_ms(row[0], f"{label} open_time")
        if open_time % BAR_MS:
            raise VisionDataError(f"{label}: la vela de 6h no abre en 00/06/12/18 UTC")
        prices = [_decimal(row[index], f"{label} precio") for index in range(1, 5)]
        if any(price <= 0 for price in prices):
            raise VisionDataError(f"{label}: precio no positivo")
        o, h, l, c = prices
        if h < max(o, c) or l > min(o, c) or l > h:
            raise VisionDataError(f"{label}: OHLC incoherente")
        bars.append(Bar(open_time, o, h, l, c))
    return bars


def validate_bar_series(bars: list[Bar], start: date, end: date, label: str) -> None:
    """Every 6h candle from ``start`` 00:00 to ``end`` 18:00 UTC, once, in order."""
    if not bars:
        raise VisionDataError(f"{label}: sin velas")
    expected = _day_ms(start)
    for bar in bars:
        if bar.open_time != expected:
            missing = datetime.fromtimestamp(expected / 1000, timezone.utc)
            raise VisionDataError(f"{label}: falta o se duplica la vela de {missing:%Y-%m-%d %H:%M} UTC")
        expected += BAR_MS
    if bars[-1].open_time != _day_ms(end) + DAY_MS - BAR_MS:
        raise VisionDataError(f"{label}: la serie no llega al {end} 18:00 UTC")


def load_symbol_history_6h(symbol: str, start: date, end: date, fetch: Fetch = default_fetch) -> dict:
    """Load, verify and validate 6h candles and funding for ``[start, end]``.

    Returns ``{"candles", "funding", "provenance"}``; provenance lists every
    archive URL with its verified SHA-256.
    """
    _require_symbol(symbol)
    if end < start:
        raise VisionDataError("Rango de fechas inválido")
    bars: list[Bar] = []
    funding: list[FundingEvent] = []
    provenance = []
    for year, month in _months(start, end):
        for kind, url in (("klines", kline_6h_url(symbol, year, month)),
                          ("fundingRate", funding_url(symbol, year, month))):
            archive = fetch(url)
            checksum = fetch(url + ".CHECKSUM").decode("utf-8")
            digest = verify_checksum(archive, checksum, url)
            text = extract_single_csv(archive, url)
            if kind == "klines":
                bars.extend(parse_6h_kline_csv(text, url))
            else:
                funding.extend(parse_funding_csv(text, url))
            provenance.append({"url": url, "sha256": digest})
    start_ms, end_ms = _day_ms(start), _day_ms(end) + DAY_MS
    bars = sorted((bar for bar in bars if start_ms <= bar.open_time < end_ms), key=lambda bar: bar.open_time)
    funding = sorted((event for event in funding if start_ms <= event.time < end_ms), key=lambda event: event.time)
    validate_bar_series(bars, start, end, symbol)
    validate_funding_coverage(funding, start, end, symbol)
    return {"candles": bars, "funding": funding, "provenance": provenance}
