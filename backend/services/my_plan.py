""""Mi plan": one screen with one answer. Where this month's money goes, how cheap each market on the
person's list is right now, today's short-term trades and an analysis of the person's own portfolio.

The probable bottom is estimated from today's market, not copied from past crises:
  * support zones where buyers stepped in on this same market (swing lows of the last two years),
  * the range its current volatility allows over the next three months,
  * signs that a bottom is already forming (oversold, a higher low, back above its 20- and 50-day averages).
It is an estimate with a probability, never a promise. PAPER only: nothing is sent to any broker.
"""
from __future__ import annotations

import json
import math
import os
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

try:
    from backend.indicators.rsi import calculate_rsi_series
    from backend.services.market_history import support_resistance_zones, swing_points
except ImportError:
    from indicators.rsi import calculate_rsi_series
    from services.market_history import support_resistance_zones, swing_points

HORIZON_DAYS = 63            # three months of trading days (crypto: 91 calendar days)
SWING_WINDOW = 8             # a low must be the lowest of 8 candles on each side
DEFAULT_LIST = ["COIN", "BTCUSDT", "ETHUSDT"]
CRYPTO = {"BTCUSDT", "ETHUSDT", "SOLUSDT"}


def _es(value, digits=2):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _price(value):
    return _es(value, 2 if value >= 20 else 4 if value >= 1 else 6)


def _rp(value):
    return round(value, 2 if value >= 20 else 4 if value >= 1 else 6)


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def touch_probability(last: float, level: float, sigma_annual: float, years: float) -> float:
    """Chance that the price touches ``level`` (below today) at least once within ``years``.

    Driftless random-walk estimate (reflection principle): 2 * N(ln(level/last) / (sigma * sqrt(t))).
    """
    if level >= last:
        return 1.0
    if sigma_annual <= 0 or years <= 0:
        return 0.0
    return min(1.0, 2 * _phi(math.log(level / last) / (sigma_annual * math.sqrt(years))))


def bottom_estimate(candles: list, *, crypto: bool = False) -> dict:
    """Probable bottom zone from this market's own recent data, with its probability and the signs so far."""
    if len(candles) < 120:
        raise ValueError("Hacen falta al menos 6 meses de velas diarias")
    closes = [c.close for c in candles]
    last = closes[-1]
    per_year = 365 if crypto else 252
    returns = [math.log(b / a) for a, b in zip(closes[-61:], closes[-60:]) if a > 0 and b > 0]
    mean = sum(returns) / len(returns)
    sigma = math.sqrt(sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)) * math.sqrt(per_year)
    sigma = max(sigma, 0.05)   # never a zero-width range, even after an unusually calm stretch
    years = (91 if crypto else HORIZON_DAYS) / per_year
    band_1 = last * math.exp(-sigma * math.sqrt(years))      # a normal fall for its volatility
    band_2 = last * math.exp(-2 * sigma * math.sqrt(years))  # a strong but still plausible fall

    points = swing_points(candles, window=SWING_WINDOW)
    zones = support_resistance_zones(candles, points, max_zones=12)["zones"]
    supports = [z for z in zones if z["kind"] == "soporte" and z["high"] >= band_2]
    if supports:
        # The support touched most often inside the plausible range; ties go to the closest one.
        zone = max(supports, key=lambda z: (z["touches"], z["high"]))
        low, high = zone["low"], zone["high"]
        why = (f"Ahí los compradores pararon la caída {zone['touches']} veces (la última, {zone['last_touch'][:10]}) "
               "y está dentro de lo que su volatilidad actual permite bajar en 3 meses.")
        source = "soporte"
    else:
        low, high = band_2, band_1
        why = ("No hay un soporte claro por debajo dentro de lo razonable: la zona sale solo de cuánto se mueve "
               "ahora (su volatilidad de los últimos 3 meses).")
        source = "volatilidad"
    inside = last <= high * 1.02
    probability = 1.0 if inside else touch_probability(last, high, sigma, years)

    # Signs that a bottom is already forming.
    rsi = [v for v in calculate_rsi_series(closes)[-20:] if v is not None]
    lows = [p for p in points if p["kind"] == "low"]
    sma20, sma50 = sum(closes[-20:]) / 20, sum(closes[-50:]) / 50
    signs = [
        {"name": "Sobreventa reciente (RSI bajo 30)", "ok": bool(rsi) and min(rsi) < 30},
        {"name": "Mínimo más alto que el anterior", "ok": bool(lows) and lows[-1]["label"] == "HL"},
        {"name": "Por encima de su media de 20 días", "ok": last > sma20},
        {"name": "Por encima de su media de 50 días", "ok": last > sma50},
    ]
    count = sum(s["ok"] for s in signs)
    year_high = max(c.high for c in candles[-(365 if crypto else 252):])
    from_high = (last / year_high - 1) * 100

    if inside or (count >= 3 and from_high <= -25):
        status, label = "barata", "🟢 Barata"
    elif from_high >= -5 and (rsi[-1] if rsi else 50) >= 70:
        status, label = "cara", "🔴 Cara"
    else:
        status, label = "normal", "🟡 Normal"
    if inside:
        headline = f"Está dentro de su zona probable de fondo ({_price(low)}–{_price(high)})."
    else:
        headline = (f"Fondo probable ahora: {_price(low)}–{_price(high)} (un {abs((high / last - 1) * 100):.0f}% por "
                    f"debajo). Probabilidad de que llegue en 3 meses: ~{probability * 100:.0f}%.")
    return {
        "last": _rp(last), "zone": {"low": _rp(low), "high": _rp(high), "source": source}, "why": why,
        "probability_3m": round(probability, 2), "inside": inside,
        "volatility_pct": round(sigma * 100, 1), "band": {"normal": _rp(band_1), "strong": _rp(band_2)},
        "signs": signs, "signs_ok": count, "from_year_high_pct": round(from_high, 1),
        "status": status, "status_label": label, "headline": headline,
        "note": ("Estimación con datos de hoy, no una promesa: el precio puede quedarse más arriba o caer más abajo. "
                 "Cuantas más señales de fondo se cumplen, más probable es que ya se esté formando."),
    }


def pick_for_month(items: list, monthly: float, wind: str | None = None) -> dict | None:
    """Where this month's money goes: the market closest to (or inside) its bottom, with most bottom signs."""
    ok = [i for i in items if i.get("estimate")]
    if not ok:
        return None

    def distance(item):
        e = item["estimate"]
        return 0.0 if e["inside"] else (e["last"] / e["zone"]["high"] - 1) * 100

    def bargain(item):
        # Closeness to its own probable bottom matters most; each bottom sign is worth about 4 points of distance.
        # An approved bottom entry (or its waiting order) is one more reference, worth about two bottom signs (or one).
        entry_bonus = {"entrar": 8, "orden": 4}.get((item.get("entry") or {}).get("verdict"), 0)
        return (item["estimate"]["signs_ok"] * 4 - distance(item) + entry_bonus
                + (10 if item["estimate"]["status"] == "barata" else 0))

    candidates = [i for i in ok if i["estimate"]["status"] != "cara"] or ok   # never the expensive one if avoidable
    # One screen, one answer: an approved entry today goes before a market that is still waiting.
    entries = [i for i in candidates if (i.get("entry") or {}).get("verdict") == "entrar"]
    best = max(entries or candidates, key=bargain)
    e = best["estimate"]
    # With the Fed blowing in favour, two bottom signs are enough to buy now; against it, only inside the zone.
    needed = 2 if wind == "a favor" else 99 if wind == "en contra" else 3
    entry = best.get("entry") or {}
    signal = entry.get("signal") or {}
    if entry.get("verdict") == "entrar":
        how = f"Compra ahora, cerca de {_price(e['last'])}: hay señal de suelo confirmada."
        order = {"type": "mercado", "price": e["last"]}
    elif entry.get("verdict") == "orden":
        how = (f"Pon una orden límite en {_price(signal['entry'])}: es la entrada de la señal de suelo. "
               f"Si a final de mes no se ha ejecutado, compra al precio que tenga: así siempre inviertes tus {_es(monthly)}.")
        order = {"type": "límite", "price": signal["entry"]}
    # A bottom entry that already went by must not be chased, even if the rebound turned on more signs.
    elif e["inside"] or (e["signs_ok"] >= needed and signal.get("state") != "tarde"):
        how = f"Compra ahora, cerca de {_price(e['last'])}."
        if entry:
            how += " Es tu compra mensual a largo plazo, no una entrada de suelo: puede bajar más."
        order = {"type": "mercado", "price": e["last"]}
    else:
        how = (f"Pon una orden límite en {_price(e['zone']['high'])} (el borde de arriba de su zona de fondo). "
               f"Si a final de mes no se ha ejecutado, compra al precio que tenga: así siempre inviertes tus {_es(monthly)}.")
        order = {"type": "límite", "price": e["zone"]["high"]}
    if entry.get("verdict") == "entrar":
        if wind == "en contra":
            how += " La Fed sopla en contra: respeta el stop."
    elif wind == "en contra" and not e["inside"]:
        how += " Con la Fed en contra, mejor no tener prisa."
    elif wind == "a favor" and order["type"] == "mercado" and not e["inside"]:
        how += " La Fed sopla a favor: no hace falta esperar al borde de la zona."
    where = "ya está dentro de su fondo probable" if e["inside"] else f"está a un {distance(best):.0f}% de su fondo probable"
    others = sorted((i for i in ok if i is not best), key=bargain, reverse=True)
    lead = "Es la entrada de suelo aprobada hoy" if entries else "De tu lista, es la mejor ocasión ahora"
    why = (f"{lead}: {where} y cumple {e['signs_ok']} de 4 señales de fondo. "
           + ("Las demás: " + "; ".join(
               f"{o['label']} {o['estimate']['status_label'].split(' ', 1)[1].lower()}, a un {distance(o):.0f}% de su fondo"
               for o in others) + "." if others else ""))
    return {"symbol": best["symbol"], "label": best["label"], "currency": best.get("currency"), "amount": monthly,
            "how": how, "order": order, "why": why, "estimate": e}


# ---------- the person's list and portfolio (local data folder, git-ignored) ----------

def default_data_dir() -> Path:
    configured = os.environ.get("AI_TRADER_DATA_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "data"


class PlanStore:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self._lock = threading.Lock()

    def _read(self, name, default):
        try:
            value = json.loads((self.data_dir / name).read_text(encoding="utf-8"))
            return value if isinstance(value, type(default)) else default
        except (FileNotFoundError, ValueError, OSError):
            return default

    def _write(self, name, value):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / name
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def settings(self) -> dict:
        saved = self._read("my_plan.json", {})
        return {"list": saved.get("list") or list(DEFAULT_LIST), "monthly": saved.get("monthly") or 100.0}

    def save_settings(self, *, items=None, monthly=None) -> dict:
        with self._lock:
            current = self.settings()
            if items is not None:
                current["list"] = list(dict.fromkeys(items))[:20]
            if monthly is not None:
                current["monthly"] = float(monthly)
            self._write("my_plan.json", current)
            return current

    def purchases(self) -> list:
        return self._read("portfolio.json", [])

    def add_purchase(self, *, symbol, day, amount, price, note="") -> dict:
        record = {"id": uuid.uuid4().hex[:12], "symbol": symbol, "date": day, "amount": float(amount),
                  "price": float(price), "units": float(amount) / float(price), "note": (note or "")[:140]}
        with self._lock:
            self._write("portfolio.json", self.purchases() + [record])
        return record

    def delete_purchase(self, purchase_id) -> bool:
        with self._lock:
            records = self.purchases()
            kept = [r for r in records if r.get("id") != purchase_id]
            if len(kept) == len(records):
                return False
            self._write("portfolio.json", kept)
            return True


def portfolio_review(purchases: list, prices: dict, estimates: dict) -> dict:
    """Positions, result and what the AI sees in them: concentration, broken bottoms, signs, overall risk."""
    positions = {}
    for p in purchases:
        pos = positions.setdefault(p["symbol"], {"symbol": p["symbol"], "units": 0.0, "invested": 0.0, "buys": 0,
                                                 "first": p["date"]})
        pos["units"] += p["units"]
        pos["invested"] += p["amount"]
        pos["buys"] += 1
        pos["first"] = min(pos["first"], p["date"])
    total_invested = sum(p["invested"] for p in positions.values())
    total_value = 0.0
    findings = []
    for pos in positions.values():
        price = prices.get(pos["symbol"])
        pos["average"] = _rp(pos["invested"] / pos["units"]) if pos["units"] else None
        pos["price"] = price
        pos["value"] = round(pos["units"] * price, 2) if price else None
        pos["result"] = round(pos["value"] - pos["invested"], 2) if price else None
        pos["result_pct"] = round((pos["value"] / pos["invested"] - 1) * 100, 1) if price and pos["invested"] else None
        total_value += pos["value"] or pos["invested"]
        e = estimates.get(pos["symbol"])
        if e and price:
            if price < e["zone"]["low"]:
                findings.append({"level": "alerta", "symbol": pos["symbol"],
                                 "text": f"{pos['symbol']} ha caído por debajo de su zona de fondo estimada "
                                         f"({_price(e['zone']['low'])}): el fondo puede estar más abajo. "
                                         "Si sigues comprando cada mes, tu precio medio baja; decide si quieres seguir."})
            elif e["status"] == "barata":
                findings.append({"level": "oportunidad", "symbol": pos["symbol"],
                                 "text": f"{pos['symbol']} está barata ahora ({e['signs_ok']} de 4 señales de fondo): "
                                         f"comprar más bajaría tu precio medio ({_price(pos['average'])})."})
            elif e["status"] == "cara":
                findings.append({"level": "info", "symbol": pos["symbol"],
                                 "text": f"{pos['symbol']} está cara ahora: mejor que tu próxima compra vaya a otra."})
    for pos in positions.values():
        pos["weight_pct"] = round((pos["value"] or pos["invested"]) / total_value * 100, 1) if total_value else 0
        if pos["weight_pct"] > 50 and len(positions) > 1:
            findings.append({"level": "aviso", "symbol": pos["symbol"],
                             "text": f"{pos['symbol']} es el {pos['weight_pct']:.0f}% de tu cartera: si cae mucho, "
                                     "arrastra todo. Repartir entre varias reduce el golpe."})
    if len(positions) == 1 and total_invested:
        findings.append({"level": "aviso", "symbol": None,
                         "text": "Toda tu cartera está en una sola inversión. Repartir entre 3 o 4 reduce el golpe si una cae."})
    result = round(total_value - total_invested, 2)
    summary = {"invested": round(total_invested, 2), "value": round(total_value, 2), "result": result,
               "result_pct": round((total_value / total_invested - 1) * 100, 1) if total_invested else None,
               "if_minus_30": round(total_value * 0.7, 2), "if_minus_50": round(total_value * 0.5, 2)}
    if not positions:
        headline = "Todavía no has anotado compras. Anota cada compra real y la IA la vigilará."
    else:
        headline = (f"Has invertido {_es(total_invested)} y ahora vale {_es(total_value)} "
                    f"({'+' if result >= 0 else ''}{_es(result)}). Si todo cayera un 30%, valdría {_es(total_value * 0.7)}.")
    order = {"alerta": 0, "aviso": 1, "oportunidad": 2, "info": 3}
    return {"positions": sorted(positions.values(), key=lambda p: -(p["value"] or 0)), "summary": summary,
            "headline": headline, "findings": sorted(findings, key=lambda f: order[f["level"]])}


def today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def valid_day(value: str) -> str:
    day = date.fromisoformat(value)
    if day > datetime.now(timezone.utc).date():
        raise ValueError("La fecha no puede ser futura")
    return day.isoformat()
