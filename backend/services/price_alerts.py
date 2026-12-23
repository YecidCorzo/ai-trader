"""Price alerts sent to the person's own Discord channel (PAPER only, never places an order).

The person creates an alert from the prices of a ticket (entry, SL, TP1-TP3) or by hand. While the
local server runs, a background thread checks the last closed 5-minute candle about once a minute and,
when the price crosses the level, posts one message to a Discord webhook. Each alert rings once.

Alerts and the webhook address live in the local ``data/`` folder, which git ignores. The webhook
address is a secret: it is never returned in full by the API and never written to logs.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

WEBHOOK_PATTERN = re.compile(
    r"^https://(?:(?:ptb|canary)\.)?(?:discord|discordapp)\.com/api/webhooks/\d{5,30}/[A-Za-z0-9_\-]{20,120}$")
CONDITIONS = ("above", "below")
MAX_ACTIVE = 50
MAX_LABEL = 40
MAX_NOTE = 140
REQUEST_TIMEOUT = 10


class AlertError(ValueError):
    """Error with a Spanish message that is safe to show to the person."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def default_data_dir() -> Path:
    configured = os.environ.get("AI_TRADER_DATA_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "data"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _price_text(value: float) -> str:
    digits = 2 if abs(value) >= 20 else 4 if abs(value) >= 1 else 6
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def mask_webhook(url: str | None) -> str | None:
    if not url:
        return None
    return url.rsplit("/", 1)[0][:48] + "/…" + url[-4:]


class AlertStore:
    """Alerts and the Discord webhook, saved as JSON files in the local data folder."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self._lock = threading.Lock()

    @property
    def _alerts_file(self) -> Path:
        return self.data_dir / "price_alerts.json"

    @property
    def _discord_file(self) -> Path:
        return self.data_dir / "discord_webhook.json"

    def _read(self, path: Path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            logger.warning("Archivo de alertas ilegible: %s", path.name)
            return default

    def _write(self, path: Path, value) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    # ----- webhook -----
    def webhook(self) -> str | None:
        env = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        if env:
            return env if WEBHOOK_PATTERN.match(env) else None
        saved = self._read(self._discord_file, {}).get("url")
        return saved if isinstance(saved, str) and WEBHOOK_PATTERN.match(saved) else None

    def save_webhook(self, url: str) -> None:
        url = (url or "").strip()
        if not WEBHOOK_PATTERN.match(url):
            raise AlertError("Eso no parece un webhook de Discord. Debe empezar por "
                             "https://discord.com/api/webhooks/…")
        with self._lock:
            self._write(self._discord_file, {"url": url, "saved_at": _now()})

    def delete_webhook(self) -> None:
        with self._lock:
            try:
                self._discord_file.unlink()
            except FileNotFoundError:
                pass

    # ----- alerts -----
    def list(self) -> list:
        alerts = self._read(self._alerts_file, [])
        return alerts if isinstance(alerts, list) else []

    def add(self, *, symbol: str, condition: str, price: float, label: str = "", note: str = "",
            name: str = "", currency: str = "") -> dict:
        if condition not in CONDITIONS:
            raise AlertError("La condición debe ser «sube a» (above) o «baja a» (below)")
        if not (isinstance(price, (int, float)) and 0 < price < 1e9):
            raise AlertError("El precio de la alerta debe ser mayor que 0")
        alert = {
            "id": uuid.uuid4().hex[:12], "symbol": symbol, "name": (name or symbol)[:80],
            "currency": (currency or "")[:8], "condition": condition, "price": float(price),
            "label": (label or "").strip()[:MAX_LABEL], "note": (note or "").strip()[:MAX_NOTE],
            "status": "active", "created_at": _now(), "triggered_at": None, "triggered_price": None,
        }
        with self._lock:
            alerts = self.list()
            if sum(1 for a in alerts if a.get("status") == "active") >= MAX_ACTIVE:
                raise AlertError(f"Máximo {MAX_ACTIVE} alertas activas. Borra alguna antes de crear más.")
            alerts.append(alert)
            self._write(self._alerts_file, alerts)
        return alert

    def delete(self, alert_id: str) -> bool:
        with self._lock:
            alerts = self.list()
            kept = [a for a in alerts if a.get("id") != alert_id]
            if len(kept) == len(alerts):
                return False
            self._write(self._alerts_file, kept)
            return True

    def mark_triggered(self, alert_id: str, price: float) -> None:
        with self._lock:
            alerts = self.list()
            for alert in alerts:
                if alert.get("id") == alert_id and alert.get("status") == "active":
                    alert.update(status="triggered", triggered_at=_now(), triggered_price=price)
            self._write(self._alerts_file, alerts)


def crossed(alert: dict, price: float) -> bool:
    return price >= alert["price"] if alert["condition"] == "above" else price <= alert["price"]


def alert_message(alert: dict, price: float) -> str:
    verb = "subió a" if alert["condition"] == "above" else "bajó a"
    sign = "≥" if alert["condition"] == "above" else "≤"
    cur = f" {alert['currency']}" if alert.get("currency") else ""
    what = f" · {alert['label']}" if alert.get("label") else ""
    lines = [f"🔔 **AI Trader · {alert['symbol']}**{what}",
             f"{alert.get('name') or alert['symbol']} {verb} **{_price_text(price)}{cur}** "
             f"(tu alerta: {sign} {_price_text(alert['price'])}{cur}).",
             ]
    if alert.get("note"):
        lines.append(f"Nota: {alert['note']}")
    lines.append("_Precio de la última vela de 5 minutos cerrada. Solo PAPER: no se ha enviado ninguna orden._")
    return "\n".join(lines)


def send_discord(url: str, content: str, *, http_post=None) -> None:
    if not url or not WEBHOOK_PATTERN.match(url):
        raise AlertError("Discord no está configurado: pega la dirección del webhook en la página.", 409)
    if http_post is None:
        import requests
        http_post = requests.post
    try:
        response = http_post(url, json={"content": content[:1900], "allowed_mentions": {"parse": []}},
                             timeout=REQUEST_TIMEOUT)
    except Exception as error:  # network failure; the URL is a secret, so it is never in the message
        raise AlertError(f"No se pudo enviar a Discord: {type(error).__name__}", 502) from None
    if response.status_code not in (200, 204):
        raise AlertError(f"Discord respondió {response.status_code}. Revisa el webhook.", 502)


def check_alerts(store: AlertStore, get_price, *, http_post=None) -> list:
    """Check every active alert once. Returns the alerts that rang. Never raises for one bad symbol."""
    url = store.webhook()
    active = [a for a in store.list() if a.get("status") == "active"]
    if not url or not active:
        return []
    prices, rang = {}, []
    for alert in active:
        symbol = alert["symbol"]
        if symbol not in prices:
            try:
                prices[symbol] = float(get_price(symbol))
            except Exception as error:
                logger.warning("Alerta sin precio para %s: %s", symbol, type(error).__name__)
                prices[symbol] = None
        price = prices[symbol]
        if price is None or not crossed(alert, price):
            continue
        try:
            send_discord(url, alert_message(alert, price), http_post=http_post)
        except AlertError as error:
            logger.warning("Alerta %s no enviada: %s", alert["id"], error)
            continue   # it stays active and is tried again on the next check
        store.mark_triggered(alert["id"], price)
        rang.append({**alert, "triggered_price": price})
    return rang


class AlertWorker:
    """Background thread that checks the alerts while the local server runs."""

    def __init__(self, store: AlertStore, get_price, interval: float = 60.0):
        self.store, self.get_price, self.interval = store, get_price, max(30.0, interval)
        self._stop = threading.Event()
        self._thread = None
        self.last_check = None
        self.extra_checks = []     # other periodic checks (e.g. the portfolio watcher), each guarded

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="price-alerts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                check_alerts(self.store, self.get_price)
            except Exception as error:   # the loop must never die
                logger.warning("Revisión de alertas fallida: %s", type(error).__name__)
            for extra in list(self.extra_checks):
                try:
                    extra()
                except Exception as error:
                    logger.warning("Revisión adicional fallida: %s", type(error).__name__)
            self.last_check = time.time()
            self._stop.wait(self.interval)
