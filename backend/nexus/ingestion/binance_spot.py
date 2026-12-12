"""Read-only adapter over AI Trader's Binance spot client (``MarketService``).

It reuses ``services.market_services.MarketService`` without copying or
changing it, always with ``closed_only=True``, and returns normalised candles
plus a quality report. It does not repair data and does not cache anything.
"""
from __future__ import annotations

import time
from typing import Callable

from ..normalization.candles import candles_sha256, from_binance_kline, interval_ms, quality_report
from ..reproducibility import utc_now
from .base import ReadOnlyView, SourceDescription

ALLOWED_METHODS = frozenset({"get_candles"})
MAX_LIMIT = 5000
SUPPORTED_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def _default_service_factory(symbol: str):
    try:
        from backend.services.market_services import MarketService
    except ImportError:
        from services.market_services import MarketService
    return MarketService(symbol)


class BinanceSpotCandleAdapter:
    description = SourceDescription(
        source_id="binance_spot_klines",
        venue="binance",
        instrument_type="spot",
        endpoint="https://data-api.binance.vision/api/v3/klines",
        notes="Velas cerradas de Binance spot vía MarketService de AI Trader (solo lectura).",
    )

    def __init__(self, service_factory: Callable | None = None, clock: Callable[[], float] = time.time):
        self._factory = service_factory or _default_service_factory
        self._clock = clock

    def fetch_closed_candles(self, symbol: str, interval: str, limit: int) -> dict:
        symbol = (symbol or "").strip().upper()
        if symbol not in SUPPORTED_SYMBOLS:
            raise ValueError(f"Símbolo no soportado por NEXUS: {symbol}")
        interval_ms(interval)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit debe estar entre 1 y {MAX_LIMIT}")
        # The service lives only inside this call: never stored, returned or exposed.
        rows = ReadOnlyView(self._factory(symbol), ALLOWED_METHODS).get_candles(
            interval=interval, limit=limit, closed_only=True)
        candles = [from_binance_kline(row, venue="binance", instrument_type="spot",
                                      symbol=symbol, interval=interval) for row in rows]
        report = quality_report(candles, interval=interval, now_ms=int(self._clock() * 1000))
        return {
            "source": self.description.source_id, "symbol": symbol, "interval": interval,
            "requested": limit, "candles": candles, "quality": report,
            "content_sha256": candles_sha256(candles), "retrieved_at": utc_now(),
        }
