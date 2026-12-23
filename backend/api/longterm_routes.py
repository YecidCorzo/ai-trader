"""Long-term investing page: research one market and keep a journal that checks the results later."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query

try:
    from backend.services.long_term_research import ResearchJournal, evaluate, research
    from backend.services.market_history import fetch_weekly_closes
    from backend.services.stock_market_service import StockDataError, _TICKER, fx_pair, search_ticker
    from backend.api import stock_routes
except ImportError:
    from services.long_term_research import ResearchJournal, evaluate, research
    from services.market_history import fetch_weekly_closes
    from services.stock_market_service import StockDataError, _TICKER, fx_pair, search_ticker
    from api import stock_routes

router = APIRouter()
journal = ResearchJournal()
CACHE_SECONDS = 1800
SERIES_CACHE_SECONDS = 6 * 3600
_cache: dict = {}
_series_cache: dict = {}
CRYPTO_ALIASES = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "BITCOIN": "BTCUSDT",
                  "ETHEREUM": "ETHUSDT", "SOLANA": "SOLUSDT"}


def _resolve(raw: str) -> str:
    key = raw.strip().upper()
    key = CRYPTO_ALIASES.get(key, key)
    if key in ("BTCUSDT", "ETHUSDT", "SOLUSDT") or fx_pair(key) or _TICKER.match(key):
        return key
    import requests
    return search_ticker(raw, http_get=requests.get)["ticker"]


def _run(symbol: str, capital: float, months: int) -> dict:
    key = (symbol, round(capital, 2), months)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    result = research(symbol, capital=capital, months=months, reference_cache=stock_routes._reference_cache["series"])
    if len(_cache) >= 50:
        _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
    _cache[key] = (time.monotonic(), result)
    return result


@router.get("/api/longterm/research")
def get_research(
    symbol: str = Query(..., min_length=1, max_length=40),
    capital: float = Query(1000.0, gt=0, le=1e9),
    months: int = Query(12, ge=1, le=36),
    save: bool = Query(True),
):
    """Long-term research of one stock, crypto or currency pair. Read-only, PAPER only."""
    try:
        resolved = _resolve(symbol)
        try:
            result = _run(resolved, capital, months)
        except StockDataError as error:
            # A word that looks like a ticker but is not one ("Coinbase" -> COIN): search it by name.
            if error.status_code != 404 or resolved in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
                raise
            import requests
            result = _run(search_ticker(symbol, http_get=requests.get)["ticker"], capital, months)
    except StockDataError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from None
    record = journal.save(result) if save else None
    return {**result, "journal_id": record["id"] if record else None}


def _series_for(symbol: str, since):
    hit = _series_cache.get(symbol)
    if hit and time.monotonic() - hit[0] < SERIES_CACHE_SECONDS and hit[2] <= since:
        return hit[1]
    import requests
    now = datetime.now(timezone.utc)
    series, _ = fetch_weekly_closes(symbol, http_get=requests.get, now=now, start=since - timedelta(days=7))
    _series_cache[symbol] = (time.monotonic(), series, since)
    return series


@router.get("/api/longterm/journal")
def get_journal():
    records = journal.list()
    earliest = {}
    for r in records:
        day = datetime.fromisoformat(r["date"]).date()
        earliest[r["symbol"]] = min(earliest.get(r["symbol"], day), day)
    return evaluate(records, lambda symbol, _day: _series_for(symbol, earliest[symbol]),
                    datetime.now(timezone.utc).date())


@router.delete("/api/longterm/journal/{record_id}")
def delete_record(record_id: str):
    if not journal.delete(record_id):
        raise HTTPException(status_code=404, detail="Ese análisis ya no existe")
    return {"deleted": record_id}
