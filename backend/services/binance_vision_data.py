"""Read-only loader for Binance public historical files (data.binance.vision).

Used by the pre-registered daily trend long/short v1 experiment
(``docs/research/trend-long-short-daily-v1-preregistration.md``). It reads
static monthly USDT-M perpetual files only:

* ``futures/um/monthly/klines/<SYMBOL>/1d/<SYMBOL>-1d-YYYY-MM.zip``
* ``futures/um/monthly/fundingRate/<SYMBOL>/<SYMBOL>-fundingRate-YYYY-MM.zip``

Every archive is verified against its published ``.CHECKSUM`` (SHA-256)
before parsing. Missing files, checksum mismatches, malformed rows, gaps,
duplicates or non-finite values raise ``VisionDataError``. Nothing is
interpolated or substituted. No credentials, account or order endpoints are
used. All prices and rates are returned as ``Decimal``.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
from typing import Callable
import zipfile

BASE_URL = "https://data.binance.vision/data/futures/um/monthly"
DAY_MS = 86_400_000
SUPPORTED_SYMBOLS = ("BTCUSDT", "ETHUSDT")


class VisionDataError(ValueError):
    """Raised when public historical data is missing or fails validation."""


@dataclass(frozen=True)
class DailyCandle:
    open_time: int  # UTC milliseconds at 00:00
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    @property
    def day(self) -> date:
        return datetime.fromtimestamp(self.open_time / 1000, timezone.utc).date()


@dataclass(frozen=True)
class FundingEvent:
    time: int  # UTC milliseconds
    rate: Decimal


Fetch = Callable[[str], bytes]


def _require_symbol(symbol: str) -> None:
    if symbol not in SUPPORTED_SYMBOLS:
        raise VisionDataError(f"Símbolo no pre-registrado: {symbol}")


def kline_url(symbol: str, year: int, month: int) -> str:
    _require_symbol(symbol)
    name = f"{symbol}-1d-{year:04d}-{month:02d}.zip"
    return f"{BASE_URL}/klines/{symbol}/1d/{name}"


def funding_url(symbol: str, year: int, month: int) -> str:
    _require_symbol(symbol)
    name = f"{symbol}-fundingRate-{year:04d}-{month:02d}.zip"
    return f"{BASE_URL}/fundingRate/{symbol}/{name}"


def verify_checksum(archive: bytes, checksum_text: str, url: str) -> str:
    """Return the archive SHA-256 if it matches the published checksum."""
    expected_name = url.rsplit("/", 1)[-1]
    parts = checksum_text.strip().split()
    if len(parts) != 2 or parts[1].lstrip("*") != expected_name:
        raise VisionDataError(f"CHECKSUM con formato inesperado para {expected_name}")
    expected = parts[0].lower()
    if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
        raise VisionDataError(f"CHECKSUM inválido para {expected_name}")
    actual = hashlib.sha256(archive).hexdigest()
    if actual != expected:
        raise VisionDataError(f"Checksum SHA-256 no coincide para {expected_name}")
    return actual


def extract_single_csv(archive: bytes, url: str) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            names = [name for name in bundle.namelist() if not name.endswith("/")]
            if len(names) != 1 or not names[0].endswith(".csv"):
                raise VisionDataError(f"El archivo {url} debe contener exactamente un CSV")
            return bundle.read(names[0]).decode("utf-8")
    except zipfile.BadZipFile:
        raise VisionDataError(f"ZIP inválido: {url}") from None


def _decimal(value: str, label: str) -> Decimal:
    try:
        number = Decimal(value.strip())
    except (InvalidOperation, AttributeError):
        raise VisionDataError(f"{label} no es numérico: {value!r}") from None
    if not number.is_finite():
        raise VisionDataError(f"{label} no es finito")
    return number


def _timestamp_ms(value: str, label: str) -> int:
    number = _decimal(value, label)
    if number != number.to_integral_value() or number <= 0:
        raise VisionDataError(f"{label} no es un timestamp válido")
    stamp = int(number)
    # Binance switched some datasets to microseconds; normalise to ms.
    if stamp >= 10**15:
        if stamp % 1000:
            raise VisionDataError(f"{label} en microsegundos no alinea a ms")
        stamp //= 1000
    return stamp


def _rows(text: str) -> list[list[str]]:
    return [row for row in csv.reader(io.StringIO(text)) if row and any(cell.strip() for cell in row)]


def parse_kline_csv(text: str, url: str) -> list[DailyCandle]:
    rows = _rows(text)
    if rows and rows[0][0].strip().lower() == "open_time":
        rows = rows[1:]
    if not rows:
        raise VisionDataError(f"Sin velas en {url}")
    candles = []
    for number, row in enumerate(rows, start=1):
        if len(row) < 6:
            raise VisionDataError(f"Fila {number} incompleta en {url}")
        label = f"{url} fila {number}"
        open_time = _timestamp_ms(row[0], f"{label} open_time")
        if open_time % DAY_MS:
            raise VisionDataError(f"{label}: la vela diaria no abre a 00:00 UTC")
        prices = [_decimal(row[index], f"{label} precio") for index in range(1, 5)]
        if any(price <= 0 for price in prices):
            raise VisionDataError(f"{label}: precio no positivo")
        o, h, l, c = prices
        if h < max(o, c) or l > min(o, c) or l > h:
            raise VisionDataError(f"{label}: OHLC incoherente")
        candles.append(DailyCandle(open_time, o, h, l, c))
    return candles


def parse_funding_csv(text: str, url: str) -> list[FundingEvent]:
    rows = _rows(text)
    if rows and not rows[0][0].strip().lstrip("-").isdigit():
        header = [cell.strip().lower() for cell in rows[0]]
        if header not in (
            ["calc_time", "funding_interval_hours", "last_funding_rate"],
            ["calc_time", "last_funding_rate"],
        ):
            raise VisionDataError(f"Cabecera de funding desconocida en {url}: {header}")
        rows = rows[1:]
    if not rows:
        raise VisionDataError(f"Sin eventos de funding en {url}")
    events = []
    for number, row in enumerate(rows, start=1):
        label = f"{url} fila {number}"
        if len(row) == 3:
            time_cell, rate_cell = row[0], row[2]
        elif len(row) == 2:
            time_cell, rate_cell = row[0], row[1]
        else:
            raise VisionDataError(f"{label}: número de columnas inesperado")
        rate = _decimal(rate_cell, f"{label} rate")
        if abs(rate) >= Decimal("0.1"):
            raise VisionDataError(f"{label}: funding fuera de rango plausible")
        events.append(FundingEvent(_timestamp_ms(time_cell, f"{label} time"), rate))
    return events


def _months(start: date, end: date):
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        month += 1
        if month == 13:
            year, month = year + 1, 1


def _day_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def validate_daily_series(candles: list[DailyCandle], start: date, end: date, label: str) -> None:
    if not candles:
        raise VisionDataError(f"{label}: sin velas")
    expected = _day_ms(start)
    for candle in candles:
        if candle.open_time != expected:
            missing = datetime.fromtimestamp(expected / 1000, timezone.utc).date()
            raise VisionDataError(f"{label}: falta o se duplica la vela del {missing}")
        expected += DAY_MS
    if candles[-1].open_time != _day_ms(end):
        raise VisionDataError(f"{label}: la serie no llega al {end}")


def validate_funding_coverage(events: list[FundingEvent], start: date, end: date, label: str) -> None:
    times = [event.time for event in events]
    if times != sorted(times) or len(set(times)) != len(times):
        raise VisionDataError(f"{label}: funding desordenado o duplicado")
    covered = {event.time // DAY_MS for event in events}
    day = _day_ms(start) // DAY_MS
    last = _day_ms(end) // DAY_MS
    while day <= last:
        if day not in covered:
            missing = datetime.fromtimestamp(day * DAY_MS / 1000, timezone.utc).date()
            raise VisionDataError(f"{label}: sin funding el {missing}")
        day += 1


def default_fetch(url: str) -> bytes:
    import requests

    try:
        response = requests.get(url, timeout=30)
    except requests.RequestException as error:
        raise VisionDataError(f"No se pudo descargar {url}: {type(error).__name__}") from None
    if response.status_code != 200:
        raise VisionDataError(f"Descarga fallida ({response.status_code}): {url}")
    return response.content


def load_symbol_history(
    symbol: str, start: date, end: date, fetch: Fetch = default_fetch,
) -> dict:
    """Load, verify and validate daily candles and funding for ``[start, end]``.

    Returns ``{"candles", "funding", "provenance"}``; provenance lists every
    archive URL with its verified SHA-256.
    """
    _require_symbol(symbol)
    if end < start:
        raise VisionDataError("Rango de fechas inválido")
    candles: list[DailyCandle] = []
    funding: list[FundingEvent] = []
    provenance = []
    for year, month in _months(start, end):
        for kind, url in (("klines", kline_url(symbol, year, month)),
                          ("fundingRate", funding_url(symbol, year, month))):
            archive = fetch(url)
            checksum = fetch(url + ".CHECKSUM").decode("utf-8")
            digest = verify_checksum(archive, checksum, url)
            text = extract_single_csv(archive, url)
            if kind == "klines":
                candles.extend(parse_kline_csv(text, url))
            else:
                funding.extend(parse_funding_csv(text, url))
            provenance.append({"url": url, "sha256": digest})
    start_ms, end_ms = _day_ms(start), _day_ms(end) + DAY_MS
    candles = sorted(
        (candle for candle in candles if start_ms <= candle.open_time < end_ms),
        key=lambda candle: candle.open_time,
    )
    funding = sorted(
        (event for event in funding if start_ms <= event.time < end_ms),
        key=lambda event: event.time,
    )
    validate_daily_series(candles, start, end, symbol)
    validate_funding_coverage(funding, start, end, symbol)
    return {"candles": candles, "funding": funding, "provenance": provenance}
