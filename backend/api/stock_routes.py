"""Read-only stock plan route for the "Trading Faro" page (PAPER only)."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query

try:
    from backend.services.stock_market_service import (
        FX_PAIRS, StockDataError, _TICKER, fetch_by_ticker_or_name, fx_pair, search_ticker,
    )
    from backend.services.stock_plan import StockPlanError, _wilder_atr, build_stock_plan
    from backend.services.position_review import PositionError, review_position
    from backend.services.market_history import compare_history
    from backend.services.entry_ladder import LadderError, build_ladder
    from backend.services.market_history import market_structure
    from backend.services.timeframe_plan import (
        CRYPTO, binance_candles, get_timeframe, validation_text, yahoo_candles,
    )
except ImportError:
    from services.market_history import market_structure
    from services.timeframe_plan import CRYPTO, binance_candles, get_timeframe, validation_text, yahoo_candles
    from services.entry_ladder import LadderError, build_ladder
    from services.market_history import compare_history
    from services.stock_market_service import (
        FX_PAIRS, StockDataError, _TICKER, fetch_by_ticker_or_name, fx_pair, search_ticker,
    )
    from services.stock_plan import StockPlanError, _wilder_atr, build_stock_plan
    from services.position_review import PositionError, review_position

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
    symbol: str = Query(..., min_length=1, max_length=40),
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
            # Like the ticket: use the text as a ticker; if it is not one ("Bank of America") or no
            # such ticker exists ("Coinbase"), look the company up by name. Crypto pairs never search.
            looks_like_ticker = key in ("BTCUSDT", "ETHUSDT", "SOLUSDT") or fx_pair(key) or _TICKER.match(key)
            try:
                if not looks_like_ticker:
                    raise StockDataError("No es un ticker", 404)
                result = compare_history(key, reference_cache=_reference_cache["series"])
            except StockDataError as error:
                if error.status_code != 404 or key in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
                    raise
                import requests
                found = search_ticker(symbol, http_get=requests.get)
                result = compare_history(found["ticker"], reference_cache=_reference_cache["series"])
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


TF_CACHE_SECONDS = {"5m": 60, "15m": 120, "1h": 300, "4h": 600, "1d": 600, "1w": 3600}
_tf_cache: dict = {}


def _timeframe_candles(key, ttl, load):
    now = time.monotonic()
    hit = _tf_cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    candles = load()
    if len(_tf_cache) >= CACHE_MAX:
        _tf_cache.pop(min(_tf_cache, key=lambda k: _tf_cache[k][0]))
    _tf_cache[key] = (now, candles)
    return candles


def _load_candles(symbol: str, frame):
    """(is_crypto, meta, completed candles) for a stock or BTC/ETH/SOL on one timeframe."""
    import requests
    from datetime import datetime, timezone

    upper = symbol.strip().upper()
    is_crypto = upper in CRYPTO
    ttl = TF_CACHE_SECONDS[frame.code]
    if is_crypto:
        candles = _timeframe_candles((upper, frame.code), ttl, lambda: binance_candles(upper, frame))
        meta = {"ticker": upper, "name": CRYPTO[upper], "region": "CRYPTO", "currency": "USDT",
                "exchange_name": "Binance (datos públicos)", "exchange": "Binance", "market_open": None,
                "source": "Binance", "searched_for": None}
    else:
        meta = _candles(symbol)
        candles = meta["candles"] if frame.code == "1d" else _timeframe_candles(
            (meta["ticker"], frame.code), ttl,
            lambda: yahoo_candles(meta["ticker"], frame, http_get=requests.get, now=datetime.now(timezone.utc)))
    return is_crypto, meta, candles


def _fx_periods_per_year(frame) -> int:
    """The currency market trades around the clock five days a week."""
    return 52 if frame.code == "1w" else frame.crypto_per_year * 5 // 7


def _fx_validation_text(ticker: str, frame) -> str:
    pair = FX_PAIRS[ticker]
    return (f"Regla en prueba: la estrategia de tendencia nunca se probó con divisas ({pair['base']}/{pair['quote']}) "
            f"en {frame.bars}. No le des la misma confianza. Las divisas se mueven poco: el coste del cambio "
            "de tu banco puede comerse la ganancia.")


@router.get("/api/plan")
def get_timeframe_plan(
    symbol: str = Query(..., min_length=1, max_length=40),
    tf: str = Query("1d", min_length=2, max_length=3),
    capital: float = Query(1000.0, gt=0, le=1e9),
    risk_percent: float = Query(1.0, gt=0, le=1.0),
    direction: str | None = Query(None, pattern="^(LONG|SHORT)$"),
):
    """Ticket for a stock or BTC/ETH/SOL on the chosen timeframe (5m to 1 week). Read-only, PAPER only.

    ``direction`` (BTC/ETH on 1d only) takes the decision from the validated trend strategy and
    adds a protective 2-ATR stop, targets and sizing to it.
    """
    try:
        frame = get_timeframe(tf)
        upper = symbol.strip().upper()
        if direction is not None and not (upper in ("BTCUSDT", "ETHUSDT") and frame.code == "1d"):
            raise StockDataError("La dirección validada solo existe para BTC y ETH en 1D", 400)
        is_crypto, meta, candles = _load_candles(symbol, frame)
        is_fx = meta.get("region") == "FX"
        if is_crypto:
            units = ("moneda", "monedas")
        elif is_fx:
            units = FX_PAIRS[meta["ticker"]]["units"]
        else:
            units = ("acción", "acciones")
        if direction:
            rule_text = ("Decisión de tu estrategia de tendencia validada (velas diarias). El stop a 2 ATR "
                         "limita la pérdida; la estrategia además cierra la posición si la tendencia cambia.")
        elif is_fx:
            rule_text = _fx_validation_text(meta["ticker"], frame)
        else:
            rule_text = validation_text(is_crypto, upper, frame)
        plan = build_stock_plan(
            candles, capital=capital, risk=risk_percent / 100, bar_label=frame.bars,
            periods_per_year=(frame.crypto_per_year if is_crypto else
                              _fx_periods_per_year(frame) if is_fx else frame.stock_per_year),
            allow_short=is_crypto, fractional=is_crypto,
            unit_names=units, force_direction=direction, validation_text=rule_text,
            price_digits=(4 if candles[-1].close >= 1 else 6) if is_fx else None)
    except StockDataError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from None
    except StockPlanError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    notes = ["Solo PAPER: no se envía ninguna orden a ningún bróker.",
             f"Temporalidad {frame.label}: {frame.style}"]
    if is_fx:
        pair = FX_PAIRS[meta["ticker"]]
        notes.append(f"COMPRAR significa comprar {pair['units'][1]} ({pair['base']}) pagando con {pair['quote']}. "
                     f"Los precios y el dinero de la ficha están en {pair['quote']}.")
    if frame.minutes < 1440:
        notes.append("Velas en hora UTC." if is_crypto else
                     "Velas en hora de Londres." if is_fx else "Velas en hora local de la bolsa.")
    if meta.get("searched_for"):
        notes.insert(0, f"Buscaste «{meta['searched_for']}»: se usa el ticker {meta['ticker']} ({meta['name']}).")
    last_day = candles[-1].day
    return {
        "ticker": meta["ticker"], "searched_for": meta.get("searched_for"), "name": meta["name"],
        "market": "crypto" if is_crypto else "fx" if is_fx else "stock", "region": meta["region"],
        "exchange": meta.get("exchange_name") or meta.get("exchange"), "currency": meta["currency"],
        "market_open": meta["market_open"], "source": meta["source"],
        "tf": frame.code, "tf_label": frame.label, "tf_style": frame.style, "bars": frame.bars,
        "as_of_close": last_day.isoformat(), "capital": capital,
        **plan,
        "structure": market_structure(candles, lookback=126),
        "notes": notes, "mode": "paper", "live_trading_authorized": False,
    }


def _validated_direction(symbol: str):
    """Current LONG/SHORT of the validated trend strategy (BTC/ETH, daily), or None if unavailable."""
    try:
        try:
            from backend.services.trend_signal_history import fetch_perp_daily_candles, signal_history
        except ImportError:
            from services.trend_signal_history import fetch_perp_daily_candles, signal_history
        return signal_history(fetch_perp_daily_candles(symbol), symbol)["current"]["direction"]
    except Exception:   # the rule of the page is the fallback; the review never fails because of this
        return None


@router.get("/api/position/review")
def get_position_review(
    symbol: str = Query(..., min_length=1, max_length=40),
    tf: str = Query("1h", min_length=2, max_length=3),
    direction: str = Query(..., pattern="^(LONG|SHORT)$"),
    entry: float = Query(..., gt=0, le=1e9),
    stop: float | None = Query(None, gt=0, le=1e9),
    quantity: float | None = Query(None, gt=0, le=1e12),
):
    """What to do with a trade that is already open: keep, protect, secure or close. PAPER only."""
    try:
        frame = get_timeframe(tf)
        upper = symbol.strip().upper()
        is_crypto, meta, candles = _load_candles(symbol, frame)
        if direction == "SHORT" and not is_crypto:
            raise StockDataError("En acciones solo se revisan posiciones LONG", 400)
        plan = build_stock_plan(candles, capital=1000, bar_label=frame.bars, allow_short=is_crypto,
                                fractional=is_crypto,
                                periods_per_year=frame.crypto_per_year if is_crypto else frame.stock_per_year)
        signal, signal_source = plan["decision"], f"regla de Trading Faro en {frame.label} («en prueba»)"
        if upper in ("BTCUSDT", "ETHUSDT") and frame.code == "1d":
            validated = _validated_direction(upper)
            if validated:
                signal, signal_source = validated, "estrategia de tendencia validada (1D)"
        structure = market_structure(candles, lookback=126)
        support = (structure.get("nearest_support") or {}).get("high")
        resistance = (structure.get("nearest_resistance") or {}).get("low")
        review = review_position(direction=direction, entry=entry, stop=stop, quantity=quantity,
                                 last=candles[-1].close, atr=_wilder_atr(candles), signal=signal,
                                 support=support, resistance=resistance)
    except StockDataError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from None
    except (StockPlanError, PositionError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return {
        "ticker": meta["ticker"], "name": meta["name"], "currency": meta["currency"],
        "market": "crypto" if is_crypto else "stock", "tf": frame.code, "tf_label": frame.label,
        "as_of_close": candles[-1].day.isoformat(), "signal_source": signal_source,
        "structure_verdict": structure.get("verdict"),
        **review,
        "notes": ["Solo PAPER: no se envía ninguna orden. Cambia el SL tú mismo en tu exchange si lo decides.",
                  "El precio es el cierre de la última vela completa; en tu exchange puede ser un poco distinto."],
        "live_trading_authorized": False,
    }
