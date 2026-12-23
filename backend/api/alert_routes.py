"""Discord price alerts for the Trading Faro page (PAPER only, never places an order)."""
from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

try:
    from backend.services.price_alerts import AlertError, AlertStore, AlertWorker, mask_webhook, send_discord
    from backend.services.stock_market_service import StockDataError, normalize_ticker
    from backend.services.timeframe_plan import CRYPTO, get_timeframe
    from backend.api import stock_routes
except ImportError:
    from services.price_alerts import AlertError, AlertStore, AlertWorker, mask_webhook, send_discord
    from services.stock_market_service import StockDataError, normalize_ticker
    from services.timeframe_plan import CRYPTO, get_timeframe
    from api import stock_routes

router = APIRouter()
store = AlertStore()
CHECK_SECONDS = float(os.environ.get("ALERT_CHECK_SECONDS", "60") or 60)


def last_price(symbol: str) -> float:
    """Close of the last completed 5-minute candle (Binance for crypto, Yahoo for stocks and currencies)."""
    _, _, candles = stock_routes._load_candles(symbol, get_timeframe("5m"))
    if not candles:
        raise StockDataError("Sin velas recientes")
    return candles[-1].close


worker = AlertWorker(store, last_price, interval=CHECK_SECONDS)


def _symbol(raw: str) -> str:
    upper = (raw or "").strip().upper()
    if upper in CRYPTO:
        return upper
    try:
        return normalize_ticker(upper)[0]
    except StockDataError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


class AlertIn(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=40)
    condition: str = Field(..., pattern="^(above|below)$")
    price: float = Field(..., gt=0, lt=1e9)
    label: str = Field("", max_length=40)
    note: str = Field("", max_length=140)
    name: str = Field("", max_length=80)
    currency: str = Field("", max_length=8)


class WebhookIn(BaseModel):
    url: str = Field(..., min_length=10, max_length=300)


def _error(error: AlertError):
    return HTTPException(status_code=error.status_code, detail=str(error))


@router.get("/api/alerts")
def list_alerts():
    url = store.webhook()
    return {
        "alerts": sorted(store.list(), key=lambda a: a.get("created_at") or "", reverse=True),
        "discord_configured": url is not None,
        "discord_webhook": mask_webhook(url),
        "check_seconds": worker.interval,
        "note": "Las alertas solo se revisan mientras el servidor de AI Trader está encendido en tu computadora.",
    }


@router.post("/api/alerts", status_code=201)
def create_alert(body: AlertIn):
    symbol = _symbol(body.symbol)
    try:
        return store.add(symbol=symbol, condition=body.condition, price=body.price, label=body.label,
                         note=body.note, name=body.name, currency=body.currency)
    except AlertError as error:
        raise _error(error) from None


@router.put("/api/alerts/discord")
def save_webhook(body: WebhookIn):
    try:
        store.save_webhook(body.url)
    except AlertError as error:
        raise _error(error) from None
    return {"discord_configured": True, "discord_webhook": mask_webhook(store.webhook())}


@router.delete("/api/alerts/discord")
def delete_webhook():
    store.delete_webhook()
    return {"discord_configured": store.webhook() is not None}


@router.post("/api/alerts/discord/test")
def test_webhook():
    try:
        send_discord(store.webhook(), "✅ **AI Trader** conectado. Aquí te llegarán tus alertas de precio "
                                      "(solo PAPER: nunca se envía ninguna orden).")
    except AlertError as error:
        raise _error(error) from None
    return {"sent": True}


# Declared last so that /api/alerts/discord is never taken for an alert id.
@router.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: str):
    if not store.delete(alert_id):
        raise HTTPException(status_code=404, detail="Esa alerta ya no existe")
    return {"deleted": alert_id}
