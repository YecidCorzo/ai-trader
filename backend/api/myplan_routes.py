""""Mi plan": one screen with one answer (PAPER only, never places an order)."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

try:
    from backend.services import bottom_signal as bs
    from backend.services import my_plan as mp
    from backend.services.fed_wind import fed_wind
    from backend.services.price_alerts import send_discord, AlertError
    from backend.services.stock_market_service import (
        StockCandle, StockDataError, fetch_daily_stock_candles, normalize_ticker, search_ticker, _TICKER, fx_pair,
    )
    from backend.services.timeframe_plan import get_timeframe
    from backend.api import stock_routes, alert_routes
except ImportError:
    from services import bottom_signal as bs
    from services import my_plan as mp
    from services.fed_wind import fed_wind
    from services.price_alerts import send_discord, AlertError
    from services.stock_market_service import (
        StockCandle, StockDataError, fetch_daily_stock_candles, normalize_ticker, search_ticker, _TICKER, fx_pair,
    )
    from services.timeframe_plan import get_timeframe
    from api import stock_routes, alert_routes

router = APIRouter()
store = mp.PlanStore()
ALIASES = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "BITCOIN": "BTCUSDT", "ETHEREUM": "ETHUSDT",
           "SOLANA": "SOLUSDT", "BTC-USD": "BTCUSDT", "ETH-USD": "ETHUSDT", "SOL-USD": "SOLUSDT"}
TRADING_CACHE_SECONDS = 3600
WATCH_EVERY_SECONDS = 6 * 3600
ENTRIES_EVERY_SECONDS = 3600
RECORD_CACHE_SECONDS = 24 * 3600
CRYPTO_HISTORY_CANDLES = 3000   # about 8 years of daily candles
STOCK_HISTORY_RANGE = "10y"
_trading_cache: dict = {}
_record_cache: dict = {}
PLAN_DEADLINE_SECONDS = 20      # the page answers by then with whatever has arrived
JOB_LIFE_SECONDS = 600          # a source still silent after this is asked again
_jobs: dict = {}                # slow sources that keep loading in the background for the next visit
_jobs_lock = threading.Lock()
logger = logging.getLogger(__name__)
_entries_watch = {"at": float("-inf")}   # never checked yet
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


def _long_history(symbol: str, is_crypto: bool) -> list:
    """Many years of completed daily candles, only to check how the bottom signal did in the past."""
    if not is_crypto:
        data = fetch_daily_stock_candles(symbol, history_range=STOCK_HISTORY_RANGE)
        if data.get("source") == "Stooq":       # the backup source only has about 2 years: do not cache that
            raise StockDataError("Sin histórico largo ahora mismo.")
        return data["candles"]
    try:
        from backend.services.market_services import MarketService
    except ImportError:
        from services.market_services import MarketService
    rows = MarketService(symbol).get_candles(interval="1d", limit=CRYPTO_HISTORY_CANDLES, closed_only=True)
    return [StockCandle(datetime.fromtimestamp(int(r[0]) / 1000, timezone.utc).replace(tzinfo=None),
                        float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]


def signal_record(symbol: str, is_crypto: bool, candles: list) -> dict:
    """Past results of the bottom signal in this market (cached a day; short history if the long one fails)."""
    hit = _record_cache.get(symbol)
    if hit and time.monotonic() - hit[0] < RECORD_CACHE_SECONDS:
        return hit[1]
    try:
        record = bs.track_record(_long_history(symbol, is_crypto))
    except Exception:       # any data failure: use what is already loaded and try again on the next visit
        return bs.track_record(candles)
    _record_cache[symbol] = (time.monotonic(), record)
    return record


def add_entries(items: list, wind: str | None) -> list:
    """Put everything known about each market into a single entry verdict. A market with too few past
    cases is judged with the cases of the whole list."""
    ready = [i for i in items if i.get("estimate") and i.get("signal")]
    pooled = bs.pooled_record([i["record"] for i in ready])
    for item in ready:
        record = item["record"]
        if record["verdict"] == "pocos" and len(ready) > 1:
            record = pooled
        item["entry"] = bs.decide(item["estimate"], item["signal"], record, wind)
    return items


def market(symbol: str) -> dict:
    """Daily candles of one market and its bottom estimate. Errors become a readable message."""
    try:
        is_crypto, meta, candles = stock_routes._load_candles(symbol, get_timeframe("1d"))
        estimate = mp.bottom_estimate(candles, crypto=is_crypto)
        return {"symbol": symbol, "label": symbol.replace("USDT", "") if is_crypto else symbol,
                "name": meta.get("name"), "currency": meta.get("currency"), "is_crypto": is_crypto,
                "estimate": estimate, "signal": bs.current_signal(candles),
                "record": signal_record(symbol, is_crypto, candles), "error": None}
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


class _Job:
    """One source loading in its own daemon thread, so a hung server never blocks the page or the shutdown."""

    def __init__(self, name, work):
        self.name, self.started, self.done = name, time.monotonic(), threading.Event()
        self.value = self.error = None

        def run():
            try:
                self.value = work()
            except Exception as error:      # reported by gather(), never lost
                self.error = error
            self.seconds = time.monotonic() - self.started
            self.done.set()
        threading.Thread(target=run, name=f"myplan-{name}", daemon=True).start()


def gather(work: dict, deadline: float | None = None) -> tuple:
    """Run every source at the same time. Returns ({name: value}, {name: seconds}, [late names]).
    A late source keeps loading and its answer is used on the next visit instead of asking again."""
    limit = time.monotonic() + (PLAN_DEADLINE_SECONDS if deadline is None else deadline)
    jobs = {}
    with _jobs_lock:
        for name, function in work.items():
            job = _jobs.pop(name, None)
            if job is None or time.monotonic() - job.started > JOB_LIFE_SECONDS:
                job = _Job(name, function)
            jobs[name] = job
    values, seconds, late = {}, {}, []
    for name, job in jobs.items():
        if not job.done.wait(max(0.0, limit - time.monotonic())):
            late.append(name)
            with _jobs_lock:
                _jobs[name] = job
            logger.warning("Mi plan: %s no ha respondido en %.0f s", name, time.monotonic() - job.started)
            continue
        seconds[name] = round(job.seconds, 1)
        if job.error is not None:
            raise job.error
        values[name] = job.value
    return values, seconds, late


def _late_market(symbol: str) -> dict:
    return {"symbol": symbol, "label": symbol.replace("USDT", "") if symbol in mp.CRYPTO else symbol, "name": None,
            "currency": None, "estimate": None,
            "error": "tarda demasiado; sigue cargando. Recarga la página en un minuto."}


@router.get("/api/myplan")
def get_plan():
    settings = store.settings()
    purchases = store.purchases()
    symbols = list(dict.fromkeys(settings["list"] + [p["symbol"] for p in purchases]))
    work = {s: (lambda s=s: market(s)) for s in symbols}
    work["la Fed"], work["BTC y ETH de hoy"] = fed_wind, trading_signals
    values, seconds, late = gather(work)
    markets = {s: values.get(s) or _late_market(s) for s in symbols}
    items = [markets[s] for s in settings["list"]]
    fed = values.get("la Fed") or {"wind": None, "label": "🏦 Viento de la Fed: tarda en responder", "press": [],
                                   "text": "La Fed no ha respondido a tiempo. Recarga la página en un minuto."}
    trading = values.get("BTC y ETH de hoy") or [
        {"symbol": s, "label": s.replace("USDT", ""), "direction": None, "error": "Tarda demasiado. Recarga en un minuto."}
        for s in ("BTCUSDT", "ETHUSDT")]
    add_entries(items, fed.get("wind"))
    pick = mp.pick_for_month(items, settings["monthly"], fed.get("wind"))
    review = mp.portfolio_review(purchases, {s: (m["estimate"] or {}).get("last") for s, m in markets.items()},
                                 {s: m["estimate"] for s, m in markets.items() if m["estimate"]})
    return {
        "settings": settings, "fed": fed, "pick": pick, "items": items, "trading": trading, "portfolio": review,
        "late": [markets[n]["label"] if n in markets else n for n in late], "seconds": seconds,
        "purchases": sorted(purchases, key=lambda p: p["date"], reverse=True),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes": ["Solo PAPER: la página nunca envía órdenes. Las compras las haces tú en tu bróker y aquí las anotas.",
                  "El fondo probable es una estimación con datos de hoy, no una promesa.",
                  "La entrada de suelo es una señal en prueba con velas diarias: usa siempre el stop.",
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


def watch_entries(*, force: bool = False, http_post=None) -> list:
    """Every hour: tell Discord when a market on the list gets an approved bottom entry or a waiting order.
    Each setup is announced once per verdict."""
    if not force and time.monotonic() - _entries_watch["at"] < ENTRIES_EVERY_SECONDS:
        return []
    _entries_watch["at"] = time.monotonic()
    url = alert_routes.store.webhook()
    if not url:
        return []
    sent_path = store.data_dir / "entry_watch.json"
    try:
        sent = json.loads(sent_path.read_text(encoding="utf-8"))
        sent = sent if isinstance(sent, list) else []
    except (FileNotFoundError, ValueError, OSError):
        sent = []
    wind = fed_wind().get("wind")
    out = []
    for item in add_entries([market(s) for s in store.settings()["list"]], wind):
        symbol = item["symbol"]
        entry = item.get("entry")
        if not entry or entry["verdict"] not in ("entrar", "orden"):
            continue
        key = f"{symbol}:{entry['signal']['low_date']}:{entry['verdict']}"
        if key in sent:
            continue
        try:
            send_discord(url, f"**AI Trader · {item['label']}**\n{entry['label']}\n{entry['text']}\n"
                              f"{entry['record']['text']}\n_Solo PAPER: ninguna orden enviada._", http_post=http_post)
        except AlertError:
            continue
        sent.append(key)
        out.append(key)
    if out:
        store.data_dir.mkdir(parents=True, exist_ok=True)
        sent_path.write_text(json.dumps(sent[-200:]), encoding="utf-8")
    return out


alert_routes.worker.extra_checks.append(watch_portfolio)
alert_routes.worker.extra_checks.append(watch_entries)
