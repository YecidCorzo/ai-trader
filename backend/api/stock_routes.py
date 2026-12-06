"""Read-only stock plan route for the "Modo Montrose" page (PAPER only)."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query

try:
    from backend.services.stock_market_service import StockDataError, fetch_by_ticker_or_name
    from backend.services.stock_plan import StockPlanError, build_stock_plan
    from backend.services.market_history import compare_history
    from backend.services.entry_ladder import LadderError, build_ladder
except ImportError:
    from services.entry_ladder import LadderError, build_ladder
    from services.market_history import compare_history
    from services.stock_market_service import StockDataError, fetch_by_ticker_or_name
    from services.stock_plan import StockPlanError, build_stock_plan

router = APIRouter()

CACHE_SECONDS = 600
CACHE_MAX = 50
_cache: dict = {}
HISTORY_CACHE_SECONDS = 1800
REFERENCE_CACHE_SECONDS = 6 * 3600
_history_cache: dict = {}
_reference_cache: dict = {"at": 0.0, "series": {}}


def _candles(ticker: str) -> dict:
    key = ticker.strip()
    cache_key = key.upper()
    now = time.monotonic()
    hit = _cache.get(cache_key)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    data = fetch_by_ticker_or_name(key)
    if len(_cache) >= CACHE_MAX:
        _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
    _cache[cache_key] = (now, data)
    return data


@router.get("/api/stocks/plan")
def get_stock_plan(
    ticker: str = Query(..., min_length=1, max_length=40),
    capital: float = Query(1000.0, gt=0, le=1e9),
    risk_percent: float = Query(1.0, gt=0, le=1.0),
):
    """Ticket prepared by the AI for one US or European stock. Nothing is sent to any broker."""
    try:
        data = _candles(ticker)
        plan = build_stock_plan(data["candles"], capital=capital, risk=risk_percent / 100)
    except StockDataError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from None
    except StockPlanError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    notes = ["Solo PAPER: no se envía ninguna orden a ningún bróker.",
             "Se decide con el último cierre diario; la entrada es una referencia para la próxima sesión."]
    if data.get("searched_for"):
        notes.insert(0, f"Buscaste «{data['searched_for']}»: se usa el ticker {data['ticker']} ({data['name']}).")
    if data["market_open"] is None:
        notes.append("Fuente de respaldo (Stooq): no se sabe si la bolsa está abierta; "
                     "el último precio puede ser de hoy y aún moverse.")
    return {
        "ticker": data["ticker"],
        "searched_for": data.get("searched_for"),
        "name": data["name"],
        "region": data["region"],
        "exchange": data["exchange_name"] or data["exchange"],
        "currency": data["currency"],
        "market_open": data["market_open"],
        "as_of_close": str(data["candles"][-1].day),
        "source": data["source"],
        "capital": capital,
        **plan,
        "notes": notes,
        "mode": "paper",
        "live_trading_authorized": False,
    }


@router.get("/api/history/compare")
def get_history_compare(
    symbol: str = Query(..., min_length=1, max_length=15),
    capital: float = Query(1000.0, gt=0, le=1e9),
    risk_percent: float = Query(1.0, gt=0, le=1.0),
):
    """Today's fall next to famous past falls, the cycle phase, the headlines and a 3-entry plan (read-only)."""
    key = symbol.strip().upper()
    now = time.monotonic()
    hit = _history_cache.get(key)
    if hit and now - hit[0] < HISTORY_CACHE_SECONDS:
        result = hit[1]
    else:
        if now - _reference_cache["at"] > REFERENCE_CACHE_SECONDS:
            _reference_cache.update(at=now, series={})
        try:
            result = compare_history(key, reference_cache=_reference_cache["series"])
        except StockDataError as error:
            raise HTTPException(status_code=error.status_code, detail=str(error)) from None
        if len(_history_cache) >= CACHE_MAX:
            _history_cache.pop(min(_history_cache, key=lambda k: _history_cache[k][0]))
        _history_cache[key] = (now, result)
    # The ladder depends on the person's capital, so it is computed on every request (never cached).
    try:
        ladder, ladder_error = build_ladder(result, capital=capital, risk=risk_percent / 100), None
    except LadderError as error:
        ladder, ladder_error = None, str(error)
    return {**result, "ladder": ladder, "ladder_error": ladder_error}
