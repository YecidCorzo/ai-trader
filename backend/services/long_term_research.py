"""Long-term research (years, not weeks): trend, history, the most similar past crisis, the company's
own figures and the news, scored with fixed rules into a verdict, an entry and a buy-little-by-little plan.

Read-only and PAPER only. Every number comes from real data (Yahoo Finance prices and headlines,
SEC filings for US companies); a missing figure is reported as missing, never estimated. The rules
are a starting point "en prueba": each research is saved in a journal and checked later against
what the price really did, so the person can see which parts of the analysis work.
"""
from __future__ import annotations

import json
import math
import os
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from backend.services.market_history import (
        OWN_HISTORY_DAYS, compare_history, fetch_weekly_closes, resolve_symbol,
    )
    from backend.services.company_fundamentals import FundamentalsError, company_figures, score_company
    from backend.services.stock_market_service import FX_PAIRS, StockDataError
    from backend.services.entry_ladder import WEIGHTS as LADDER_WEIGHTS, LadderError, build_ladder
except ImportError:
    from services.entry_ladder import WEIGHTS as LADDER_WEIGHTS, LadderError, build_ladder
    from services.market_history import OWN_HISTORY_DAYS, compare_history, fetch_weekly_closes, resolve_symbol
    from services.company_fundamentals import FundamentalsError, company_figures, score_company
    from services.stock_market_service import FX_PAIRS, StockDataError

WEIGHTS = {"tendencia": 1.5, "ciclo": 1.0, "crisis": 1.0, "historia": 1.0, "empresa": 1.5, "noticias": 0.5}
NAMES = {"tendencia": "Tendencia de fondo", "ciclo": "Fase del ciclo", "crisis": "Crisis más parecida",
         "historia": "Su propia historia", "empresa": "La empresa (números oficiales)",
         "noticias": "Noticias recientes"}
VERDICTS = [(62, "ACUMULAR POCO A POCO", "buy"), (45, "VIGILAR: ENTRAR CON POCO", "wait"), (0, "ESPERAR", "no")]
HORIZONS = {"1m": 30, "3m": 91, "6m": 182, "12m": 365}
MIN_SIMILAR_WEEKS = 4
POSITIVE_WORDS = ("beat", "beats", "record", "surge", "soar", "jump", "rally", "upgrade", "raises", "growth",
                  "approval", "approved", "wins", "profit", "bullish", "sube", "récord", "dispara", "mejora",
                  "aprobada", "gana", "crece", "partnership", "launch", "expands")
NEGATIVE_WORDS = ("miss", "misses", "plunge", "fall", "falls", "drop", "drops", "slump", "downgrade", "cut",
                  "cuts", "lawsuit", "sued", "probe", "investigation", "loss", "losses", "bearish", "hack",
                  "fraud", "layoffs", "baja", "cae", "desplome", "demanda", "pérdidas", "recorta", "warning")


# ---------- pure helpers ----------

def _pct(value, base):
    return round((value / base - 1) * 100, 1)


def _sma(values, n):
    return sum(values[-n:]) / n


def _es(value, digits=2):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _price(value):
    return _es(value, 2 if value >= 20 else 4 if value >= 1 else 6)


def _close_on_or_before(series, day):
    best = None
    for d, close in series:
        if d <= day:
            best = close
        else:
            break
    return best


def trend_view(series) -> dict:
    """Long trend from weekly closes: the 52-week and the long average (up to 200 weeks) and their slope."""
    closes = [c for _, c in series]
    if len(closes) < 66:
        return {"score": None, "text": "Hace falta al menos poco más de un año de precios semanales."}
    last = closes[-1]
    long_n = 200 if len(closes) > 200 else (104 if len(closes) > 104 else 52)
    sma_long, sma52 = _sma(closes, long_n), _sma(closes, 52)
    sma52_before = _sma(closes[:-13], 52)
    rising = sma52 > sma52_before
    years = {"cagr_3y": 156, "cagr_5y": 260}
    growth = {}
    for key, weeks in years.items():
        if len(closes) > weeks and closes[-weeks - 1] > 0:
            growth[key] = round(((last / closes[-weeks - 1]) ** (52 / weeks) - 1) * 100, 1)
        else:
            growth[key] = None
    returns = [math.log(b / a) for a, b in zip(closes[-157:], closes[-156:]) if a > 0 and b > 0]
    vol = None
    if len(returns) > 10:
        mean = sum(returns) / len(returns)
        vol = round(math.sqrt(sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)) * math.sqrt(52) * 100, 1)
    label = f"media de {long_n} semanas"
    if last > sma_long and rising:
        score, text = 2, f"Está por encima de su {label} y su media de un año sube: la tendencia de fondo es alcista."
    elif last > sma_long:
        score, text = 1, f"Está por encima de su {label}, pero su media de un año se ha aplanado o baja."
    elif rising:
        score, text = 0, f"Está por debajo de su {label}, aunque su media de un año empieza a subir: podría estar girando."
    elif last >= sma_long * 0.7:
        score, text = -1, f"Está por debajo de su {label} y su media de un año baja: la tendencia de fondo es bajista."
    else:
        score, text = -2, (f"Está muy por debajo de su {label} (un {abs(_pct(last, sma_long)):.0f}% menos) "
                           "y su media de un año baja: tendencia de fondo claramente bajista.")
    return {"score": score, "text": text, "last": last, "sma52": sma52, "sma_long": sma_long,
            "sma_long_weeks": long_n, "sma52_rising": rising, **growth, "volatility_pct": vol}


def phase_view(phase) -> dict:
    if not phase:
        return {"score": None, "text": "Sin dato: falta al menos un año de precios diarios."}
    score = {"Alcista": 2, "Recuperación": 1, "Posible suelo": 0, "Caída": -2}.get(phase["phase"], 0)
    return {"score": score, "text": f"{phase['phase']}: {phase['text']} {phase['next_step']}", "phase": phase["phase"]}


def crisis_similarity(current: dict, episodes: list) -> dict:
    """Rank past crises by how closely their fall, week by week, matches today's fall."""
    weeks = current.get("weeks_since_peak") or 0
    if current.get("drawdown_pct", 0) > -10 or weeks < MIN_SIMILAR_WEEKS:
        return {"score": 0, "ranking": [], "text": "No hay una caída importante ahora mismo (menos del 10% desde su "
                                                    "máximo de 3 años): no tiene sentido compararla con crisis."}
    today = {p["w"]: p["pct"] for p in current["path"]}
    ranking = []
    for episode in episodes:
        path = {p["w"]: p["pct"] for p in episode.get("path") or []}
        overlap = [w for w in range(0, weeks + 1) if w in path and w in today]
        if len(overlap) < MIN_SIMILAR_WEEKS:
            continue
        rmse = math.sqrt(sum((today[w] - path[w]) ** 2 for w in overlap) / len(overlap))
        at_now = path[max(overlap)]
        bottom = episode["max_drawdown_pct"]
        ranking.append({
            "id": episode["id"], "name": episode["name"], "measure": episode["measure"], "story": episode.get("story"),
            "similarity_pct": max(0, round(100 - 2 * rmse)), "rmse": round(rmse, 1),
            "weeks_compared": len(overlap), "pct_at_same_week": at_now,
            "bottom_pct": bottom, "weeks_to_bottom": episode["weeks_to_bottom"],
            "weeks_to_recover": episode["weeks_to_recover"],
            "fall_left_pct": round(min(0.0, bottom - at_now), 1),
            "bottom_already_passed": episode["weeks_to_bottom"] <= weeks,
            "path": episode.get("path"),
        })
    ranking.sort(key=lambda r: r["rmse"])
    if not ranking:
        return {"score": None, "ranking": [], "text": "Sin dato: no se pudieron cargar las crisis pasadas."}
    best = ranking[0]
    recover = (f"recuperó su máximo en {best['weeks_to_recover']} semanas" if best["weeks_to_recover"] is not None
               else "no recuperó su máximo en los 5 años siguientes")
    head = (f"Se parece más a «{best['name']}» (parecido {best['similarity_pct']}%, comparando {best['weeks_compared']} "
            f"semanas). Hoy cae un {abs(current['drawdown_pct']):.0f}%; aquella caída iba por un "
            f"{abs(best['pct_at_same_week']):.0f}% a estas alturas, tocó fondo en un {abs(best['bottom_pct']):.0f}% "
            f"y {recover}.")
    if best["bottom_already_passed"]:
        score, tail = 1, " En esa crisis, a estas alturas ya había pasado lo peor."
    elif best["fall_left_pct"] <= -15:
        score, tail = -1, f" Si se repitiera, aún quedaría una caída de un {abs(best['fall_left_pct']):.0f}% más."
    else:
        score, tail = 0, " En esa crisis quedaba poca caída a estas alturas."
    return {"score": score, "ranking": ranking, "text": head + tail + " El pasado no garantiza que se repita."}


def history_view(current: dict, episodes: list) -> dict:
    drawdown = current.get("drawdown_pct", 0)
    own = next((e for e in episodes if e["id"] == "propia"), None)
    if drawdown > -10:
        return {"score": 0, "text": f"Está cerca de su máximo de 3 años (un {abs(drawdown):.0f}% por debajo): "
                                    "no hay descuento, pero tampoco una caída que preocupe."}
    base = f"Está un {abs(drawdown):.0f}% por debajo de su máximo de 3 años. "
    if not own:
        return {"score": 0, "text": base + "No tuvo antes otra caída de más del 30% con la que comparar."}
    if own["weeks_to_recover"] is not None:
        return {"score": 1, "text": base + (f"Su peor caída anterior ({abs(own['max_drawdown_pct']):.0f}%, desde "
                                            f"{own['peak_date'][:7]}) la recuperó en {own['weeks_to_recover']} semanas.")}
    return {"score": -1, "text": base + (f"Su peor caída anterior ({abs(own['max_drawdown_pct']):.0f}%, desde "
                                         f"{own['peak_date'][:7]}) no llegó a recuperarse del todo.")}


def news_view(news: list) -> dict:
    if not news:
        return {"score": None, "text": "Sin noticias recientes.", "positive": 0, "negative": 0}
    pos = neg = 0
    for item in news:
        words = set(item["title"].lower().replace(",", " ").replace(".", " ").replace(":", " ").split())
        pos += any(w in words for w in POSITIVE_WORDS)
        neg += any(w in words for w in NEGATIVE_WORDS)
    net = pos - neg
    score = 1 if net >= 2 else -1 if net <= -2 else 0
    tone = "más buenas que malas" if score > 0 else "más malas que buenas" if score < 0 else "mezcladas o neutras"
    return {"score": score, "positive": pos, "negative": neg,
            "text": f"De {len(news)} titulares recientes, {pos} suenan positivos y {neg} negativos: noticias {tone}. "
                    "Lectura por palabras clave, solo orientativa."}


def verdict_for(points: dict) -> dict:
    used = {k: v for k, v in points.items() if v is not None}
    weight = sum(WEIGHTS[k] for k in used)
    avg = sum(WEIGHTS[k] * v for k, v in used.items()) / weight if weight else 0
    score = round((avg + 2) / 4 * 100)
    label, tone = next((lab, tone) for limit, lab, tone in VERDICTS if score >= limit)
    return {"score": score, "verdict": label, "tone": tone, "components_used": len(used),
            "components_total": len(points)}


def dca_plan(price: float, capital: float, months: int) -> dict:
    """Buy the same amount every month; what it would be worth if the price ended 50% lower ... 30% higher."""
    months = max(1, int(months))
    monthly = capital / months
    scenarios = []
    for change in (-50, -30, 0, 30):
        final = price * (1 + change / 100)
        units = sum(monthly / (price + (final - price) * (i / (months - 1) if months > 1 else 1))
                    for i in range(months))
        value = units * final
        scenarios.append({"change_pct": change, "final_price": round(final, 6),
                          "value": round(value, 2), "result_pct": round((value / capital - 1) * 100, 1),
                          "all_at_once_pct": float(change)})
    return {"capital": capital, "months": months, "monthly": round(monthly, 2), "scenarios": scenarios,
            "text": (f"Comprar {_es(monthly)} cada mes durante {months} meses. Si el precio sigue bajando, "
                     "cada compra sale más barata; si sube, compras menos de lo que habrías comprado hoy.")}


def entry_plan(verdict: dict, trend: dict, crisis: dict, current: dict, capital: float, months: int,
               phase: dict | None = None) -> dict:
    last = trend.get("last") or current.get("last")
    sma52 = trend.get("sma52")
    # After a deep fall the one-year average can be far above the price, so a nearer first sign is given too.
    early = None
    if phase and phase.get("sma50") and last and last < phase["sma50"]:
        early = {"price": phase["sma50"], "distance_pct": _pct(phase["sma50"], last),
                 "text": (f"Primera señal de giro: un cierre diario por encima de {_price(phase['sma50'])} "
                          f"(su media de 50 días, un {_pct(phase['sma50'], last):+.0f}% desde hoy). "
                          "Es una señal temprana: falla más a menudo que la confirmación.")}
    trigger = None
    if sma52:
        trigger = {"price": round(sma52, 6),
                   "distance_pct": _pct(sma52, last) if last else None,
                   "text": (f"Confirmación fuerte: una semana que cierre por encima de {_price(sma52)} (su media de "
                            f"un año, un {_pct(sma52, last):+.0f}% desde hoy). Más segura, pero llega tarde: te "
                            "pierdes la subida hasta ahí." if last < sma52 else
                            f"Mientras cierre por encima de {_price(sma52)} (su media de un año), la tendencia aguanta.")}
    zone = None
    best = (crisis.get("ranking") or [None])[0]
    if best and current.get("peak") and not best["bottom_already_passed"]:
        zone = {"price": round(current["peak"] * (1 + best["bottom_pct"] / 100), 6), "crisis": best["name"],
                "text": (f"Si se repitiera «{best['name']}», el suelo estaría cerca de "
                         f"{_price(current['peak'] * (1 + best['bottom_pct'] / 100))}.")}
    if verdict["tone"] == "buy":
        text = f"Empezar ya con la primera compra mensual (cerca de {_price(last)}) y seguir el plan mes a mes."
    elif verdict["tone"] == "wait":
        text = (f"Si te interesa, una primera compra pequeña (un 10% del dinero) cerca de {_price(last)}, y el resto "
                "solo cuando mejore la tendencia.")
    else:
        text = "Todavía no: esperar a que la tendencia mejore antes de empezar a comprar."
    return {"last": last, "text": text, "early_trigger": early, "trigger": trigger, "crisis_zone": zone,
            "plan": dca_plan(last, capital, months) if last else None}


def bottom_plan(history: dict, capital: float, trigger: dict | None, early: dict | None) -> dict | None:
    """Try to buy near the bottom: the whole amount split in 3 entries (today and two deeper levels taken from
    past crises and supports) plus a stop decided from the start. Amounts in money, so it works with any budget."""
    try:
        ladder = build_ladder(history, capital=capital)
    except LadderError:
        return None
    entries = []
    units = cost = 0.0
    for entry, weight in zip(ladder["entries"], LADDER_WEIGHTS):
        amount = round(capital * weight, 2)
        units += amount / entry["price"]
        cost += amount
        entries.append({"n": entry["n"], "price": entry["price"], "drawdown_pct": entry["drawdown_pct"],
                        "amount": amount, "source": entry["source"]})
    average = cost / units
    stop = ladder["stop"]["price"]
    first = entries[0]["price"]

    def result(price):
        return {"price": price, "value": round(units * price, 2), "result": round(units * price - cost, 2),
                "result_pct": _pct(units * price, cost)}

    outcomes = [{"label": "Cae hasta el stop y vendes todo", **result(stop)},
                {"label": "Vuelve al precio de hoy", **result(first)}]
    if early:
        outcomes.append({"label": "Llega a la primera señal de giro", **result(early["price"])})
    if trigger:
        outcomes.append({"label": "Llega a la confirmación fuerte", **result(trigger["price"])})
    one_only = entries[0]["amount"]
    return {
        "entries": entries, "stop": ladder["stop"], "average_if_all": round(average, 6), "capital": capital,
        "outcomes": outcomes,
        "only_first": {"amount": one_only, "loss_at_stop": round(one_only / first * stop - one_only, 2)},
        "text": ("Nadie sabe dónde está el fondo. Este plan lo intenta en 3 compras: una parte hoy y dos más abajo, "
                 "en niveles donde tocaron fondo crisis pasadas o donde el precio rebotó antes. Si baja hasta el "
                 "stop, se vende todo y se acepta la pérdida. Si sube sin bajar más, solo habrás comprado la primera parte."),
    }


# ---------- research ----------

def _is_us_stock(yahoo: str, is_crypto: bool) -> bool:
    return not is_crypto and "." not in yahoo and "=" not in yahoo and not yahoo.startswith("^")


def research(symbol: str, *, capital: float = 1000.0, months: int = 12, http_get=None, now=None,
             reference_cache=None, sec_get=None) -> dict:
    if http_get is None:
        import requests
        http_get = requests.get
    now = now or datetime.now(timezone.utc)
    history = compare_history(symbol, http_get=http_get, now=now, reference_cache=reference_cache)
    yahoo, is_crypto = history["symbol"], history["is_crypto"]
    series, _ = fetch_weekly_closes(yahoo, http_get=http_get, now=now,
                                    start=now.date() - timedelta(days=OWN_HISTORY_DAYS))
    current, episodes = history["current"], history["episodes"]
    trend = trend_view(series)
    crisis = crisis_similarity(current, episodes)
    components = {
        "tendencia": trend,
        "ciclo": phase_view(history.get("phase")),
        "crisis": crisis,
        "historia": history_view(current, episodes),
    }
    figures, company_note = None, None
    if _is_us_stock(yahoo, is_crypto):
        try:
            figures = company_figures(yahoo, price=trend.get("last"), http_get=sec_get or http_get)
        except FundamentalsError as error:
            company_note = str(error)
    elif is_crypto:
        company_note = "Es una criptomoneda: no tiene informes de empresa."
    elif yahoo in FX_PAIRS:
        company_note = "Es una divisa: no tiene informes de empresa."
    else:
        company_note = "Solo hay números oficiales para empresas de EE. UU. (SEC). Para esta acción: sin dato."
    company = score_company(figures)
    components["empresa"] = ({"score": company["score"], "text": " ".join(company["reasons"])} if company
                             else {"score": None, "text": company_note or "Sin dato en los informes oficiales."})
    components["noticias"] = news_view(history.get("news") or [])

    points = {k: components[k]["score"] for k in WEIGHTS}
    verdict = verdict_for(points)
    entry = entry_plan(verdict, trend, crisis, current, capital, months, history.get("phase"))
    entry["bottom"] = bottom_plan(history, capital, entry.get("trigger"), entry.get("early_trigger"))
    notes = ["Solo PAPER: no se envía ninguna orden. Análisis por reglas «en prueba»: no es una recomendación.",
             "Todas las cifras salen de datos reales (Yahoo Finance y, en empresas de EE. UU., la SEC). "
             "Si falta un dato, se indica «sin dato».",
             "El pasado no garantiza el futuro: una acción puede seguir bajando aunque se parezca a una crisis que se recuperó."]
    return {
        "symbol": yahoo, "label": history["label"], "name": history.get("name"), "currency": history.get("currency"),
        "is_crypto": is_crypto, "as_of": series[-1][0].isoformat() if series else None,
        "verdict": verdict,
        "components": [{"id": k, "name": NAMES[k], "weight": WEIGHTS[k], **{kk: vv for kk, vv in components[k].items()
                                                                            if kk not in ("ranking",)}}
                       for k in WEIGHTS],
        "entry": entry, "current": current, "crisis_ranking": crisis.get("ranking", []),
        "company": figures, "news": history.get("news") or [], "phase": history.get("phase"),
        "price_history": history.get("price_history"),
        "notes": notes, "mode": "paper", "live_trading_authorized": False,
    }


# ---------- journal: every research is checked later against what the price did ----------

def default_data_dir() -> Path:
    configured = os.environ.get("AI_TRADER_DATA_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "data"


class ResearchJournal:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self.data_dir / "long_term_journal.json"

    def list(self) -> list:
        try:
            records = json.loads(self.path.read_text(encoding="utf-8"))
            return records if isinstance(records, list) else []
        except (FileNotFoundError, ValueError, OSError):
            return []

    def _write(self, records) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def save(self, result: dict, today: date | None = None) -> dict:
        """One record per market and day: researching again the same day replaces it."""
        today = today or datetime.now(timezone.utc).date()
        record = {
            "id": uuid.uuid4().hex[:12], "date": today.isoformat(), "symbol": result["symbol"],
            "label": result["label"], "currency": result.get("currency"), "price": result["entry"]["last"],
            "score": result["verdict"]["score"], "verdict": result["verdict"]["verdict"],
            "tone": result["verdict"]["tone"],
            "components": {c["id"]: c["score"] for c in result["components"]},
        }
        with self._lock:
            records = [r for r in self.list() if not (r["symbol"] == record["symbol"] and r["date"] == record["date"])]
            records.append(record)
            self._write(records[-500:])
        return record

    def delete(self, record_id: str) -> bool:
        with self._lock:
            records = self.list()
            kept = [r for r in records if r.get("id") != record_id]
            if len(kept) == len(records):
                return False
            self._write(kept)
            return True


def evaluate(records: list, series_for, today: date) -> dict:
    """Return of every record after 1, 3, 6 and 12 months (when reached) and what the rules have learned."""
    evaluated = []
    for record in records:
        day = date.fromisoformat(record["date"])
        try:
            series = series_for(record["symbol"], day)
        except Exception:
            series = None
        results = {}
        for key, days in HORIZONS.items():
            target = day + timedelta(days=days)
            close = _close_on_or_before(series, target) if series and target <= today else None
            results[key] = _pct(close, record["price"]) if close and record["price"] else None
        last = series[-1][1] if series else None
        evaluated.append({**record, "returns": results,
                          "return_to_date": _pct(last, record["price"]) if last and record["price"] else None})

    by_verdict = {}
    for _, label, tone in VERDICTS:
        group = [r for r in evaluated if r["verdict"] == label]
        stats = {}
        for key in HORIZONS:
            values = [r["returns"][key] for r in group if r["returns"][key] is not None]
            stats[key] = ({"n": len(values), "avg_pct": round(sum(values) / len(values), 1),
                           "positive_pct": round(100 * sum(v > 0 for v in values) / len(values))} if values else None)
        by_verdict[label] = {"tone": tone, "count": len(group), "horizons": stats}

    # Which parts of the analysis have pointed the right way (3-month result, or 1 month if that is all there is).
    learning = []
    for key in WEIGHTS:
        right = wrong = 0
        for r in evaluated:
            outcome = r["returns"]["3m"] if r["returns"]["3m"] is not None else r["returns"]["1m"]
            signal = (r.get("components") or {}).get(key)
            if outcome is None or signal in (None, 0):
                continue
            if (signal > 0) == (outcome > 0):
                right += 1
            else:
                wrong += 1
        total = right + wrong
        learning.append({"id": key, "name": NAMES[key], "checked": total,
                         "hit_rate_pct": round(100 * right / total) if total else None})
    closed = sum(1 for r in evaluated if r["returns"]["1m"] is not None)
    if closed < 10:
        lesson = (f"Aún aprendiendo: hay {closed} análisis con al menos un mes de resultado. Hacen falta unos 10 "
                  "para empezar a ver qué partes del análisis aciertan, y muchos más para fiarse.")
    else:
        ranked = sorted((x for x in learning if x["hit_rate_pct"] is not None), key=lambda x: -x["hit_rate_pct"])
        lesson = ("Hasta ahora, lo que más acierta: " + ", ".join(f"{x['name']} ({x['hit_rate_pct']}%)" for x in ranked[:2])
                  + ". Lo que menos: " + ", ".join(f"{x['name']} ({x['hit_rate_pct']}%)" for x in ranked[-2:]) + "."
                  if ranked else "Todavía no hay suficientes señales comprobadas.")
    return {"records": sorted(evaluated, key=lambda r: r["date"], reverse=True), "by_verdict": by_verdict,
            "learning": learning, "lesson": lesson, "closed": closed}
