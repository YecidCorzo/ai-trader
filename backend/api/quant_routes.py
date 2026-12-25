"""Read-only route of the "Lab Cuantitativo" page (PAPER only, experimental)."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query

try:
    from backend.services.market_services import MarketDataError, MarketService
    from backend.services.quant_regime import RegimeError, build_regime_report
except ImportError:
    from services.market_services import MarketDataError, MarketService
    from services.quant_regime import RegimeError, build_regime_report

router = APIRouter()

QUANT_SYMBOLS = {"BTCUSDT": "BTC/USDT", "ETHUSDT": "ETH/USDT", "SOLUSDT": "SOL/USDT"}
HISTORY_DAYS = 3000          # Binance spot history starts in 2017 (2020 for SOL)
CACHE_SECONDS = 3600         # daily candles: one refresh per hour is plenty
_cache: dict = {}


def _daily_rows(symbol: str) -> list:
    return MarketService(symbol).get_candles(interval="1d", limit=HISTORY_DAYS, closed_only=True)


@router.get("/api/quant/regime")
def quant_regime(symbol: str = Query("BTCUSDT")):
    normalized = (symbol or "").strip().upper()
    if normalized not in QUANT_SYMBOLS:
        raise HTTPException(status_code=400,
                            detail="Símbolo no soportado. Usa uno de: " + ", ".join(QUANT_SYMBOLS))
    cached = _cache.get(normalized)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        report = build_regime_report(normalized, QUANT_SYMBOLS[normalized], _daily_rows(normalized))
    except MarketDataError as error:
        raise HTTPException(status_code=error.status_code,
                            detail="Proveedor de datos de mercado no disponible") from None
    except RegimeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    _cache[normalized] = (time.time(), report)
    return report
