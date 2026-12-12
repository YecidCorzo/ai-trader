"""Read-only adapter for Binance USDT-M perpetual history (data.binance.vision).

It reuses AI Trader's verified loaders without changing them:
``services.binance_vision_data`` (URLs, SHA-256 ``.CHECKSUM`` verification,
ZIP extraction, funding parsing, download) and
``services.binance_vision_intraday`` (6h URLs). NEXUS parses the full kline
columns itself (volume, quote volume, taker volume, trades), because the
existing parser keeps only OHLC.

Only monthly archives are read, so a period must end in a month that is
already published. Nothing is repaired or interpolated; every archive URL and
its verified SHA-256 goes into the provenance.
"""
from __future__ import annotations

import csv
import io
import time
from datetime import date, datetime, timezone
from typing import Callable

from ..datasets.records import funding_quality_report, funding_record, kline_record, record_to_candle
from ..errors import DataQualityError
from ..normalization.candles import check_period, quality_report
from ..reproducibility import utc_now
from .base import SourceDescription

SUPPORTED_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
SUPPORTED_INTERVALS = ("1d", "6h")
DAY_MS = 86_400_000


def _vision():
    try:
        import backend.services.binance_vision_data as daily
        import backend.services.binance_vision_intraday as intraday
    except ImportError:
        import services.binance_vision_data as daily
        import services.binance_vision_intraday as intraday
    return daily, intraday


def _day_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def _months(start: date, end: date):
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def parse_full_kline_csv(text: str, url: str) -> list[dict]:
    """Futures kline CSV (with or without header) → canonical records."""
    rows = [row for row in csv.reader(io.StringIO(text)) if row and any(cell.strip() for cell in row)]
    if rows and rows[0][0].strip().lower() == "open_time":
        rows = rows[1:]
    return [kline_record(row, f"{url} fila {number}") for number, row in enumerate(rows, start=1)]


class BinancePerpArchiveAdapter:
    kline_description = SourceDescription(
        source_id="binance_perp_klines", venue="binance", instrument_type="perpetual",
        endpoint="https://data.binance.vision/data/futures/um/monthly/klines",
        notes="Archivos mensuales verificados con su .CHECKSUM SHA-256 (solo lectura).",
    )
    funding_description = SourceDescription(
        source_id="binance_perp_funding", venue="binance", instrument_type="perpetual",
        endpoint="https://data.binance.vision/data/futures/um/monthly/fundingRate",
        notes="Eventos de funding con su hora real, archivos mensuales verificados (solo lectura).",
    )

    def __init__(self, fetch: Callable[[str], bytes] | None = None, clock: Callable[[], float] = time.time):
        self._fetch = fetch
        self._clock = clock

    def _fetcher(self, daily):
        return self._fetch or daily.default_fetch

    def _verified_text(self, url: str, provenance: list) -> str:
        daily, _ = _vision()
        fetch = self._fetcher(daily)
        archive = fetch(url)
        checksum = fetch(url + ".CHECKSUM").decode("utf-8")
        digest = daily.verify_checksum(archive, checksum, url)
        provenance.append({"url": url, "archive_sha256": digest, "checksum_verified": True})
        return daily.extract_single_csv(archive, url)

    def _kline_url(self, symbol: str, interval: str, year: int, month: int) -> str:
        daily, intraday = _vision()
        if interval == "1d":
            return daily.kline_url(symbol, year, month)
        return intraday.kline_6h_url(symbol, year, month)

    @staticmethod
    def _validate(symbol: str, start: date, end: date) -> str:
        symbol = (symbol or "").strip().upper()
        if symbol not in SUPPORTED_SYMBOLS:
            raise ValueError(f"Símbolo no soportado por NEXUS: {symbol}")
        if end < start:
            raise ValueError("Rango de fechas inválido")
        return symbol

    def fetch_klines(self, symbol: str, interval: str, start: date, end: date) -> dict:
        symbol = self._validate(symbol, start, end)
        if interval not in SUPPORTED_INTERVALS:
            raise ValueError(f"Intervalo no soportado en la etapa 1: {interval}")
        start_ms, end_ms = _day_ms(start), _day_ms(end) + DAY_MS
        provenance: list = []
        records = []
        for year, month in _months(start, end):
            url = self._kline_url(symbol, interval, year, month)
            records.extend(parse_full_kline_csv(self._verified_text(url, provenance), url))
        records.sort(key=lambda r: r["open_time_ms"])
        records = [r for r in records if start_ms <= r["open_time_ms"] < end_ms]
        candles = [record_to_candle(r, venue="binance", instrument_type="perpetual", symbol=symbol,
                                    interval=interval) for r in records]
        quality = check_period(quality_report(candles, interval=interval, now_ms=int(self._clock() * 1000)),
                               period_start_ms=start_ms, period_end_ms=end_ms, interval=interval)
        return {
            "records": records, "quality": quality,
            "dataset": {"source": self.kline_description.source_id, "venue": "binance",
                        "instrument_type": "perpetual", "symbol": symbol, "interval": interval,
                        "period_start": start.isoformat(), "period_end": end.isoformat()},
            "provenance": {"endpoint": self.kline_description.endpoint, "archives": provenance,
                           "via": "services.binance_vision_data (checksum, zip) + parser NEXUS de columnas completas",
                           "retrieved_at": utc_now()},
        }

    def fetch_funding(self, symbol: str, start: date, end: date) -> dict:
        symbol = self._validate(symbol, start, end)
        daily, _ = _vision()
        start_ms, end_ms = _day_ms(start), _day_ms(end) + DAY_MS
        provenance: list = []
        events = []
        for year, month in _months(start, end):
            url = daily.funding_url(symbol, year, month)
            try:
                events.extend(daily.parse_funding_csv(self._verified_text(url, provenance), url))
            except daily.VisionDataError as error:
                raise DataQualityError(f"Funding no válido en {url}: {error}") from error
        records = sorted((funding_record(e.time, e.rate) for e in events if start_ms <= e.time < end_ms),
                         key=lambda r: r["funding_time_ms"])
        quality = funding_quality_report(records, period_start_ms=start_ms, period_end_ms=end_ms)
        return {
            "records": records, "quality": quality,
            "dataset": {"source": self.funding_description.source_id, "venue": "binance",
                        "instrument_type": "perpetual", "symbol": symbol, "interval": "funding",
                        "period_start": start.isoformat(), "period_end": end.isoformat()},
            "provenance": {"endpoint": self.funding_description.endpoint, "archives": provenance,
                           "via": "services.binance_vision_data (checksum, zip, parse_funding_csv)",
                           "retrieved_at": utc_now()},
        }
