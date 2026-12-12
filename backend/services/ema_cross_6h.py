"""EMA 5/21 cross toward EMA 55, 6h, v1 simulator (pre-registered, PAPER research only).

Implements ``docs/research/ema-cross-6h-v1-preregistration.md``
(config ``EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1``) without changing it.

* Rules: entry on a closed-candle EMA 5/21 cross with the close on the far side
  of the EMA 55, only when flat. Exits checked at every close after the entry
  fill, first match wins: target (EMA 55), stop (EMA 13), opposite cross.
  Every decision taken at close ``t`` is filled at the open of ``t+1``.
* Costs, liquidation and the end-of-period valuation reuse the constants of the
  daily trend v1 module, so they are identical by construction.
* All money arithmetic uses ``Decimal`` in a fixed context. The simulator
  writes an event ledger that ``reconcile_sleeve_ledger`` replays
  independently against the input candles and funding.
* Risk metrics use daily equity (the 18:00 UTC candle close of each day), via
  the v1 ``portfolio_metrics`` function, so results compare directly with v1.

Nothing here is used by the dashboard, the PAPER ledger or the MCP server.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
from typing import Callable

from services.binance_vision_intraday import BAR_MS
from services.trend_long_short import (
    CAPITAL, FEE_RATE, MAINTENANCE_MARGIN, SLIPPAGE_RATE, GATES as V1_GATES,
    TrendSimulationError, _CONTEXT, _sign, portfolio_metrics,
)

CONFIG_ID = "EMACROSS-BTCETH-PERP-6H-EMA5-21-T55-S13-v1"
SYMBOLS = ("BTCUSDT", "ETHUSDT")
FAST, STOP, SLOW, TARGET = 5, 13, 21, 55
EMA_PERIODS = (FAST, STOP, SLOW, TARGET)
DATA_START = date(2020, 1, 1)
SEGMENTS = {
    "development": (date(2020, 7, 1), date(2023, 12, 31)),
    "holdout": (date(2024, 1, 1), date(2026, 11, 30)),
}
WARMUP_BARS = 3 * TARGET  # every EMA has > 3x its period before the first decision
DAY_MS = 86_400_000
GATES = {
    "minimum_sharpe": V1_GATES["minimum_sharpe"],
    "maximum_drawdown": V1_GATES["maximum_drawdown"],
    "maximum_drawdown_vs_buy_and_hold": V1_GATES["maximum_drawdown_vs_buy_and_hold"],
    "minimum_trades": 30,
    "positive_year_fraction": V1_GATES["positive_year_fraction"],
}


class EmaCrossSimulationError(TrendSimulationError):
    """Raised when inputs cannot support a fail-closed simulation."""


def _iso(open_time: int) -> str:
    return datetime.fromtimestamp(open_time / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _day_start_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def ema_series(closes: list, period: int) -> list:
    """Recursive EMA, multiplier 2/(n+1), seeded with the first close (as indicators/ema.py)."""
    if not closes:
        return []
    with localcontext(_CONTEXT):
        multiplier = Decimal(2) / Decimal(period + 1)
        result = [closes[0]]
        for price in closes[1:]:
            result.append((price - result[-1]) * multiplier + result[-1])
    return result


def indicators(closes: list) -> dict:
    return {period: ema_series(closes, period) for period in EMA_PERIODS}


def ema_cross_decider(allow_short: bool) -> Callable:
    """Pre-registered rule. Returns ``(target_quantity or None, info or None)``."""
    def decide(ind, closes, index, equity, quantity):
        close = closes[index]
        e5, e13, e21, e55 = (ind[p][index] for p in (FAST, STOP, SLOW, TARGET))
        with localcontext(_CONTEXT):
            if quantity > 0:
                if close >= e55:
                    return Decimal("0"), {"action": "exit", "reason": "target"}
                if close < e13:
                    return Decimal("0"), {"action": "exit", "reason": "stop"}
                if e5 < e21:
                    return Decimal("0"), {"action": "exit", "reason": "opposite_cross"}
                return None, None
            if quantity < 0:
                if close <= e55:
                    return Decimal("0"), {"action": "exit", "reason": "target"}
                if close > e13:
                    return Decimal("0"), {"action": "exit", "reason": "stop"}
                if e5 > e21:
                    return Decimal("0"), {"action": "exit", "reason": "opposite_cross"}
                return None, None
            if index < 1:
                return None, None
            p5, p21 = ind[FAST][index - 1], ind[SLOW][index - 1]
            if p5 <= p21 and e5 > e21 and close < e55:
                return equity / close, {"action": "entry", "reason": "cross_up_below_ema55", "direction": "LONG"}
            if allow_short and p5 >= p21 and e5 < e21 and close > e55:
                return -equity / close, {"action": "entry", "reason": "cross_down_above_ema55", "direction": "SHORT"}
        return None, None
    return decide


def buy_and_hold_decider() -> Callable:
    state = {"entered": False}

    def decide(ind, closes, index, equity, quantity):
        if not state["entered"]:
            state["entered"] = True
            with localcontext(_CONTEXT):
                return equity / closes[index], {"action": "entry", "reason": "buy_and_hold", "direction": "LONG"}
        return None, None
    return decide


def _period_indexes(candles: list, start: date, end: date) -> tuple:
    positions = {candle.open_time: i for i, candle in enumerate(candles)}
    first = positions.get(_day_start_ms(start))
    last = positions.get(_day_start_ms(end) + DAY_MS - BAR_MS)
    if first is None or last is None:
        raise EmaCrossSimulationError("El periodo no está cubierto por las velas de 6h")
    if last - first + 1 != (_day_start_ms(end) + DAY_MS - _day_start_ms(start)) // BAR_MS:
        raise EmaCrossSimulationError("Faltan velas de 6h dentro del periodo")
    if first < WARMUP_BARS:
        raise EmaCrossSimulationError("Faltan velas de calentamiento antes del periodo")
    return first, last


def simulate_sleeve(candles: list, funding: list, start: date, end: date,
                    capital: Decimal, decide: Callable) -> dict:
    """Simulate one sleeve over ``[start, end]`` (6h candles) and return its ledger."""
    first, last = _period_indexes(candles, start, end)
    closes = [candle.close for candle in candles]
    ind = indicators(closes)
    funding_by_bar: dict = {}
    for event in funding:
        funding_by_bar.setdefault(event.time // BAR_MS, []).append(event)

    cash, quantity, liquidated = capital, Decimal("0"), False
    events, bars, decisions = [], [], []
    pending, info = decide(ind, closes, first - 1, capital, quantity)
    if pending is not None:
        decisions.append({"decision_time": _iso(candles[first - 1].open_time),
                          "target_quantity": str(pending), **info})

    with localcontext(_CONTEXT):
        for index in range(first, last + 1):
            candle = candles[index]
            stamp = _iso(candle.open_time)
            bar_events = funding_by_bar.get(candle.open_time // BAR_MS, [])

            def charge(event):
                nonlocal cash
                amount = quantity * candle.open * event.rate
                cash -= amount
                events.append({"bar": stamp, "type": "funding", "time": event.time, "rate": str(event.rate),
                               "quantity": str(quantity), "mark": str(candle.open), "amount": str(amount)})

            for event in (e for e in bar_events if e.time == candle.open_time):
                charge(event)
            if pending is not None and not liquidated:
                delta = pending - quantity
                if delta != 0:
                    price = candle.open * (1 + SLIPPAGE_RATE if delta > 0 else 1 - SLIPPAGE_RATE)
                    fee = abs(delta) * price * FEE_RATE
                    cash -= delta * price + fee
                    previous, quantity = quantity, quantity + delta
                    events.append({"bar": stamp, "type": "fill", "quantity_delta": str(delta),
                                   "price": str(price), "fee": str(fee), "from_quantity": str(previous),
                                   "to_quantity": str(quantity), "reason": info["reason"]})
            pending, info = None, None
            for event in (e for e in bar_events if e.time != candle.open_time):
                charge(event)
            if quantity != 0:
                worst = candle.low if quantity > 0 else candle.high
                if cash + quantity * worst <= MAINTENANCE_MARGIN * abs(quantity) * worst:
                    price = -cash / quantity
                    events.append({"bar": stamp, "type": "liquidation", "quantity_delta": str(-quantity),
                                   "price": str(price), "from_quantity": str(quantity), "to_quantity": "0",
                                   "reason": "liquidation"})
                    cash, quantity, liquidated = Decimal("0"), Decimal("0"), True
            equity = cash + quantity * candle.close
            if index == last and quantity != 0:
                exit_price = candle.close * (1 - SLIPPAGE_RATE if quantity > 0 else 1 + SLIPPAGE_RATE)
                equity = cash + quantity * exit_price - abs(quantity) * exit_price * FEE_RATE
            bars.append({"bar": stamp, "open_time": candle.open_time, "close": str(candle.close),
                         "cash": str(cash), "quantity": str(quantity), "equity": str(equity)})
            if index < last and not liquidated:
                pending, info = decide(ind, closes, index, equity, quantity)
                if pending is not None:
                    decisions.append({"decision_time": stamp, "target_quantity": str(pending), **info})

    daily = [{"day": _iso(row["open_time"])[:10], "equity": row["equity"]}
             for row in bars if row["open_time"] % DAY_MS == DAY_MS - BAR_MS]
    trades = extract_trades(events, bars)
    return {
        "initial_capital": str(capital), "events": events, "bars": bars, "daily": daily,
        "decisions": decisions, "trades": trades, "liquidated": liquidated,
        "fees": str(sum((Decimal(e["fee"]) for e in events if e["type"] == "fill"), Decimal("0"))),
        "funding_paid": str(sum((Decimal(e["amount"]) for e in events if e["type"] == "funding"), Decimal("0"))),
    }


def extract_trades(events: list, bars: list) -> list:
    """Round trips: entry fill to exit fill, liquidation or end-of-period valuation."""
    trades, current = [], None
    with localcontext(_CONTEXT):
        for event in events:
            if event["type"] == "funding":
                if current is not None:
                    current["funding"] += Decimal(event["amount"])
                continue
            before, after = Decimal(event["from_quantity"]), Decimal(event["to_quantity"])
            if before == 0 and after != 0:
                current = {"direction": "LONG" if after > 0 else "SHORT", "quantity": after,
                           "entry_bar": event["bar"], "entry_price": Decimal(event["price"]),
                           "fees": Decimal(event["fee"]), "funding": Decimal("0")}
            elif before != 0 and after == 0 and current is not None:
                fee = Decimal(event.get("fee", "0"))
                trades.append(_close_trade(current, event["bar"], Decimal(event["price"]), fee, event["reason"]))
                current = None
            else:
                raise EmaCrossSimulationError(f"{event['bar']}: cambio de posición fuera de las reglas")
        if current is not None:
            last = bars[-1]
            quantity = current["quantity"]
            price = Decimal(last["close"]) * (1 - SLIPPAGE_RATE if quantity > 0 else 1 + SLIPPAGE_RATE)
            trades.append(_close_trade(current, last["bar"], price, abs(quantity) * price * FEE_RATE,
                                       "end_of_period"))
    return trades


def _close_trade(trade: dict, bar: str, price: Decimal, fee: Decimal, reason: str) -> dict:
    gross = trade["quantity"] * (price - trade["entry_price"])
    fees = trade["fees"] + fee
    net = gross - fees - trade["funding"]
    return {"direction": trade["direction"], "entry_bar": trade["entry_bar"], "exit_bar": bar,
            "entry_price": str(trade["entry_price"]), "exit_price": str(price),
            "quantity": str(trade["quantity"]), "exit_reason": reason, "gross_pnl": str(gross),
            "fees": str(fees), "funding": str(trade["funding"]), "net_pnl": str(net)}


def reconcile_sleeve_ledger(ledger: dict, candles: list, funding: list) -> dict:
    """Replay a sleeve ledger against the raw inputs. Raises on any mismatch."""
    by_bar = {_iso(candle.open_time): candle for candle in candles}
    if not ledger["bars"]:
        raise EmaCrossSimulationError("Ledger sin velas")
    period = [row["bar"] for row in ledger["bars"]]
    if any(bar not in by_bar for bar in period):
        raise EmaCrossSimulationError("Ledger con velas fuera de los datos")
    first_ms = by_bar[period[0]].open_time
    end_ms = by_bar[period[-1]].open_time + BAR_MS
    if (end_ms - first_ms) // BAR_MS != len(period):
        raise EmaCrossSimulationError("Ledger con huecos de velas")
    expected_funding = sorted((e.time, str(e.rate)) for e in funding if first_ms <= e.time < end_ms)
    recorded_funding = sorted((e["time"], e["rate"]) for e in ledger["events"] if e["type"] == "funding")
    if expected_funding != recorded_funding:
        raise EmaCrossSimulationError("Los eventos de funding del ledger no coinciden uno a uno con los datos")
    events_by_bar: dict = {}
    for event in ledger["events"]:
        events_by_bar.setdefault(event["bar"], []).append(event)
    if set(events_by_bar) - set(period):
        raise EmaCrossSimulationError("Ledger con eventos fuera del periodo")
    cash, quantity, liquidated = Decimal(ledger["initial_capital"]), Decimal("0"), False
    with localcontext(_CONTEXT):
        for position, row in enumerate(ledger["bars"]):
            candle = by_bar[row["bar"]]
            if Decimal(row["close"]) != candle.close:
                raise EmaCrossSimulationError(f"{row['bar']}: cierre no coincide con los datos")
            stage = 0  # open funding, fill, later funding, liquidation
            for event in events_by_bar.get(row["bar"], []):
                kind = event["type"]
                if kind == "funding":
                    if not candle.open_time <= event["time"] < candle.open_time + BAR_MS:
                        raise EmaCrossSimulationError(f"{row['bar']}: funding asignado a otra vela")
                    event_stage = 0 if event["time"] == candle.open_time else 2
                elif kind == "fill":
                    event_stage = 1
                    if liquidated:
                        raise EmaCrossSimulationError(f"{row['bar']}: operación tras una liquidación")
                elif kind == "liquidation":
                    event_stage = 3
                else:
                    raise EmaCrossSimulationError(f"{row['bar']}: evento desconocido")
                if event_stage < stage:
                    raise EmaCrossSimulationError(f"{row['bar']}: orden de eventos inválido")
                stage = event_stage
                if kind == "funding":
                    if Decimal(event["quantity"]) != quantity or Decimal(event["mark"]) != candle.open:
                        raise EmaCrossSimulationError(f"{row['bar']}: base del funding incorrecta")
                    amount = quantity * candle.open * Decimal(event["rate"])
                    if amount != Decimal(event["amount"]):
                        raise EmaCrossSimulationError(f"{row['bar']}: importe de funding incorrecto")
                    cash -= amount
                elif kind == "fill":
                    delta = Decimal(event["quantity_delta"])
                    if Decimal(event["from_quantity"]) != quantity:
                        raise EmaCrossSimulationError(f"{row['bar']}: posición previa del fill incorrecta")
                    if not (quantity == 0 or quantity + delta == 0):
                        raise EmaCrossSimulationError(f"{row['bar']}: solo se permiten entradas desde plano y salidas a plano")
                    expected_price = candle.open * (1 + SLIPPAGE_RATE if delta > 0 else 1 - SLIPPAGE_RATE)
                    if Decimal(event["price"]) != expected_price:
                        raise EmaCrossSimulationError(f"{row['bar']}: precio de ejecución fuera del modelo")
                    fee = abs(delta) * expected_price * FEE_RATE
                    if Decimal(event["fee"]) != fee:
                        raise EmaCrossSimulationError(f"{row['bar']}: comisión fuera del modelo")
                    cash -= delta * expected_price + fee
                    quantity += delta
                    if Decimal(event["to_quantity"]) != quantity:
                        raise EmaCrossSimulationError(f"{row['bar']}: posición resultante del fill incorrecta")
                else:
                    worst = candle.low if quantity > 0 else candle.high
                    if quantity == 0 or not (cash + quantity * worst <= MAINTENANCE_MARGIN * abs(quantity) * worst):
                        raise EmaCrossSimulationError(f"{row['bar']}: liquidación no justificada")
                    cash, quantity, liquidated = Decimal("0"), Decimal("0"), True
            if Decimal(row["cash"]) != cash or Decimal(row["quantity"]) != quantity:
                raise EmaCrossSimulationError(f"{row['bar']}: caja o posición no reconcilian")
            equity = cash + quantity * candle.close
            if position == len(ledger["bars"]) - 1 and quantity != 0:
                exit_price = candle.close * (1 - SLIPPAGE_RATE if quantity > 0 else 1 + SLIPPAGE_RATE)
                equity = cash + quantity * exit_price - abs(quantity) * exit_price * FEE_RATE
            if Decimal(row["equity"]) != equity:
                raise EmaCrossSimulationError(f"{row['bar']}: equity no reconcilia")
    return {"status": "RECONCILED", "bars": len(ledger["bars"]), "events": len(ledger["events"])}


def trade_stats(trades: list) -> dict:
    with localcontext(_CONTEXT):
        nets = [Decimal(t["net_pnl"]) for t in trades]
        reasons: dict = {}
        for trade in trades:
            reasons[trade["exit_reason"]] = reasons.get(trade["exit_reason"], 0) + 1

        def total(direction):
            return str(sum((Decimal(t["net_pnl"]) for t in trades if t["direction"] == direction), Decimal("0")))
        wins = sum(1 for value in nets if value > 0)
        return {
            "trades": len(trades), "wins": wins,
            "win_rate": None if not trades else str(Decimal(wins) / Decimal(len(trades))),
            "net_pnl": str(sum(nets, Decimal("0"))),
            "average_net_pnl": None if not trades else str(sum(nets, Decimal("0")) / Decimal(len(trades))),
            "long_net_pnl": total("LONG"), "short_net_pnl": total("SHORT"),
            "gross_pnl": str(sum((Decimal(t["gross_pnl"]) for t in trades), Decimal("0"))),
            "fees": str(sum((Decimal(t["fees"]) for t in trades), Decimal("0"))),
            "funding": str(sum((Decimal(t["funding"]) for t in trades), Decimal("0"))),
            "exit_reasons": reasons,
        }


def evaluate_gates(strategy: dict, benchmark: dict, trades: int, reconciliation_ok: bool) -> dict:
    def number(value):
        if value is None:
            return None
        parsed = Decimal(value)
        return parsed if parsed.is_finite() else None
    net = number(strategy["net_return"])
    sharpe, bh_sharpe = number(strategy["sharpe"]), number(benchmark["sharpe"])
    dd, bh_dd = number(strategy["max_drawdown"]), number(benchmark["max_drawdown"])
    yearly = [Decimal(v) for v in strategy["yearly_returns"].values()]
    need, out_of = GATES["positive_year_fraction"]
    positive = sum(1 for value in yearly if value > 0)
    criteria = [
        ("net_return_positive", strategy["net_return"], "> 0", net is not None and net > 0),
        ("minimum_sharpe", strategy["sharpe"], ">= 0.50", sharpe is not None and sharpe >= GATES["minimum_sharpe"]),
        ("sharpe_vs_buy_and_hold", [strategy["sharpe"], benchmark["sharpe"]], ">= buy & hold",
         sharpe is not None and bh_sharpe is not None and sharpe >= bh_sharpe),
        ("maximum_drawdown", [strategy["max_drawdown"], benchmark["max_drawdown"]],
         "<= 35% and <= 0.75 x buy & hold",
         dd is not None and bh_dd is not None and dd <= GATES["maximum_drawdown"]
         and dd <= GATES["maximum_drawdown_vs_buy_and_hold"] * bh_dd),
        ("minimum_trades", trades, ">= 30", trades >= GATES["minimum_trades"]),
        ("positive_calendar_years", f"{positive}/{len(yearly)}", ">= 2 of 3",
         bool(yearly) and positive * out_of >= need * len(yearly)),
        ("ledger_reconciled", reconciliation_ok, "RECONCILED", bool(reconciliation_ok)),
    ]
    rows = [{"name": n, "actual": a, "required": r, "passed": bool(p)} for n, a, r, p in criteria]
    passed = sum(1 for row in rows if row["passed"])
    return {"decision": "GO" if passed == len(rows) else "NO_GO", "criteria_passed": passed,
            "criteria_total": len(rows), "criteria": rows, "live_trading_authorized": False}


def run_segment(histories: dict, segment: str) -> dict:
    """Run the strategy, the long-only variant and buy & hold for one segment."""
    if segment not in SEGMENTS:
        raise EmaCrossSimulationError(f"Segmento desconocido: {segment}")
    if set(histories) != set(SYMBOLS):
        raise EmaCrossSimulationError("El universo debe ser exactamente BTCUSDT y ETHUSDT")
    start, end = SEGMENTS[segment]
    sleeve_capital = CAPITAL / 2
    results = {}
    for name, factory in (("long_short", lambda: ema_cross_decider(True)),
                          ("long_only", lambda: ema_cross_decider(False)),
                          ("buy_and_hold", buy_and_hold_decider)):
        sleeves, reconciliation = {}, {}
        for symbol in SYMBOLS:
            data = histories[symbol]
            ledger = simulate_sleeve(data["candles"], data["funding"], start, end, sleeve_capital, factory())
            try:
                reconciliation[symbol] = reconcile_sleeve_ledger(ledger, data["candles"], data["funding"])
            except TrendSimulationError as error:
                reconciliation[symbol] = {"status": "FAILED", "error": str(error)}
            sleeves[symbol] = ledger
        metrics = portfolio_metrics([sleeves[s] for s in SYMBOLS], CAPITAL)
        all_trades = [dict(trade, symbol=s) for s in SYMBOLS for trade in sleeves[s]["trades"]]
        results[name] = {
            "metrics": metrics, "sleeves": sleeves, "reconciliation": reconciliation,
            "trade_stats": trade_stats(all_trades),
            "trade_stats_by_symbol": {s: trade_stats(sleeves[s]["trades"]) for s in SYMBOLS},
            "liquidations": [s for s in SYMBOLS if sleeves[s]["liquidated"]],
        }
    strategy = results["long_short"]
    reconciled = all(r["status"] == "RECONCILED"
                     for result in results.values() for r in result["reconciliation"].values())
    decision = evaluate_gates(strategy["metrics"], results["buy_and_hold"]["metrics"],
                              strategy["trade_stats"]["trades"], reconciled)
    if segment != "holdout":
        decision = {**decision, "decision": f"INFORMATIONAL_{decision['decision']}",
                    "note": "Development segment: informational only; never used to change these rules."}
    return {
        "config_id": CONFIG_ID, "segment": segment, "period": [str(start), str(end)],
        "mode": "paper", "decision": decision, "results": results,
        "assumptions": {"fee_rate": str(FEE_RATE), "slippage_rate": str(SLIPPAGE_RATE),
                        "maintenance_margin": str(MAINTENANCE_MARGIN), "capital": str(CAPITAL),
                        "ema_periods": list(EMA_PERIODS), "interval": "6h", "warmup_bars": WARMUP_BARS,
                        "sizing": "1.0x sleeve equity / decision close", "minimum_trades": GATES["minimum_trades"]},
    }
