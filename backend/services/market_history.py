"""Compare today's fall with famous past falls, and say which cycle phase a price is in.

Read-only and PAPER only: public Yahoo Finance prices and headlines, nothing is
sent to any broker. Every figure (how deep, how long, how much it rebounded) is
computed from real prices; only the short stories of past crises are written by
hand. Past recoveries do not predict future ones, and the page says so.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

try:
    from backend.services.stock_market_service import (
        REQUEST_TIMEOUT, YAHOO_SEARCH_URL, YAHOO_URL, StockDataError, normalize_ticker, parse_yahoo_chart,
    )
except ImportError:
    from services.stock_market_service import (
        REQUEST_TIMEOUT, YAHOO_SEARCH_URL, YAHOO_URL, StockDataError, normalize_ticker, parse_yahoo_chart,
    )

HEADERS = {"User-Agent": "Mozilla/5.0 (AI Trader PAPER)"}
MAX_WEEKS = 260            # follow each fall for up to five years
CURRENT_PEAK_WEEKS = 156   # today's fall is measured from the highest weekly close of the last 3 years
PEAK_SEARCH_WEEKS = 10     # the hand-written peak dates are only hints; the real peak is searched around them
OWN_MIN_DEPTH = -30.0      # an earlier fall of the same stock must be at least this deep to be shown
OWN_HISTORY_DAYS = 10 * 366  # today's fall and the asset's own earlier falls use ten years of daily prices
PRICE_HISTORY_WEEKS = 156  # the dated price chart shows the last three years
NEW_LOW_DAYS = 20          # "Caída" while a 1-year low was made within about the last four weeks

CRYPTO_SYMBOLS = {"BTCUSDT": ("BTC-USD", "Bitcoin"), "ETHUSDT": ("ETH-USD", "Ethereum"),
                  "SOLUSDT": ("SOL-USD", "Solana")}
REFERENCE_SYMBOLS = {"^GSPC", "^IXIC", "BTC-USD", "ETH-USD"}

EPISODES = [
    {"id": "puntocom", "name": "Burbuja puntocom (2000–2002)", "symbol": "^IXIC", "measure": "Nasdaq",
     "peak_hint": "2000-03-10",
     "story": ("Las empresas de internet subieron muchísimo sin tener beneficios. En marzo de 2000 la "
               "burbuja estalló; muchas quebraron y el Nasdaq, lleno de tecnológicas, cayó durante más de dos años.")},
    {"id": "crisis2008", "name": "Crisis financiera (2007–2009)", "symbol": "^GSPC", "measure": "S&P 500",
     "peak_hint": "2007-10-09",
     "story": ("Las hipotecas de alto riesgo en EE. UU. dejaron de pagarse. En septiembre de 2008 quebró el "
               "banco Lehman Brothers y el pánico se extendió a todos los bancos y bolsas del mundo.")},
    {"id": "covid2020", "name": "Covid (2020)", "symbol": "^GSPC", "measure": "S&P 500",
     "peak_hint": "2020-02-19",
     "story": ("La pandemia cerró países enteros en marzo de 2020 y la bolsa cayó en pocas semanas. Los "
               "bancos centrales y los gobiernos inyectaron muchísimo dinero y la recuperación fue muy rápida.")},
    {"id": "caida2022", "name": "Inflación y subida de tipos (2022)", "symbol": "^GSPC", "measure": "S&P 500",
     "peak_hint": "2022-01-03",
     "story": ("La inflación más alta en 40 años obligó a la Reserva Federal a subir los tipos de interés muy "
               "rápido. Las acciones de crecimiento y las tecnológicas fueron las que más cayeron.")},
    {"id": "btc2018", "name": "Bitcoin tras la burbuja de 2017", "symbol": "BTC-USD", "measure": "Bitcoin",
     "peak_hint": "2017-12-17",
     "story": ("Tras subir sin parar en 2017 por la fiebre de las ICO, el bitcoin se desplomó durante todo "
               "2018: se acabó la especulación y llegaron más controles a los exchanges.")},
    {"id": "btc2022", "name": "Bitcoin y la quiebra de FTX (2021–2022)", "symbol": "BTC-USD", "measure": "Bitcoin",
     "peak_hint": "2021-11-08",
     "story": ("La subida de tipos enfrió las criptomonedas. En 2022 se hundió la stablecoin TerraUSD (Luna), "
               "quebraron prestamistas como Celsius y en noviembre cayó el exchange FTX.")},
]


# ---------- fetching ----------


def _es(value):
    """Number with two decimals and a decimal comma, as the page shows it in Spanish."""
    return f"{value:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def fetch_daily_closes(symbol: str, *, http_get, now: datetime, start: date, end: date | None = None):
    """Daily [(date, close)] between two dates, plus the parsed chart. Raises StockDataError.

    Explicit dates are used instead of ``range=max`` because Yahoo answers long ranges with one
    price every three months, which squeezes years of a crisis into a few points. The answer is
    checked: if the prices are not daily, nothing is drawn rather than a wrong chart.
    """
    end = end or now.date()
    to_stamp = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    try:
        response = http_get(YAHOO_URL.format(ticker=symbol),
                            params={"period1": to_stamp(start), "period2": to_stamp(end + timedelta(days=1)),
                                    "interval": "1d"},
                            headers=HEADERS, timeout=REQUEST_TIMEOUT)
        if response.status_code == 404:
            raise StockDataError("No se encontró ese ticker", 404)
        if response.status_code != 200:
            raise StockDataError(f"Yahoo respondió {response.status_code}")
        data = parse_yahoo_chart(response.json(), now)
    except StockDataError:
        raise
    except Exception as error:
        raise StockDataError(f"Datos históricos no disponibles: {type(error).__name__}") from None
    points = [(c.day, c.close) for c in data["candles"] if c.close > 0]
    if not is_daily(points, data.get("granularity")):
        raise StockDataError("Yahoo no envió precios diarios para este periodo")
    return points, data


def is_daily(points, granularity=None) -> bool:
    """True when the prices are daily: Yahoo says so, or the typical gap is at most 5 days."""
    if granularity is not None and granularity != "1d":
        return False
    if len(points) < 3:
        return False
    gaps = sorted((b[0] - a[0]).days for a, b in zip(points, points[1:]))
    return gaps[len(gaps) // 2] <= 5


def fetch_weekly_closes(symbol: str, *, http_get, now: datetime, start: date, end: date | None = None):
    """Weekly [(date, close)] built from verified daily prices."""
    points, data = fetch_daily_closes(symbol, http_get=http_get, now=now, start=start, end=end)
    return to_weekly(points), data


def to_weekly(points):
    """One point per calendar week (the last close of that week).

    Yahoo sometimes answers a weekly request with daily prices for young stocks, and every
    "weeks since the peak" figure relies on one point per week, so the series is resampled.
    """
    weekly = {}
    for day, close in points:
        weekly[day.isocalendar()[:2]] = (day, close)
    return [weekly[key] for key in sorted(weekly)]


def fetch_news(query: str, *, http_get, limit: int = 6) -> list:
    """Latest headlines from Yahoo search. Never raises: no news is not an error."""
    try:
        response = http_get(YAHOO_SEARCH_URL, params={"q": query, "quotesCount": 0, "newsCount": limit},
                            headers=HEADERS, timeout=REQUEST_TIMEOUT)
        items = response.json().get("news") or [] if response.status_code == 200 else []
    except Exception:
        return []
    news = []
    for item in items[:limit]:
        link = str(item.get("link") or "")
        title = str(item.get("title") or "").strip()
        if not title or not link.startswith("https://"):
            continue
        published = item.get("providerPublishTime")
        try:
            when = datetime.fromtimestamp(int(published), timezone.utc).date().isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            when = None
        news.append({"title": title[:200], "publisher": str(item.get("publisher") or "")[:60],
                     "link": link, "date": when})
    return news


# ---------- pure analysis ----------

def _pct(value, base):
    return round((value / base - 1) * 100, 2)


def drawdown_path(series, peak_index, max_weeks=MAX_WEEKS):
    """% from the peak for each week after it (week 0 = the peak)."""
    peak = series[peak_index][1]
    window = series[peak_index:peak_index + max_weeks + 1]
    return [{"w": i, "pct": _pct(close, peak)} for i, (_, close) in enumerate(window)]


def episode_stats(series, peak_index, max_weeks=MAX_WEEKS):
    """Depth, time to the bottom, time to recover and the rebound after the bottom."""
    peak_day, peak = series[peak_index]
    window = series[peak_index:peak_index + max_weeks + 1]
    bottom_offset = min(range(len(window)), key=lambda i: window[i][1])
    bottom_day, bottom = window[bottom_offset]
    recover = next((i for i in range(bottom_offset, len(window)) if window[i][1] >= peak), None)
    absolute_bottom = peak_index + bottom_offset

    def rebound(weeks):
        index = absolute_bottom + weeks
        return _pct(series[index][1], bottom) if index < len(series) else None

    return {
        "peak_date": peak_day.isoformat(), "peak": round(peak, 2),
        "bottom_date": bottom_day.isoformat(), "bottom": round(bottom, 2),
        "max_drawdown_pct": _pct(bottom, peak),
        "weeks_to_bottom": bottom_offset,
        "weeks_to_recover": recover,
        "rebound_26w_pct": rebound(26),
        "rebound_52w_pct": rebound(52),
        "path": drawdown_path(series, peak_index, max_weeks),
    }


def find_peak_near(series, hint: date, weeks=PEAK_SEARCH_WEEKS):
    span = timedelta(weeks=weeks)
    indexes = [i for i, (day, _) in enumerate(series) if hint - span <= day <= hint + span]
    if not indexes:
        return None
    return max(indexes, key=lambda i: series[i][1])


def current_fall(series, weeks=CURRENT_PEAK_WEEKS):
    """Today's fall, measured from the highest weekly close of the last ``weeks`` weeks."""
    if len(series) < 2:
        return None
    start = max(0, len(series) - weeks - 1)
    peak_index = max(range(start, len(series)), key=lambda i: series[i][1])
    peak_day, peak = series[peak_index]
    last_day, last = series[-1]
    return {
        "peak_index": peak_index,
        "peak_date": peak_day.isoformat(), "peak": round(peak, 2),
        "last_date": last_day.isoformat(), "last": round(last, 2),
        "drawdown_pct": _pct(last, peak),
        "weeks_since_peak": len(series) - 1 - peak_index,
        "path": drawdown_path(series, peak_index, len(series)),
    }


def worst_earlier_fall(series, before_index, min_depth=OWN_MIN_DEPTH):
    """Deepest fall of the same asset whose peak came before ``before_index``."""
    best = None
    running_peak = 0
    for i in range(1, before_index):
        if series[i][1] >= series[running_peak][1]:
            running_peak = i
            continue
        depth = _pct(series[i][1], series[running_peak][1])
        if depth <= min_depth and (best is None or depth < best[1]):
            best = (running_peak, depth)
    return None if best is None else best[0]


def _sma(values, n):
    return sum(values[-n:]) / n


def cycle_phase(closes, *, year_days=252):
    """Phase of the cycle from daily closes: Caída, Posible suelo, Recuperación or Alcista."""
    if len(closes) < max(200, year_days) + 1:
        raise ValueError("Historia insuficiente para la fase del ciclo")
    last = closes[-1]
    sma = {n: _sma(closes, n) for n in (50, 100, 200)}
    year = closes[-year_days:]
    year_low = min(year)
    low_index = year.index(year_low)  # when the low was first set; retesting it is not a new low
    days_since_low = len(year) - 1 - low_index
    from_low = _pct(last, year_low)
    to_sma50 = _pct(sma[50], last)

    if last > sma[100] and last > sma[200]:
        phase, text = "Alcista", "Está por encima de sus medias de 100 y 200 días: la tendencia es buena."
        next_step = "Mientras siga por encima de esas medias, el ciclo es alcista."
    elif last > sma[50]:
        phase, text = "Recuperación", "Volvió por encima de su media de 50 días: los compradores están volviendo."
        next_step = (f"Pasa a alcista si supera también sus medias de 100 ({_es(sma[100])}) "
                     f"y 200 días ({_es(sma[200])}).")
    elif days_since_low < NEW_LOW_DAYS:
        phase, text = "Caída", "Sigue marcando mínimos nuevos del último año: todavía no hay señal de suelo."
        next_step = "Espera a que pase unas 4 semanas sin marcar un mínimo nuevo."
    else:
        phase, text = "Posible suelo", (f"Lleva {days_since_low} sesiones sin marcar un mínimo nuevo, "
                                         "pero sigue por debajo de su media de 50 días.")
        next_step = (f"Si cierra por encima de su media de 50 días ({_es(sma[50])}, "
                     f"un {to_sma50:+.1f}% desde aquí), entra en recuperación.")
    return {
        "phase": phase, "text": text, "next_step": next_step,
        "last": round(last, 2), "sma50": round(sma[50], 2), "sma100": round(sma[100], 2),
        "sma200": round(sma[200], 2), "year_low": round(year_low, 2),
        "days_since_year_low": days_since_low, "pct_from_year_low": from_low,
        "pct_to_sma50": to_sma50,
    }


SWING_WINDOW = 5  # a candle is a swing high/low if it is the highest/lowest of the 5 candles on each side

STRUCTURE_TEXT = {
    "Alcista": "Máximos más altos y mínimos más altos: tendencia alcista.",
    "Bajista": "Máximos más bajos y mínimos más bajos: tendencia bajista.",
    "Comprimiéndose": "Máximos más bajos y mínimos más altos: el precio se comprime y está decidiendo hacia dónde romper.",
    "Sin dirección": "Máximos más altos y mínimos más bajos: se mueve mucho pero sin dirección clara.",
}


def swing_points(candles, window=SWING_WINDOW):
    """Swing highs and lows labelled HH/LH and HL/LL against the previous one of the same kind."""
    points = []
    last_high = last_low = None
    for i in range(window, len(candles) - window):
        left, right = candles[i - window:i], candles[i + 1:i + window + 1]
        c = candles[i]
        if c.high > max(x.high for x in left) and c.high >= max(x.high for x in right):
            label = None if last_high is None else ("HH" if c.high > last_high else "LH")
            points.append({"date": c.day.isoformat(), "kind": "high", "price": round(c.high, 2), "label": label})
            last_high = c.high
        if c.low < min(x.low for x in left) and c.low <= min(x.low for x in right):
            label = None if last_low is None else ("HL" if c.low > last_low else "LL")
            points.append({"date": c.day.isoformat(), "kind": "low", "price": round(c.low, 2), "label": label})
            last_low = c.low
    return points


ZONE_MIN_TOUCHES = 2
ZONE_MAX = 6


def support_resistance_zones(candles, points, *, max_zones=ZONE_MAX):
    """Price zones where swing highs and lows bunched together (touched 2 or more times).

    Swing points closer than max(0.5 ATR, 0.8% of the price) are merged into one zone.
    A zone above today's close is a resistance, one below is a support, and one that
    contains the close is the zone the price is in now.
    """
    if len(candles) < 16 or not points:
        return {"zones": [], "nearest_support": None, "nearest_resistance": None}
    ranges = [max(c.high - c.low, abs(c.high - p.close), abs(c.low - p.close))
              for p, c in zip(candles, candles[1:])]
    atr = sum(ranges[-14:]) / min(14, len(ranges))
    last = candles[-1].close
    tolerance = max(0.5 * atr, 0.008 * last)

    clusters = []
    for point in sorted(points, key=lambda p: p["price"]):
        if clusters and point["price"] - clusters[-1][-1]["price"] <= tolerance:
            clusters[-1].append(point)
        else:
            clusters.append([point])

    zones = []
    for cluster in clusters:
        if len(cluster) < ZONE_MIN_TOUCHES:
            continue
        low = min(p["price"] for p in cluster)
        high = max(p["price"] for p in cluster)
        if high - low < tolerance / 2:  # give a single level some width so it reads as a zone
            middle = (high + low) / 2
            low, high = middle - tolerance / 4, middle + tolerance / 4
        kind = "resistencia" if low > last else "soporte" if high < last else "actual"
        zones.append({
            "low": round(low, 2 if low >= 1 else 6), "high": round(high, 2 if high >= 1 else 6),
            "touches": len(cluster), "kind": kind,
            "last_touch": max(p["date"] for p in cluster),
            "distance_pct": round(((low if kind == "resistencia" else high) / last - 1) * 100, 1),
        })
    # Keep the zones touched most, then the closest ones; show them from top to bottom.
    zones.sort(key=lambda z: (-z["touches"], abs(z["distance_pct"])))
    zones = sorted(zones[:max_zones], key=lambda z: -z["high"])
    supports = [z for z in zones if z["kind"] == "soporte"]
    resistances = [z for z in zones if z["kind"] == "resistencia"]
    return {
        "zones": zones,
        "nearest_support": max(supports, key=lambda z: z["high"]) if supports else None,
        "nearest_resistance": min(resistances, key=lambda z: z["low"]) if resistances else None,
    }


CONSOLIDATION_WINDOW = 30   # candles looked at for a range
TIGHT_RANGE_ATR = 6.0       # a range at most this many average candles tall is a consolidation
QUIET_ATR_RATIO = 0.9       # and the recent candles move less than usual


def _true_ranges(candles):
    return [max(c.high - c.low, abs(c.high - p.close), abs(c.low - p.close)) for p, c in zip(candles, candles[1:])]


def consolidation(candles, points, *, window=CONSOLIDATION_WINDOW):
    """Is the price consolidating in a range, and which way does it lean?

    Consolidating: the last ``window`` candles fit in a range of at most 6 average candles
    (ATR of the last 100) and the last 10 candles move less than that average. The lean:
    rising lows against a flat top = alcista (ascending triangle); falling highs on a flat
    floor = bajista (descending triangle); rising lows and falling highs = triángulo; else
    the slope of the closes and where the price sits in the range decide.
    """
    if len(candles) < window + 20:
        return {"active": False, "text": "No hay velas suficientes para buscar una consolidación."}
    ranges = _true_ranges(candles)
    atr_long = sum(ranges[-100:]) / len(ranges[-100:])
    atr_recent = sum(ranges[-10:]) / 10
    recent = candles[-window:]
    top, bottom = max(c.high for c in recent), min(c.low for c in recent)
    width = top - bottom
    last = recent[-1].close
    size = width / atr_long if atr_long > 0 else float("inf")
    if size > TIGHT_RANGE_ATR or atr_recent > QUIET_ATR_RATIO * atr_long:
        return {"active": False, "range_atr": round(size, 1),
                "text": f"No está consolidando: en las últimas {window} velas se movió {size:.1f} veces su vela media."}

    start = recent[0].day.isoformat()
    tolerance = max(0.5 * atr_long, 0.008 * last)
    highs = [p["price"] for p in points if p["kind"] == "high" and p["date"] >= start]
    lows = [p["price"] for p in points if p["kind"] == "low" and p["date"] >= start]
    lows_rising = len(lows) >= 2 and lows[-1] > lows[-2] + tolerance / 2
    lows_falling = len(lows) >= 2 and lows[-1] < lows[-2] - tolerance / 2
    highs_falling = len(highs) >= 2 and highs[-1] < highs[-2] - tolerance / 2
    highs_rising = len(highs) >= 2 and highs[-1] > highs[-2] + tolerance / 2
    highs_flat = len(highs) >= 2 and not highs_falling and not highs_rising
    lows_flat = len(lows) >= 2 and not lows_falling and not lows_rising

    closes = [c.close for c in recent]
    n = len(closes)
    mean_x, mean_y = (n - 1) / 2, sum(closes) / n
    slope = sum((i - mean_x) * (y - mean_y) for i, y in enumerate(closes)) / sum((i - mean_x) ** 2 for i in range(n))
    drift = slope * n / atr_long   # how many average candles the trend line climbs over the window
    position = (last - bottom) / width if width > 0 else 0.5

    if lows_rising and highs_flat:
        kind, pattern = "alcista", "triángulo ascendente: mínimos cada vez más altos contra el mismo techo"
    elif highs_falling and lows_flat:
        kind, pattern = "bajista", "triángulo descendente: máximos cada vez más bajos sobre el mismo suelo"
    elif lows_rising and highs_falling:
        kind, pattern = "lateral", "triángulo simétrico: el rango se estrecha por los dos lados"
    elif drift > 1 and position > 0.55:
        kind, pattern = "alcista", "rango con pendiente hacia arriba y el precio en la parte alta"
    elif drift < -1 and position < 0.45:
        kind, pattern = "bajista", "rango con pendiente hacia abajo y el precio en la parte baja"
    else:
        kind, pattern = "lateral", "rango sin dirección clara"

    def fmt(v):
        return _es(v)
    text = (f"Consolidación {kind} ({pattern}) en las últimas {window} velas, entre {fmt(bottom)} y {fmt(top)}. "
            f"Si cierra por encima de {fmt(top)}, posible ruptura alcista con objetivo {fmt(top + width)}; "
            f"si cierra por debajo de {fmt(bottom)}, posible ruptura bajista con objetivo {fmt(max(bottom - width, 0))}.")
    return {
        "active": True, "kind": kind, "pattern": pattern, "candles": window, "start": start,
        "range_high": round(top, 2 if top >= 1 else 6), "range_low": round(bottom, 2 if bottom >= 1 else 6),
        "target_up": round(top + width, 2), "target_down": round(max(bottom - width, 0), 2),
        "range_atr": round(size, 1), "text": text,
    }


def market_structure(candles, *, lookback=126, window=SWING_WINDOW):
    """Structure of the last ``lookback`` daily candles: swing points, verdict and key levels."""
    recent = candles[-lookback:]
    points = swing_points(recent, window)
    highs = [p for p in points if p["kind"] == "high" and p["label"]]
    lows = [p for p in points if p["kind"] == "low" and p["label"]]
    result = {
        "candles": [{"date": c.day.isoformat(), "open": round(c.open, 2), "high": round(c.high, 2),
                     "low": round(c.low, 2), "close": round(c.close, 2)} for c in recent],
        "points": points, "verdict": None, "text": "Aún no hay suficientes máximos y mínimos para leer la estructura.",
        "upper": None, "lower": None, "key_text": None, "last_low_label": lows[-1]["label"] if lows else None,
        **support_resistance_zones(recent, points),
        "consolidation": consolidation(candles[-max(lookback, CONSOLIDATION_WINDOW + 100):], points),
    }
    if not highs or not lows:
        return result
    high, low = highs[-1], lows[-1]
    verdict = {("HH", "HL"): "Alcista", ("LH", "LL"): "Bajista",
               ("LH", "HL"): "Comprimiéndose", ("HH", "LL"): "Sin dirección"}[(high["label"], low["label"])]
    last = recent[-1].close
    upper, lower = high["price"], low["price"]
    if verdict == "Bajista":
        key = f"Si cierra por encima de {_es(upper)} (último máximo más bajo), rompe la estructura bajista."
    elif verdict == "Alcista":
        key = f"Si cierra por debajo de {_es(lower)} (último mínimo más alto), rompe la estructura alcista."
    else:
        key = f"Una ruptura por encima de {_es(upper)} sería señal alcista; por debajo de {_es(lower)}, bajista."
    if last > upper:
        key += f" Ahora mismo ({_es(last)}) ya está por encima del último máximo importante."
    elif last < lower:
        key += f" Ahora mismo ({_es(last)}) ya está por debajo del último mínimo importante."
    text = STRUCTURE_TEXT[verdict]
    if verdict == "Comprimiéndose" and len(lows) >= 2 and lows[-2]["label"] == "LL":
        text += " Tras una bajada, este primer mínimo más alto suele ser la primera señal de suelo."
    result.update(verdict=verdict, text=text, upper=upper, lower=lower, key_text=key)
    return result


# ---------- orchestration ----------

def resolve_symbol(symbol: str):
    """(yahoo_symbol, label, is_crypto) for a stock ticker or BTCUSDT / ETHUSDT."""
    raw = (symbol or "").strip().upper() if isinstance(symbol, str) else ""
    if raw in CRYPTO_SYMBOLS:
        yahoo, label = CRYPTO_SYMBOLS[raw]
        return yahoo, label, True
    ticker, _, _ = normalize_ticker(raw)
    return ticker, ticker, False


def compare_history(symbol: str, *, http_get=None, now: datetime | None = None, reference_cache=None) -> dict:
    """Everything the page needs: today's fall, past crises, own worst fall, phase and news."""
    if http_get is None:
        import requests
        http_get = requests.get
    now = now or datetime.now(timezone.utc)
    yahoo, label, is_crypto = resolve_symbol(symbol)
    series, meta = fetch_weekly_closes(yahoo, http_get=http_get, now=now,
                                       start=now.date() - timedelta(days=OWN_HISTORY_DAYS))
    current = current_fall(series)
    if current is None:
        raise StockDataError("No hay suficiente historia de precios", 422)
    notes = ["Las crisis pasadas muestran lo que ocurrió entonces; no garantizan que ahora pase lo mismo."]

    episodes = []
    own_index = worst_earlier_fall(series, current["peak_index"])
    if own_index is not None and yahoo not in {e["symbol"] for e in EPISODES}:
        # Stop at today's peak so the earlier fall never includes the current one.
        stats = episode_stats(series, own_index, max_weeks=min(MAX_WEEKS, current["peak_index"] - own_index))
        episodes.append({"id": "propia", "name": f"La peor caída anterior de {label}", "measure": label,
                         "story": "La caída más fuerte que tuvo esta misma acción antes de la actual.",
                         **stats})

    cache = reference_cache if reference_cache is not None else {}
    for episode in EPISODES:
        # Each crisis gets its own window of daily prices: from half a year before the peak to
        # the five years that are drawn, plus a margin for the rebound after the bottom.
        reference = cache.get(episode["id"])
        if reference is None:
            hint = date.fromisoformat(episode["peak_hint"])
            try:
                reference = fetch_weekly_closes(
                    episode["symbol"], http_get=http_get, now=now, start=hint - timedelta(weeks=26),
                    end=min(now.date(), hint + timedelta(weeks=MAX_WEEKS + 60)))[0]
                cache[episode["id"]] = reference  # failures are not cached
            except StockDataError:
                reference = None
        peak_index = find_peak_near(reference, date.fromisoformat(episode["peak_hint"])) if reference else None
        if peak_index is None:
            notes.append(f"Sin datos para {episode['name']}.")
            continue
        episodes.append({k: episode[k] for k in ("id", "name", "measure", "story")}
                        | episode_stats(reference, peak_index))

    try:
        daily, daily_meta = fetch_daily_closes(yahoo, http_get=http_get, now=now,
                                               start=now.date() - timedelta(days=2 * 366))
    except StockDataError:
        daily, daily_meta = [], {"candles": []}
    # The candle structure needs only a few months, so it is shown even when the phase cannot be computed.
    structure = market_structure(daily_meta["candles"], lookback=180 if is_crypto else 126) if daily else None
    try:
        phase = cycle_phase([close for _, close in daily], year_days=365 if is_crypto else 252)
    except ValueError:
        phase = None
        notes.append("No se pudo calcular la fase del ciclo (falta al menos un año de precios diarios).")
    if phase and structure and phase["phase"] == "Posible suelo" and structure["last_low_label"] == "HL":
        phase["text"] += " Además ya marcó un mínimo más alto (HL): la señal de suelo es más firme."

    current.pop("peak_index")
    return {
        "symbol": yahoo, "label": label, "name": meta.get("name") or label,
        "currency": meta.get("currency"), "is_crypto": is_crypto,
        "current": current, "episodes": episodes, "phase": phase, "structure": structure,
        "price_history": [{"date": day.isoformat(), "close": round(close, 2 if close >= 1 else 6)}
                          for day, close in series[-PRICE_HISTORY_WEEKS:]],
        "news": fetch_news(label, http_get=http_get),
        "notes": notes, "mode": "paper", "live_trading_authorized": False,
    }
