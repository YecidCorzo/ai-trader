"""Candles of a chosen timeframe (5m to 1 week) for stocks and BTC / ETH / SOL (PAPER only).

The timeframe decides the kind of trading: 5-minute candles are for minutes-long
trades, daily candles for trades of days to weeks. Crypto candles come from the
public Binance market-data API; stock candles from Yahoo Finance's public chart
endpoint. Every answer is checked: Yahoo must return the interval that was asked
for, and still-forming candles are dropped. Read-only: nothing here places,
changes or closes any order.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

try:
    from backend.services.stock_market_service import (
        YAHOO_URL, REQUEST_TIMEOUT, StockCandle, StockDataError, parse_yahoo_chart,
    )
except ImportError:
    from services.stock_market_service import (
        YAHOO_URL, REQUEST_TIMEOUT, StockCandle, StockDataError, parse_yahoo_chart,
    )

HEADERS = {"User-Agent": "Mozilla/5.0 (AI Trader PAPER)"}
CANDLES = 300  # enough for the 200-candle average plus room for the swing structure
CRYPTO = {"BTCUSDT": "BTC / USDT", "ETHUSDT": "ETH / USDT", "SOLUSDT": "SOL / USDT"}


@dataclass(frozen=True)
class Timeframe:
    code: str
    label: str
    bars: str          # how the candles are named in the texts
    style: str         # what kind of trading it suits
    minutes: int
    binance: str
    yahoo_interval: str | None
    yahoo_range: str | None
    group: int         # Yahoo candles merged into one (4h = 4 x 60m)
    crypto_per_year: int
    stock_per_year: int


TIMEFRAMES = {
    "5m": Timeframe("5m", "5m", "velas de 5 minutos", "Scalping: operaciones de minutos; hay que mirar la pantalla.",
                    5, "5m", "5m", "60d", 1, 365 * 288, 252 * 78),
    "15m": Timeframe("15m", "15m", "velas de 15 minutos", "Day trading: de minutos a unas horas; se cierra en el día.",
                     15, "15m", "15m", "60d", 1, 365 * 96, 252 * 26),
    "1h": Timeframe("1h", "1H", "velas de 1 hora", "Intradía: operaciones de horas.",
                    60, "1h", "60m", "730d", 1, 365 * 24, 252 * 7),
    "4h": Timeframe("4h", "4H", "velas de 4 horas", "Swing corto: de 1 a varios días.",
                    240, "4h", "60m", "730d", 4, 365 * 6, 252 * 2),
    "1d": Timeframe("1d", "1D", "días", "Swing: de días a semanas.",
                    1440, "1d", None, None, 1, 365, 252),
    "1w": Timeframe("1w", "1S", "semanas", "Posición: de semanas a meses.",
                    10080, "1w", None, None, 1, 52, 52),
}


def get_timeframe(code: str) -> Timeframe:
    tf = TIMEFRAMES.get((code or "").strip().lower())
    if tf is None:
        raise StockDataError("Temporalidad no válida. Usa 5m, 15m, 1h, 4h, 1d o 1w", 400)
    return tf


def _naive(stamp_seconds: float) -> datetime:
    return datetime.fromtimestamp(stamp_seconds, timezone.utc).replace(tzinfo=None)


# ---------- crypto (Binance) ----------

def binance_candles(symbol: str, tf: Timeframe, *, klines=None, now_ms: int | None = None) -> list:
    """Closed Binance candles as StockCandle(day=datetime in UTC, ...)."""
    if symbol not in CRYPTO:
        raise StockDataError("Cripto disponible: BTCUSDT, ETHUSDT y SOLUSDT", 400)
    if klines is None:
        try:
            from backend.services.market_services import MarketDataError, MarketService
        except ImportError:
            from services.market_services import MarketDataError, MarketService
        try:
            rows = MarketService(symbol).get_candles(interval=tf.binance, limit=CANDLES, closed_only=True)
        except MarketDataError as error:
            raise StockDataError(str(error)) from None
    else:
        rows = klines(symbol, tf.binance, CANDLES)
    now_ms = now_ms if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    candles = []
    try:
        for row in rows:
            if int(row[6]) > now_ms:
                continue  # still forming
            candles.append(StockCandle(_naive(int(row[0]) / 1000), float(row[1]), float(row[2]),
                                       float(row[3]), float(row[4])))
    except (TypeError, ValueError, IndexError):
        raise StockDataError("Binance devolvió velas no válidas") from None
    return candles


# ---------- stocks (Yahoo) ----------

GRANULARITY_ALIASES = {"60m": {"60m", "1h"}, "5m": {"5m"}, "15m": {"15m"}, "1d": {"1d"}}


def parse_intraday(payload, interval: str, minutes: int, now: datetime) -> list:
    """Yahoo intraday candles in exchange local time, without the one that is still forming."""
    try:
        result = payload["chart"]["result"][0]
        meta = result["meta"]
        stamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError):
        raise StockDataError("No hay datos intradía para ese ticker") from None
    granularity = meta.get("dataGranularity")
    if granularity is not None and granularity not in GRANULARITY_ALIASES.get(interval, {interval}):
        raise StockDataError(f"Yahoo no envió velas de {interval} (envió {granularity})")
    offset = int(meta.get("gmtoffset") or 0)
    scale = 0.01 if meta.get("currency") == "GBp" else 1.0  # London quotes in pence; capital is in pounds
    now_s = now.timestamp()
    candles = []
    for index, stamp in enumerate(stamps):
        values = [quote.get(key, [None] * len(stamps))[index] for key in ("open", "high", "low", "close")]
        if any(value is None for value in values) or int(stamp) + minutes * 60 > now_s:
            continue
        candles.append(StockCandle(_naive(int(stamp) + offset), *(float(v) * scale for v in values)))
    return candles


def exchange_today(payload, now: datetime):
    """Today's date in the exchange's own time zone."""
    try:
        offset = int(payload["chart"]["result"][0]["meta"].get("gmtoffset") or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        offset = 0
    return _naive(now.timestamp() + offset).date()


def merge_candles(candles: list, key) -> list:
    """Merge consecutive candles with the same key into one OHLC candle."""
    merged, group, current = [], [], None
    for c in candles:
        k = key(c)
        if group and k != current:
            merged.append(_ohlc(group))
            group = []
        group.append(c)
        current = k
    if group:
        merged.append(_ohlc(group))
    return merged


def _ohlc(group):
    return StockCandle(group[0].day, group[0].open, max(c.high for c in group),
                       min(c.low for c in group), group[-1].close)


def yahoo_candles(ticker: str, tf: Timeframe, *, http_get, now: datetime, daily=None) -> list:
    """Stock candles for any timeframe. ``daily`` reuses already fetched daily candles for 1d."""
    if tf.code == "1d":
        return list(daily or [])
    if tf.code == "1w":
        start = now.date() - timedelta(days=6 * 366)
        to_stamp = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
        params = {"period1": to_stamp(start), "period2": to_stamp(now.date() + timedelta(days=1)), "interval": "1d"}
    else:
        params = {"interval": tf.yahoo_interval, "range": tf.yahoo_range}
    try:
        response = http_get(YAHOO_URL.format(ticker=ticker), params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        if response.status_code != 200:
            raise StockDataError(f"Yahoo respondió {response.status_code}")
        payload = response.json()
    except StockDataError:
        raise
    except Exception as error:
        raise StockDataError(f"Velas no disponibles: {type(error).__name__}") from None
    today = exchange_today(payload, now)
    if tf.code == "1w":
        data = parse_yahoo_chart(payload, now)
        if data.get("granularity") not in (None, "1d"):
            raise StockDataError("Yahoo no envió precios diarios para las velas semanales")
        weekly = merge_candles(data["candles"], key=lambda c: c.day.isocalendar()[:2])
        # The current week is not over: its candle is still forming.
        if weekly and weekly[-1].day.isocalendar()[:2] == today.isocalendar()[:2]:
            weekly = weekly[:-1]
        return weekly
    candles = parse_intraday(payload, tf.yahoo_interval, tf.minutes // tf.group if tf.group > 1 else tf.minutes, now)
    if tf.group > 1:
        candles = merge_candles(candles, key=lambda c: (c.day.date(), c.day.hour // 4))
        # A 4H block from today may still receive hourly candles, so it is treated as still forming.
        if candles and candles[-1].day.date() == today:
            candles = candles[:-1]
    return candles


def validation_text(is_crypto: bool, symbol: str, tf: Timeframe) -> str:
    if is_crypto and tf.code == "1d" and symbol in ("BTCUSDT", "ETHUSDT"):
        return ("Misma idea que tu estrategia de tendencia diaria (validada con BTC y ETH), aplicada aquí con "
                "stop de 2 ATR y objetivos; no es exactamente la misma regla.")
    where = "esta criptomoneda" if is_crypto else "acciones"
    return (f"Regla en prueba: la estrategia de tendencia nunca se probó con {where} en {tf.bars}. "
            "No le des la misma confianza." + (" En temporalidades cortas las comisiones pesan mucho más."
                                                if tf.minutes <= 60 else ""))
