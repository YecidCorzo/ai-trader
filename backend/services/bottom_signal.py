"""Bottom entry for "Mi plan": RSI divergence, confirmation and the price coming back (PAPER only).

The idea, on completed DAILY candles:
  1. the price makes a lower low while the RSI makes a higher low (the fall is losing strength),
  2. a strong rise leaves a gap between candles (fair value gap): buyers are really there,
  3. the entry waits at the top edge of that gap, with the stop under the low and the target at the
     last high before the low.
It is one more reference, not an oracle: ``track_record`` replays the same rules over the market's own
history, costs included and without looking ahead, and ``decide`` refuses entries where they lost money.
"""
from __future__ import annotations

try:
    from backend.indicators.rsi import calculate_rsi_series
except ImportError:
    from indicators.rsi import calculate_rsi_series

PIVOT = 3                # a low is confirmed when 3 candles on each side stay above it
MIN_GAP, MAX_GAP = 5, 60 # candles between the two lows of a divergence
RSI_WEAK = 40            # the first low must come from real weakness
RSI_RISE = 2             # and the second RSI low must be clearly higher
CONFIRM_WITHIN = 20      # candles after the low for the confirmation to appear
ORDER_LIFE = 15          # candles the entry order stays valid
FRESH = 3                # an entry filled more than 3 candles ago is already late
MAX_HOLD = 60            # the replay closes a trade after 60 candles
MIN_REWARD = 1.0         # the target must be worth at least what is risked
ROUND_TRIP_COST = 0.002  # 0.1% to buy and 0.1% to sell
MIN_CASES = 5            # fewer past cases than this prove nothing


def _es(value, digits=2):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _price(value):
    return _es(value, 2 if value >= 20 else 4 if value >= 1 else 6)


def _rp(value):
    return round(value, 2 if value >= 20 else 4 if value >= 1 else 6)


def _day(candle) -> str:
    return candle.day.isoformat()[:10]


def _atr(candles, end, n=14):
    start = max(1, end - n + 1)
    ranges = [max(candles[i].high - candles[i].low, abs(candles[i].high - candles[i - 1].close),
                  abs(candles[i].low - candles[i - 1].close)) for i in range(start, end + 1)]
    return sum(ranges) / len(ranges) if ranges else 0.0


def find_divergences(candles: list) -> list:
    """Pairs (first low, second low): lower price, higher RSI. Known only PIVOT candles after the second."""
    rsi = calculate_rsi_series([c.close for c in candles])
    lows = [i for i in range(PIVOT, len(candles) - PIVOT)
            if candles[i].low < min(c.low for c in candles[i - PIVOT:i])
            and candles[i].low <= min(c.low for c in candles[i + 1:i + PIVOT + 1])]
    out = []
    for position, second in enumerate(lows):
        for first in reversed(lows[:position]):
            if second - first > MAX_GAP:
                break
            if second - first < MIN_GAP or rsi[first] is None or candles[first].low <= candles[second].low:
                continue
            if (rsi[first] < RSI_WEAK and rsi[second] >= rsi[first] + RSI_RISE
                    and candles[second].low <= min(c.low for c in candles[first:second])):
                out.append({"first": first, "second": second, "rsi_first": rsi[first], "rsi_second": rsi[second]})
            break
    return out


def follow(candles: list, divergence: dict) -> dict:
    """What happened after one divergence, candle by candle, using only what was known at each moment."""
    first, second = divergence["first"], divergence["second"]
    last, floor = len(candles) - 1, candles[second].low
    base = {**divergence, "floor": floor, "state": "vigilar"}
    known = second + PIVOT

    gap = None
    for k in range(second + 2, min(last, second + CONFIRM_WITHIN) + 1):
        if candles[k].low < floor:
            return {**base, "state": "anulada", "end": k}
        if gap is None:
            size = candles[k].low - candles[k - 2].high
            if size > 0.1 * _atr(candles, k) and candles[k - 1].close > candles[k - 1].open:
                gap = {"low": candles[k - 2].high, "high": candles[k].low, "index": k}
        if gap and k >= known:
            break
    if gap is None:
        return {**base, "state": "caducada", "end": second + CONFIRM_WITHIN} if last > second + CONFIRM_WITHIN else base

    ready = max(gap["index"], known)
    entry = gap["high"]
    stop = floor - 0.25 * _atr(candles, ready)
    target = max(c.high for c in candles[first:second + 1])
    risk = entry - stop          # planned risk: results are always measured against it
    reward = (target - entry) / risk
    base.update(gap=gap, ready=ready, entry=entry, stop=stop, target=target, reward=reward)
    if reward < MIN_REWARD:
        return {**base, "state": "sin_ventaja", "end": ready}

    if max(c.high for c in candles[second + 1:ready + 1]) >= target:
        return {**base, "state": "se_fue", "end": ready}

    fill = None
    for m in range(ready + 1, min(last, ready + ORDER_LIFE) + 1):
        c = candles[m]
        if c.open <= stop:
            return {**base, "state": "anulada", "end": m}
        if c.low <= entry:
            fill = m
            base["entry"] = min(c.open, entry)
            break
        if c.high >= target:
            return {**base, "state": "se_fue", "end": m}
    if fill is None:
        return {**base, "state": "caducada" if last > ready + ORDER_LIFE else "orden",
                "end": min(last, ready + ORDER_LIFE)}
    base["fill"] = fill
    base["reward"] = (target - base["entry"]) / risk

    for m in range(fill, min(last, fill + MAX_HOLD) + 1):
        c = candles[m]
        price = None
        if c.low <= stop:                         # stop first when one candle touches both
            price = c.open if m > fill and c.open < stop else stop
        elif m > fill and c.high >= target:       # on the entry candle the order of events is unknown
            price = target
        elif m == fill + MAX_HOLD:
            price = c.close
        if price is not None:
            cost = ROUND_TRIP_COST * base["entry"]
            return {**base, "state": "cerrada", "end": m, "exit": price,
                    "result_r": (price - base["entry"] - cost) / risk}
    return {**base, "state": "abierta", "end": last}


def track_record(candles: list) -> dict:
    """The same rules replayed over the whole history of this market, one trade at a time."""
    results, busy_until, open_now = [], -1, 0
    for divergence in find_divergences(candles):
        trade = follow(candles, divergence)
        if "fill" not in trade or trade["fill"] <= busy_until:
            continue
        busy_until = trade["end"]
        if trade["state"] == "cerrada":
            results.append(trade["result_r"])
        else:
            open_now += 1
    return _summary(results, _day(candles[0]) if candles else None, "este mercado", open_now)


def pooled_record(records: list) -> dict:
    """All the markets on the list together: the setup is rare, so one market alone often proves nothing."""
    results = [r for record in records for r in record["results"]]
    since = min((record["since"] for record in records if record["since"]), default=None)
    return _summary(results, since, "tu lista", sum(record["open"] for record in records))


def _summary(results: list, since: str | None, where: str, open_now: int) -> dict:
    n = len(results)
    wins = sum(r > 0 for r in results)
    average = sum(results) / n if n else None
    if n < MIN_CASES:
        verdict = "pocos"
        text = (f"Desde {since} solo hubo {n} {'caso cerrado' if n == 1 else 'casos cerrados'} en {where}: "
                "muy pocos para saber si funciona. Trátalo como «en prueba».")
    else:
        verdict = "favor" if average > 0 else "contra"
        text = (f"Desde {since} hubo {n} casos en {where}: ganaron {wins} y perdieron {n - wins}. Por cada 100 "
                f"arriesgados, {'ganó' if average > 0 else 'perdió'} {abs(average) * 100:.0f} de media, costes incluidos. "
                + ("Va a favor, pero el pasado no garantiza el futuro." if average > 0
                   else "Aquí esta señal no ha funcionado."))
    return {"since": since, "cases": n, "wins": wins, "average_r": round(average, 2) if n else None,
            "open": open_now, "results": results, "verdict": verdict, "text": text}


def current_signal(candles: list) -> dict:
    """The newest setup that is still alive today, or none."""
    last = len(candles) - 1
    for divergence in reversed(find_divergences(candles)):
        setup = follow(candles, divergence)
        if setup["state"] not in ("vigilar", "orden", "abierta"):
            continue
        state = setup["state"]
        if state == "abierta":
            risk = setup["entry"] - setup["stop"]
            fresh = last - setup["fill"] < FRESH and candles[last].close <= setup["entry"] + 0.25 * risk
            state = "entrada" if fresh else "tarde"
        out = {"state": state, "low_date": _day(candles[setup["second"]]), "floor": _rp(setup["floor"]),
               "divergence": {"first_date": _day(candles[setup["first"]]), "first_price": _rp(candles[setup["first"]].low),
                              "second_price": _rp(setup["floor"]), "first_rsi": round(setup["rsi_first"], 1),
                              "second_rsi": round(setup["rsi_second"], 1)}}
        if "gap" in setup:
            out.update(entry=_rp(setup["entry"]), stop=_rp(setup["stop"]), target=_rp(setup["target"]),
                       reward=round(setup["reward"], 1), gap_date=_day(candles[setup["gap"]["index"]]),
                       risk_pct=round((1 - setup["stop"] / setup["entry"]) * 100, 1))
        return out
    return {"state": "nada"}


LABELS = {"entrar": "🟢 ENTRADA DE SUELO", "orden": "🔵 PREPARA LA ORDEN", "vigilar": "🟡 VIGILAR",
          "esperar": "⚪ ESPERAR"}


def decide(estimate: dict, signal: dict, record: dict, wind: str | None = None) -> dict:
    """Everything the AI looks at for one market, put together into a single verdict."""
    state = signal.get("state", "nada")
    zone = estimate["zone"]
    in_zone = estimate["inside"] or (state != "nada" and signal["floor"] <= zone["high"] * 1.03)
    has_divergence, confirmed = state != "nada", state in ("orden", "entrada", "tarde")
    checks = [
        {"name": "Tocó su zona probable de fondo", "ok": in_zone},
        *estimate["signs"],
        {"name": "Divergencia: el precio baja pero el RSI ya sube", "ok": has_divergence},
        {"name": "Confirmación: subida fuerte que deja un hueco", "ok": confirmed},
        {"name": "El precio volvió al hueco", "ok": state in ("entrada", "tarde")},
        {"name": "La Fed no sopla en contra", "ok": None if wind is None else wind != "en contra"},
        {"name": "La señal funcionó en el pasado",
         "ok": None if record["verdict"] == "pocos" else record["verdict"] == "favor"},
    ]
    # A real fall from the year's high also counts: after the rebound the price may already be off its zone.
    near_bottom = in_zone or estimate["signs_ok"] >= 2 or estimate.get("from_year_high_pct", 0) <= -20
    blocks = []
    if record["verdict"] == "contra":
        blocks.append("la señal ha perdido dinero en el pasado")
    if not near_bottom:
        blocks.append("todavía no parece un suelo")
    if wind == "en contra" and not in_zone:
        blocks.append("la Fed sopla en contra y no ha tocado su zona de fondo")
    if estimate["status"] == "cara":
        blocks.append("está cara")

    if state == "entrada" and not blocks:
        verdict = "entrar"
        text = (f"Señales de suelo confirmadas. Entrada cerca de {_price(signal['entry'])}, stop en "
                f"{_price(signal['stop'])} y objetivo en {_price(signal['target'])}.")
    elif state == "orden" and not blocks:
        verdict = "orden"
        waiting = ("el precio ya volvió, así que la orden se ejecutaría enseguida"
                   if estimate["last"] <= signal["entry"] else "falta que el precio vuelva")
        text = (f"Hay divergencia y confirmación; {waiting}. Orden límite en {_price(signal['entry'])}, "
                f"stop en {_price(signal['stop'])} y objetivo en {_price(signal['target'])}.")
    elif state in ("entrada", "orden"):
        verdict, text = "vigilar", "Hay patrón de entrada, pero la IA no lo aprueba: " + "; ".join(blocks) + "."
    elif state == "tarde":
        verdict, text = "esperar", (f"La entrada fue en {_price(signal['entry'])} y ya pasó: no persigas el precio. "
                                    "Espera a la siguiente.")
    elif state == "vigilar":
        verdict, text = "vigilar", ("La caída pierde fuerza (divergencia), pero falta la confirmación: aún puede seguir "
                                    f"bajando. Si cae de {_price(signal['floor'])}, la señal se anula.")
    elif estimate["inside"]:
        verdict, text = "vigilar", "Está en su zona de fondo, pero todavía no hay señal de que los compradores vuelvan."
    else:
        verdict, text = "esperar", "Todavía no hay señal de suelo."
    return {"verdict": verdict, "label": LABELS[verdict], "text": text, "checks": checks,
            "ok": sum(c["ok"] is True for c in checks), "total": sum(c["ok"] is not None for c in checks),
            "signal": signal, "record": record, "unproven": record["verdict"] == "pocos"}
