"""Public, read-only daily prices for US and European stocks and the EUR/SEK pair (PAPER only).

Reads Yahoo Finance's public chart endpoint (no key, no account, market data
only). If Yahoo fails for a US ticker, the public Stooq daily CSV is tried.
Nothing here places, changes or closes any order.

Only completed daily candles are returned: while the exchange's regular
session is open, today's candle is still moving and is dropped.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
STOOQ_URL = "https://stooq.com/q/d/l/"
YAHOO_SEARCH_URL = "https://query1.finance.yahoo.com/v1/finance/search"
HISTORY_RANGE = "2y"  # about 500 trading days: enough for the 200-day average
REQUEST_TIMEOUT = 10

# Yahoo suffixes of European exchanges. A ticker without a suffix is a US stock.
EUROPE_SUFFIXES = {
    "ST": "Bolsa de Estocolmo",
    "CO": "Bolsa de Copenhague",
    "HE": "Bolsa de Helsinki",
    "OL": "Bolsa de Oslo",
    "DE": "Xetra (Alemania)",
    "F": "Bolsa de Fráncfort",
    "PA": "Euronext París",
    "AS": "Euronext Ámsterdam",
    "BR": "Euronext Bruselas",
    "LS": "Euronext Lisboa",
    "IR": "Euronext Dublín",
    "MI": "Bolsa de Milán",
    "MC": "Bolsa de Madrid",
    "L": "Bolsa de Londres",
    "SW": "SIX (Suiza)",
    "VI": "Bolsa de Viena",
}
ALLOWED_CURRENCIES = {"USD", "EUR", "SEK", "DKK", "NOK", "GBP", "GBp", "CHF"}
# Currency pairs (Yahoo "=X" tickers). LONG means buying the first currency and paying with the second.
FX_PAIRS = {
    "EURSEK=X": {"base": "EUR", "quote": "SEK", "name": "Comprar euros con coronas (EUR/SEK)",
                 "units": ("euro", "euros")},
    "SEKEUR=X": {"base": "SEK", "quote": "EUR", "name": "Comprar coronas con euros (SEK/EUR)",
                 "units": ("corona", "coronas")},
}
FX_EXCHANGE = "Divisas (Yahoo Finance)"
# "EUR/SEK" or "EURSEK" is the pair as markets write it (price of 1 EUR in SEK). "SEK to EUR" or
# "SEK a EUR" is a conversion: change SEK into EUR, which means buying euros, so it is the EUR/SEK pair.
_FX_INPUT = re.compile(r"^([A-Z]{3})\s*(/|-|TO|A|→)?\s*([A-Z]{3})(=X)?$")
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9\-&]{0,11}(\.[A-Z]{1,2})?$")
_NAME = re.compile(r"^[\w][\w .,&'\-]{1,39}$", re.UNICODE)


class StockDataError(ValueError):
    """Fail-closed error with a Spanish message safe to show to the user."""

    def __init__(self, message: str, status_code: int = 503):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class StockCandle:
    day: date
    open: float
    high: float
    low: float
    close: float


def fx_pair(raw):
    """Yahoo ticker of a supported currency pair ("EUR/SEK", "eur to sek", "EURSEK=X"), or None."""
    match = _FX_INPUT.match((raw or "").strip().upper()) if isinstance(raw, str) else None
    if not match:
        return None
    first, separator, second = match.group(1), match.group(2), match.group(3)
    if separator in ("TO", "A", "→"):
        first, second = second, first   # "SEK to EUR": you pay SEK and get EUR
    ticker = first + second + "=X"
    return ticker if ticker in FX_PAIRS else None


def normalize_ticker(raw) -> tuple:
    """Return (ticker, region, exchange) or raise StockDataError(400)."""
    fx = fx_pair(raw)
    if fx:
        return fx, "FX", FX_EXCHANGE
    ticker = (raw or "").strip().upper() if isinstance(raw, str) else ""
    if not _TICKER.match(ticker):
        raise StockDataError("Ticker no válido. Ejemplos: AAPL, NVDA, VOLV-B.ST, SAP.DE", 400)
    if "." not in ticker:
        return ticker, "US", "EE. UU. (NYSE / NASDAQ)"
    suffix = ticker.rsplit(".", 1)[1]
    if suffix not in EUROPE_SUFFIXES:
        raise StockDataError("Solo se admiten acciones de EE. UU. y Europa. "
                             "Sufijos europeos: ." + ", .".join(EUROPE_SUFFIXES), 400)
    return ticker, "EU", EUROPE_SUFFIXES[suffix]


def parse_yahoo_chart(payload, now: datetime) -> dict:
    """Parse a Yahoo chart response into completed daily candles and metadata."""
    try:
        result = payload["chart"]["result"][0]
        meta = result["meta"]
        stamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError):
        raise StockDataError("No hay datos para ese ticker") from None
    currency = meta.get("currency")
    if currency not in ALLOWED_CURRENCIES:
        raise StockDataError("Solo se admiten acciones de EE. UU. y Europa", 400)
    # London quotes in pence (GBp); the person types capital in pounds, so convert.
    scale = 0.01 if currency == "GBp" else 1.0
    currency = "GBP" if currency == "GBp" else currency
    offset = int(meta.get("gmtoffset") or 0)  # exchange offset from UTC, in seconds
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    now_s = int(now.timestamp())
    market_open = bool(regular) and int(regular.get("start", 0)) <= now_s < int(regular.get("end", 0))
    today = datetime.fromtimestamp(now_s + offset, timezone.utc).date()

    candles = []
    for index, stamp in enumerate(stamps):
        values = [quote.get(key, [None] * len(stamps))[index] for key in ("open", "high", "low", "close")]
        if any(value is None for value in values):
            continue  # holidays or gaps that Yahoo leaves empty
        day = datetime.fromtimestamp(int(stamp) + offset, timezone.utc).date()
        if market_open and day >= today:
            continue  # today's candle is not closed yet
        candles.append(StockCandle(day, *(float(v) * scale for v in values)))
    candles = _deduplicate(candles)
    return {
        "name": meta.get("longName") or meta.get("shortName") or meta.get("symbol"),
        "currency": currency,
        "exchange_name": meta.get("fullExchangeName") or meta.get("exchangeName"),
        "market_open": market_open,
        "candles": candles,
        "source": "Yahoo Finance",
        "granularity": meta.get("dataGranularity"),
    }


def parse_stooq_csv(text: str) -> list:
    reader = csv.DictReader(io.StringIO(text))
    candles = []
    try:
        for row in reader:
            candles.append(StockCandle(date.fromisoformat(row["Date"]), float(row["Open"]),
                                       float(row["High"]), float(row["Low"]), float(row["Close"])))
    except (KeyError, ValueError, TypeError):
        raise StockDataError("Datos de Stooq no válidos") from None
    return _deduplicate(candles)


def _deduplicate(candles: list) -> list:
    by_day = {candle.day: candle for candle in candles}
    return [by_day[day] for day in sorted(by_day)]


def fetch_daily_stock_candles(ticker: str, *, http_get=None, now: datetime | None = None,
                              history_range: str = HISTORY_RANGE) -> dict:
    """Completed daily candles plus metadata. Raises StockDataError (fail closed)."""
    ticker, region, exchange = normalize_ticker(ticker)
    if http_get is None:
        import requests
        http_get = requests.get
    now = now or datetime.now(timezone.utc)
    try:
        response = http_get(YAHOO_URL.format(ticker=ticker),
                            params={"range": history_range, "interval": "1d"},
                            headers={"User-Agent": "Mozilla/5.0 (AI Trader PAPER)"},
                            timeout=REQUEST_TIMEOUT)
        if response.status_code == 404:
            raise StockDataError("No se encontró ese ticker", 404)
        if response.status_code != 200:
            raise StockDataError(f"Yahoo respondió {response.status_code}")
        data = parse_yahoo_chart(response.json(), now)
    except StockDataError as error:
        if region != "US" or error.status_code in (400, 404):
            raise
        data = _fetch_stooq(ticker, http_get)
    except Exception as error:  # network or JSON failures
        if region != "US":
            raise StockDataError(f"Datos de acciones no disponibles: {type(error).__name__}") from None
        data = _fetch_stooq(ticker, http_get)
    data.update({"ticker": ticker, "region": region, "exchange": exchange})
    if region == "FX":
        data["name"] = FX_PAIRS[ticker]["name"]
        if data["currency"] != FX_PAIRS[ticker]["quote"]:
            raise StockDataError("Yahoo devolvió una moneda inesperada para ese par de divisas")
    return data


def _fetch_stooq(ticker: str, http_get) -> dict:
    """US fallback. Stooq has no market-hours flag, so the last row may be today's."""
    try:
        response = http_get(STOOQ_URL, params={"s": ticker.lower() + ".us", "i": "d"},
                            timeout=REQUEST_TIMEOUT)
        if response.status_code != 200:
            raise StockDataError(f"Stooq respondió {response.status_code}")
        candles = parse_stooq_csv(response.text)
    except StockDataError:
        raise
    except Exception as error:
        raise StockDataError(f"Datos de acciones no disponibles: {type(error).__name__}") from None
    if not candles:
        raise StockDataError("No hay datos para ese ticker", 404)
    return {"name": ticker, "currency": "USD", "exchange_name": None, "market_open": None,
            "candles": candles[-520:], "source": "Stooq"}


def _allowed_symbol(symbol) -> bool:
    try:
        normalize_ticker(symbol)
        return True
    except StockDataError:
        return False


def search_ticker(query: str, *, http_get) -> dict:
    """Find the ticker of a US or European company by its name (e.g. "Coinbase" -> COIN)."""
    text = (query or "").strip() if isinstance(query, str) else ""
    if not _NAME.match(text):
        raise StockDataError("Escribe el ticker (AAPL) o el nombre de la empresa (Apple)", 400)
    try:
        response = http_get(YAHOO_SEARCH_URL, params={"q": text, "quotesCount": 10, "newsCount": 0},
                            headers={"User-Agent": "Mozilla/5.0 (AI Trader PAPER)"},
                            timeout=REQUEST_TIMEOUT)
        if response.status_code != 200:
            raise StockDataError(f"Yahoo respondió {response.status_code}")
        quotes = response.json().get("quotes") or []
    except StockDataError:
        raise
    except Exception as error:
        raise StockDataError(f"Búsqueda no disponible: {type(error).__name__}") from None
    for quote in quotes:
        symbol = str(quote.get("symbol") or "").upper()
        if quote.get("quoteType") == "EQUITY" and _allowed_symbol(symbol):
            return {"ticker": symbol, "name": quote.get("longname") or quote.get("shortname") or symbol}
    raise StockDataError(f"No encontré ninguna acción de EE. UU. o Europa llamada «{text}»", 404)


def fetch_by_ticker_or_name(query: str, *, http_get=None, now: datetime | None = None) -> dict:
    """Use the text as a ticker; if it is not one, search it as a company name."""
    if http_get is None:
        import requests
        http_get = requests.get
    raw = (query or "").strip().upper() if isinstance(query, str) else ""
    if fx_pair(raw) or _TICKER.match(raw):
        try:
            data = fetch_daily_stock_candles(raw, http_get=http_get, now=now)
            data["searched_for"] = None
            return data
        except StockDataError as error:
            if error.status_code != 404:
                raise
    found = search_ticker(query, http_get=http_get)
    data = fetch_daily_stock_candles(found["ticker"], http_get=http_get, now=now)
    data["searched_for"] = query.strip()
    if data.get("name") in (None, found["ticker"]):
        data["name"] = found["name"]
    return data
