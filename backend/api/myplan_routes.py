""""Mi plan": one screen with one answer (PAPER only, never places an order)."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

try:
    from backend.services import my_plan as mp
    from backend.services.fed_wind import fed_wind
    from backend.services.price_alerts import send_discord, AlertError
    from backend.services.stock_market_service import StockDataError, normalize_ticker, search_ticker, _TICKER, fx_pair
    from backend.services.timeframe_plan import get_timeframe
    from backend.api import stock_routes, alert_routes
except ImportError:
    from services import my_plan as mp
    from services.fed_wind import fed_wind
    from services.price_alerts import send_discord, AlertError
    from services.stock_market_service import StockDataError, normalize_ticker, search_ticker, _TICKER, fx_pair
    from services.timeframe_plan import get_timeframe
    from api import stock_routes, alert_routes

router = APIRouter()
store = mp.PlanStore()
ALIASES = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "BITCOIN": "BTCUSDT", "ETHEREUM": "ETHUSDT",
           "SOLANA": "SOLUSDT", "BTC-USD": "BTCUSDT", "ETH-USD": "ETHUSDT", "SOL-USD": "SOLUSDT"}
TRADING_CACHE_SECONDS = 3600
WATCH_EVERY_SECONDS = 6 * 3600
_trading_cache: dict = {}
_watch = {"at": 0.0}


def resolve(raw: str) -> str:
    key = (raw or "").strip().upper()
    key = ALIASES.get(key, key)
    if key in mp.CRYPTO:
        return key
    if fx_pair(key) or _TICKER.match(key):
        try:
            return normalize_ticker(key)[0]
        except StockDataError:
            pass
    import requests
    try:
        return search_ticker(raw, http_get=requests.get)["ticker"]
    except StockDataError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from None


def market(symbol: str) -> dict:
    """Daily candles of one market and its bottom estimate. Errors become a readable message."""
    try:
        is_crypto, meta, candles = stock_routes._load_candles(symbol, get_timeframe("1d"))
        estimate = mp.bottom_estimate(candles, crypto=is_crypto)
        return {"symbol": symbol, "label": symbol.replace("USDT", "") if is_crypto else symbol,
                "name": meta.get("name"), "currency": meta.get("currency"), "is_crypto": is_crypto,
                "estimate": estimate, "error": None}
    except (StockDataError, ValueError) as error:
        return {"symbol": symbol, "label": symbol, "name": None, "currency": None, "estimate": None, "error": str(error)}


def trading_signals() -> list:
    """Today's direction of the validated daily trend strategy for BTC and ETH (cached one hour)."""
    hit = _trading_cache.get("signals")
    if hit and time.monotonic() - hit[0] < TRADING_CACHE_SECONDS:
        return hit[1]
    try:
        from backend.services.trend_signal_history import fetch_perp_daily_candles, signal_history
    except ImportError:
        from services.trend_signal_history import fetch_perp_daily_candles, signal_history
    out = []
    for symbol in ("BTCUSDT", "ETHUSDT"):
        try:
            current = signal_history(fetch_perp_daily_candles(symbol), symbol)["current"]
            out.append({"symbol": symbol, "label": symbol.replace("USDT", ""), "direction": current["direction"],
                        "new_today": current["new_entry_today"], "exit_level": float(current["exit_level"]),
                        "exit_rule": current["exit_rule"], "error": None})
        except Exception as error:
            out.append({"symbol": symbol, "label": symbol.replace("USDT", ""), "direction": None,
                        "error": f"Sin datos ahora mismo ({type(error).__name__})"})
    _trading_cache["signals"] = (time.monotonic(), out)
    return out


@router.get("/api/myplan")
def get_plan():
    settings = store.settings()
    purchases = store.purchases()
    symbols = list(dict.fromkeys(settings["list"] + [p["symbol"] for p in purchases]))
    markets = {s: market(s) for s in symbols}
    items = [markets[s] for s in settings["list"]]
    fed = fed_wind()
    pick = mp.pick_for_month(items, settings["monthly"], fed.get("wind"))
    review = mp.portfolio_review(purchases, {s: (m["estimate"] or {}).get("last") for s, m in markets.items()},
                                 {s: m["estimate"] for s, m in markets.items() if m["estimate"]})
    return {
        "settings": settings, "fed": fed, "pick": pick, "items": items, "trading": trading_signals(), "portfolio": review,
        "purchases": sorted(purchases, key=lambda p: p["date"], reverse=True),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes": ["Solo PAPER: la página nunca envía órdenes. Las compras las haces tú en tu bróker y aquí las anotas.",
                  "El fondo probable es una estimación con datos de hoy, no una promesa.",
                  "El trading corto (LONG/SHORT) usa la estrategia de tendencia validada de BTC y ETH. Con poco dinero, "
                  "las comisiones pesan mucho y un SHORT real necesita productos con apalancamiento: más riesgo."],
        "mode": "paper", "live_trading_authorized": False,
    }


class SettingsIn(BaseModel):
    markets: list[str] | None = Field(None, max_length=20)
    monthly: float | None = Field(None, gt=0, le=1e7)


@router.put("/api/myplan/settings")
def put_settings(body: SettingsIn):
    items = [resolve(s) for s in body.markets] if body.markets is not None else None
    return store.save_settings(items=items, monthly=body.monthly)


class PurchaseIn(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=40)
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    amount: float = Field(..., gt=0, le=1e9)
    price: float = Field(..., gt=0, le=1e9)
    note: str = Field("", max_length=140)


@router.post("/api/myplan/portfolio", status_code=201)
def add_purchase(body: PurchaseIn):
    try:
        day = mp.valid_day(body.date)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return store.add_purchase(symbol=resolve(body.symbol), day=day, amount=body.amount, price=body.price,
                              note=body.note)


@router.delete("/api/myplan/portfolio/{purchase_id}")
def delete_purchase(purchase_id: str):
    if not store.delete_purchase(purchase_id):
        raise HTTPException(status_code=404, detail="Esa compra ya no existe")
    return {"deleted": purchase_id}


# ---------- the AI keeps an eye on the portfolio and writes to Discord ----------

def watch_portfolio(*, force: bool = False, http_post=None) -> list:
    """Every 6 hours: tell Discord when a holding breaks below its estimated bottom or becomes cheap.
    Each message is sent at most once per market, kind and day."""
    if not force and time.monotonic() - _watch["at"] < WATCH_EVERY_SECONDS:
        return []
    _watch["at"] = time.monotonic()
    url = alert_routes.store.webhook()
    purchases = store.purchases()
    if not url or not purchases:
        return []
    symbols = sorted({p["symbol"] for p in purchases})
    markets = {s: market(s) for s in symbols}
    review = mp.portfolio_review(purchases, {s: (m["estimate"] or {}).get("last") for s, m in markets.items()},
                                 {s: m["estimate"] for s, m in markets.items() if m["estimate"]})
    sent_path = store.data_dir / "portfolio_watch.json"
    try:
        sent = json.loads(sent_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        sent = {}
    today = mp.today_iso()
    out = []
    for finding in review["findings"]:
        if finding["level"] not in ("alerta", "oportunidad") or not finding["symbol"]:
            continue
        key = f"{today}:{finding['symbol']}:{finding['level']}"
        if key in sent:
            continue
        try:
            send_discord(url, f"🧭 **AI Trader · tu cartera**\n{finding['text']}\n_Solo PAPER: ninguna orden enviada._",
                         http_post=http_post)
        except AlertError:
            continue
        sent[key] = True
        out.append(finding)
    if out:
        store.data_dir.mkdir(parents=True, exist_ok=True)
        sent_path.write_text(json.dumps({k: v for k, v in sent.items() if k.startswith(today)}), encoding="utf-8")
    return out


alert_routes.worker.extra_checks.append(watch_portfolio)
