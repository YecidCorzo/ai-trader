""""Viento de la Fed": is the US central bank pushing markets up (cheaper money, more liquidity) or down?

Official, free data only:
  * FRED (Federal Reserve Bank of St. Louis): the Fed's balance sheet (WALCL, weekly) and the upper
    limit of its target rate (DFEDTARU, daily), as plain CSV files, no key needed.
  * The Fed's own monetary-policy press releases (federalreserve.gov RSS feed).
Read-only. A source that fails is reported as missing; nothing is estimated.
"""
from __future__ import annotations

import csv
import io
import time
from datetime import date, timedelta
from xml.etree import ElementTree

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
PRESS_RSS = "https://www.federalreserve.gov/feeds/press_monetary.xml"
HEADERS = {"User-Agent": "Mozilla/5.0 (AI Trader PAPER)"}
REQUEST_TIMEOUT = 15
MAX_BYTES = 2_000_000
CACHE_SECONDS = 6 * 3600
_cache: dict = {}


class FedDataError(ValueError):
    pass


def _get(url, http_get):
    try:
        response = http_get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    except Exception as error:
        raise FedDataError(f"No disponible: {type(error).__name__}") from None
    if response.status_code != 200:
        raise FedDataError(f"Respondió {response.status_code}")
    text = response.text
    if len(text) > MAX_BYTES:
        raise FedDataError("Respuesta demasiado grande")
    return text


def parse_fred_csv(text: str) -> list:
    """[(date, value)] from a FRED CSV (header DATE or observation_date); '.' means no value that day."""
    rows = []
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or len(header) < 2:
        raise FedDataError("CSV de FRED no válido")
    for row in reader:
        if len(row) < 2 or row[1].strip() in ("", "."):
            continue
        try:
            rows.append((date.fromisoformat(row[0].strip()), float(row[1])))
        except ValueError:
            continue
    if not rows:
        raise FedDataError("FRED no envió datos")
    return rows


def parse_press_rss(text: str, limit: int = 4) -> list:
    """Latest monetary-policy press releases. Feeds with DTD or entity declarations are refused."""
    head = text[:2000].upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in head:
        raise FedDataError("Feed con declaraciones no permitidas")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        raise FedDataError("Feed de la Fed no válido") from None
    items = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if not title or not link.startswith("https://www.federalreserve.gov/"):
            continue
        items.append({"title": title[:200], "link": link, "date": (item.findtext("pubDate") or "").strip()[:16]})
        if len(items) >= limit:
            break
    return items


def _value_on_or_before(series, day):
    best = None
    for d, v in series:
        if d <= day:
            best = v
        else:
            break
    return best


def _pct(a, b):
    return round((a / b - 1) * 100, 2)


def _es(value, digits=2):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def wind_from(balance: list | None, rate: list | None, press: list | None = None) -> dict:
    """Score: rate cut in the last 90 days +1, hike -1; balance sheet +1% or more in 13 weeks +1, -1% or less -1."""
    parts, score, known = [], 0, 0
    last_move = None
    if rate:
        known += 1
        today_day, now = rate[-1]
        before = _value_on_or_before(rate, today_day - timedelta(days=90))
        for (d0, v0), (d1, v1) in zip(rate, rate[1:]):
            if v1 != v0:
                last_move = {"date": d1.isoformat(), "change": round(v1 - v0, 2), "to": v1}
        if before is not None and now < before:
            score += 1
            parts.append(f"bajó los tipos en los últimos 3 meses (ahora {_es(now)}% máx.)")
        elif before is not None and now > before:
            score -= 1
            parts.append(f"subió los tipos en los últimos 3 meses (ahora {_es(now)}% máx.)")
        else:
            parts.append(f"no ha cambiado los tipos en 3 meses ({_es(now)}% máx.)")
    balance_change = None
    if balance:
        known += 1
        last_day, last = balance[-1]
        before = _value_on_or_before(balance, last_day - timedelta(weeks=13))
        if before:
            balance_change = _pct(last, before)
            size = f"{_es(last / 1e6, 2)} billones de USD"
            if balance_change >= 1:
                score += 1
                parts.append(f"está inyectando dinero: su balance creció un {_es(balance_change, 1)}% en 13 semanas ({size})")
            elif balance_change <= -1:
                score -= 1
                parts.append(f"está retirando dinero: su balance bajó un {_es(abs(balance_change), 1)}% en 13 semanas ({size})")
            else:
                parts.append(f"su balance está casi plano ({_es(balance_change, 1)}% en 13 semanas, {size})")
    if not known:
        return {"wind": None, "label": "🏦 Viento de la Fed: sin dato", "score": None,
                "text": "No se pudieron leer los datos oficiales de la Fed ahora mismo.", "press": press or []}
    wind = "a favor" if score >= 1 else "en contra" if score <= -1 else "neutral"
    icon = {"a favor": "🟢", "en contra": "🔴", "neutral": "🟡"}[wind]
    meaning = {
        "a favor": "Dinero más barato o más liquidez: suele empujar la bolsa y las cripto hacia arriba con el tiempo.",
        "en contra": "Dinero más caro o menos liquidez: suele frenar la bolsa y las cripto, sobre todo las de más riesgo.",
        "neutral": "Señales mezcladas: la Fed no empuja claramente hacia ningún lado.",
    }[wind]
    return {
        "wind": wind, "score": score, "label": f"🏦 Viento de la Fed: {icon} {wind}",
        "text": "La Fed " + "; ".join(parts) + ". " + meaning,
        "last_rate_move": last_move, "balance_change_13w_pct": balance_change,
        "rate_upper": rate[-1][1] if rate else None, "rate_date": rate[-1][0].isoformat() if rate else None,
        "balance_date": balance[-1][0].isoformat() if balance else None,
        "press": press or [],
        "note": "Que la Fed inyecte dinero no garantiza subidas inmediatas: en 2008 la bolsa siguió cayendo meses después.",
        "sources": ["FRED (Fed de St. Louis): WALCL y DFEDTARU", "federalreserve.gov: comunicados de política monetaria"],
    }


def fed_wind(*, http_get=None) -> dict:
    hit = _cache.get("wind")
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    if http_get is None:
        import requests
        http_get = requests.get
    def series(name):
        try:
            return parse_fred_csv(_get(FRED_CSV.format(series=name), http_get))
        except FedDataError:
            return None
    try:
        press = parse_press_rss(_get(PRESS_RSS, http_get))
    except FedDataError:
        press = []
    result = wind_from(series("WALCL"), series("DFEDTARU"), press)
    if result["wind"] is not None:     # failures are not cached, so the next visit tries again
        _cache["wind"] = (time.monotonic(), result)
    return result
