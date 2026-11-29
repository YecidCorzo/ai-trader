"""Daily trend long/short v1 simulator (pre-registered, PAPER research only).

Implements ``docs/research/trend-long-short-daily-v1-preregistration.md``
(config ``TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1``) without changing it.
All money arithmetic uses ``Decimal`` in a fixed context. The simulator writes
an event ledger that ``reconcile_sleeve_ledger`` replays independently against
the input candles and funding.

Implementation details the pre-registration leaves open, fixed here before any
data was retrieved:

* Funding at 00:00 UTC applies to the position held before that day's open fill.
  Later funding events that day apply to the position after the fill. The
  notional of every funding event uses that day's open price.
* Liquidation: an open sleeve is liquidated when its equity at the day's worst
  price (low for LONG, high for SHORT) is at or below a 0.5% maintenance
  margin. The forced close price is set where equity becomes zero, so the whole
  sleeve is lost. A liquidated sleeve stays flat.
* Each sleeve's last-day equity is net liquidation: closing at the close with
  adverse slippage and the exit fee.
* Volatility uses the sample standard deviation (n-1) of 30 log returns.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext, Context, ROUND_HALF_EVEN
from datetime import date, datetime, timezone
from typing import Callable

CONFIG_ID = "TREND-LS-BTCETH-PERP-1D-SMA50-100-200-VT20-v1"
SYMBOLS = ("BTCUSDT", "ETHUSDT")
LOOKBACKS = (50, 100, 200)
VOL_WINDOW = 30
TARGET_VOL = Decimal("0.20")
MAX_LEVERAGE = Decimal("1.0")
REBALANCE_BAND = Decimal("0.25")
FEE_RATE = Decimal("0.001")
SLIPPAGE_RATE = Decimal("0.0005")
MAINTENANCE_MARGIN = Decimal("0.005")
CAPITAL = Decimal("10000")
DAYS_PER_YEAR = 365
DAY_MS = 86_400_000

# data.binance.vision monthly USDT-M files start in 2020-01 (verified
# 2026-11-28). The pre-registered development start (2020-07-01) leaves only
# 182 warm-up days, fewer than the 200 that SMA-200 needs, so the
# informational development segment starts at the first day that has a full
# warm-up. The hold-out is unchanged. See docs/TREND_LONG_SHORT_V1.md.
SEGMENTS = {
    "development": (date(2020, 7, 19), date(2023, 12, 31)),
    "holdout": (date(2024, 1, 1), date(2026, 11, 27)),
}
DATA_START = date(2020, 1, 1)  # first monthly file published for both perpetuals

GATES = {
    "minimum_sharpe": Decimal("0.50"),
    "maximum_drawdown": Decimal("0.35"),
    "maximum_drawdown_vs_buy_and_hold": Decimal("0.75"),
    "minimum_direction_changes": 10,
    "positive_year_fraction": (2, 3),
}

_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN)


class TrendSimulationError(ValueError):
    """Raised when inputs cannot support a fail-closed simulation."""


def _day(open_time: int) -> date:
    return datetime.fromtimestamp(open_time / 1000, timezone.utc).date()


@dataclass(frozen=True)
class Signal:
    direction: int  # +1 LONG, -1 SHORT
    votes: tuple
    annual_vol: Decimal
    leverage: Decimal


def trend_signal(closes: list, index: int) -> Signal:
    """Signal at close ``index`` using only closes up to and including it."""
    if index < max(LOOKBACKS) - 1 or index < VOL_WINDOW:
        raise TrendSimulationError("Historia insuficiente para el calentamiento")
    with localcontext(_CONTEXT):
        votes = []
        close = closes[index]
        for lookback in LOOKBACKS:
            window = closes[index - lookback + 1:index + 1]
            sma = sum(window, Decimal("0")) / Decimal(lookback)
            votes.append(1 if close > sma else -1)
        returns = [
            (closes[k] / closes[k - 1]).ln()
            for k in range(index - VOL_WINDOW + 1, index + 1)
        ]
        mean = sum(returns, Decimal("0")) / Decimal(VOL_WINDOW)
        variance = sum(((r - mean) ** 2 for r in returns), Decimal("0")) / Decimal(VOL_WINDOW - 1)
        annual_vol = variance.sqrt() * Decimal(DAYS_PER_YEAR).sqrt()
        leverage = MAX_LEVERAGE if annual_vol == 0 else min(MAX_LEVERAGE, TARGET_VOL / annual_vol)
    return Signal(1 if sum(votes) > 0 else -1, tuple(votes), annual_vol, leverage)


def _sign(value: Decimal) -> int:
    return (value > 0) - (value < 0)


def trend_decider(allow_short: bool):
    def decide(closes, index, equity, quantity):
        signal = trend_signal(closes, index)
        direction = signal.direction if (allow_short or signal.direction > 0) else 0
        with localcontext(_CONTEXT):
            target = Decimal(direction) * equity * signal.leverage / closes[index]
            if quantity == 0 or _sign(target) != _sign(quantity):
                return (target if target != quantity else None), signal
            if abs(target - quantity) > REBALANCE_BAND * abs(target):
                return target, signal
        return None, signal
    return decide


def buy_and_hold_decider():
    state = {"entered": False}

    def decide(closes, index, equity, quantity):
        if not state["entered"]:
            state["entered"] = True
            with localcontext(_CONTEXT):
                return equity * MAX_LEVERAGE / closes[index], None
        return None, None
    return decide


def simulate_sleeve(candles: list, funding: list, start: date, end: date,
                    capital: Decimal, decide: Callable) -> dict:
    """Simulate one sleeve over ``[start, end]`` and return its ledger."""
    days = [_day(candle.open_time) for candle in candles]
    try:
        first, last = days.index(start), days.index(end)
    except ValueError:
        raise TrendSimulationError("El periodo no está cubierto por las velas") from None
    if first < max(LOOKBACKS):
        raise TrendSimulationError("Faltan velas de calentamiento antes del periodo")
    closes = [candle.close for candle in candles]
    funding_by_day: dict = {}
    for event in funding:
        funding_by_day.setdefault(event.time // DAY_MS, []).append(event)

    cash, quantity, liquidated = capital, Decimal("0"), False
    events, daily, signals = [], [], []
    pending, signal = decide(closes, first - 1, capital, quantity)
    signals.append({"decision_day": str(days[first - 1]), "target_quantity": None if pending is None else str(pending),
                    **({} if signal is None else {"votes": list(signal.votes), "annual_vol": str(signal.annual_vol),
                                                  "leverage": str(signal.leverage), "direction": signal.direction})})

    with localcontext(_CONTEXT):
        for index in range(first, last + 1):
            candle = candles[index]
            day_key = candle.open_time // DAY_MS
            day_events = funding_by_day.get(day_key, [])
            for event in (e for e in day_events if e.time == candle.open_time):
                amount = quantity * candle.open * event.rate
                cash -= amount
                events.append({"day": str(days[index]), "type": "funding", "time": event.time,
                               "rate": str(event.rate), "quantity": str(quantity),
                               "mark": str(candle.open), "amount": str(amount)})
            if pending is not None and not liquidated:
                delta = pending - quantity
                if delta != 0:
                    price = candle.open * (1 + SLIPPAGE_RATE if delta > 0 else 1 - SLIPPAGE_RATE)
                    fee = abs(delta) * price * FEE_RATE
                    cash -= delta * price + fee
                    # Apply the delta (not the target) so the ledger replays
                    # exactly: previous + (target - previous) can differ from
                    # target in the last digit at fixed precision.
                    previous, quantity = quantity, quantity + delta
                    events.append({"day": str(days[index]), "type": "fill", "quantity_delta": str(delta),
                                   "price": str(price), "fee": str(fee),
                                   "from_quantity": str(previous), "to_quantity": str(quantity)})
            pending = None
            for event in (e for e in day_events if e.time != candle.open_time):
                amount = quantity * candle.open * event.rate
                cash -= amount
                events.append({"day": str(days[index]), "type": "funding", "time": event.time,
                               "rate": str(event.rate), "quantity": str(quantity),
                               "mark": str(candle.open), "amount": str(amount)})
            if quantity != 0:
                worst = candle.low if quantity > 0 else candle.high
                if cash + quantity * worst <= MAINTENANCE_MARGIN * abs(quantity) * worst:
                    price = -cash / quantity
                    events.append({"day": str(days[index]), "type": "liquidation",
                                   "quantity_delta": str(-quantity), "price": str(price),
                                   "from_quantity": str(quantity), "to_quantity": "0"})
                    cash, quantity, liquidated = Decimal("0"), Decimal("0"), True
            equity = cash + quantity * candle.close
            if index == last and quantity != 0:
                exit_price = candle.close * (1 - SLIPPAGE_RATE if quantity > 0 else 1 + SLIPPAGE_RATE)
                equity = cash + quantity * exit_price - abs(quantity) * exit_price * FEE_RATE
            daily.append({"day": str(days[index]), "close": str(candle.close), "cash": str(cash),
                          "quantity": str(quantity), "equity": str(equity)})
            if index < last and not liquidated:
                pending, signal = decide(closes, index, equity, quantity)
                if pending is not None:
                    signals.append({"decision_day": str(days[index]), "target_quantity": str(pending),
                                    **({} if signal is None else {"votes": list(signal.votes),
                                                                  "direction": signal.direction})})

    fills = [event for event in events if event["type"] in ("fill", "liquidation")]
    direction_changes = sum(
        1 for event in fills
        if _sign(Decimal(event["from_quantity"])) * _sign(Decimal(event["to_quantity"])) == -1
    )
    exposure_changes = sum(
        1 for position, event in enumerate(fills)
        if position > 0 and _sign(Decimal(event["from_quantity"])) != _sign(Decimal(event["to_quantity"]))
    )
    return {
        "initial_capital": str(capital), "events": events, "daily": daily, "signals": signals,
        "liquidated": liquidated, "direction_changes": direction_changes,
        "exposure_changes": exposure_changes,
        "fees": str(sum((Decimal(e["fee"]) for e in events if e["type"] == "fill"), Decimal("0"))),
        "funding_paid": str(sum((Decimal(e["amount"]) for e in events if e["type"] == "funding"), Decimal("0"))),
    }


def reconcile_sleeve_ledger(ledger: dict, candles: list, funding: list) -> dict:
    """Replay a sleeve ledger against the raw inputs. Raises on any mismatch."""
    by_day = {str(_day(candle.open_time)): candle for candle in candles}
    if not ledger["daily"]:
        raise TrendSimulationError("Ledger sin días")
    period_days = [row["day"] for row in ledger["daily"]]
    if any(day not in by_day for day in period_days):
        raise TrendSimulationError("Ledger con días fuera de los datos")
    first_ms = by_day[period_days[0]].open_time
    end_ms = by_day[period_days[-1]].open_time + DAY_MS
    # Every input funding event in the period must be applied exactly once,
    # including events while flat or after a liquidation (amount zero).
    expected_funding = sorted((e.time, str(e.rate)) for e in funding if first_ms <= e.time < end_ms)
    recorded_funding = sorted((e["time"], e["rate"]) for e in ledger["events"] if e["type"] == "funding")
    if expected_funding != recorded_funding:
        raise TrendSimulationError("Los eventos de funding del ledger no coinciden uno a uno con los datos")
    events_by_day: dict = {}
    for event in ledger["events"]:
        events_by_day.setdefault(event["day"], []).append(event)
    if set(events_by_day) - set(period_days):
        raise TrendSimulationError("Ledger con eventos fuera del periodo")
    cash, quantity = Decimal(ledger["initial_capital"]), Decimal("0")
    liquidated = False
    with localcontext(_CONTEXT):
        for position, row in enumerate(ledger["daily"]):
            candle = by_day.get(row["day"])
            if Decimal(row["close"]) != candle.close:
                raise TrendSimulationError(f"{row['day']}: cierre no coincide con los datos")
            # Intra-day order: 00:00 funding, open fill, later funding, liquidation.
            stage = 0
            for event in events_by_day.get(row["day"], []):
                if event["type"] == "funding":
                    event_stage = 0 if event["time"] == candle.open_time else 2
                    if not candle.open_time <= event["time"] < candle.open_time + DAY_MS:
                        raise TrendSimulationError(f"{row['day']}: funding asignado a otro día")
                elif event["type"] == "fill":
                    event_stage = 1
                    if liquidated:
                        raise TrendSimulationError(f"{row['day']}: operación tras una liquidación")
                elif event["type"] == "liquidation":
                    event_stage = 3
                else:
                    event_stage = -1
                if event_stage < stage:
                    raise TrendSimulationError(f"{row['day']}: orden de eventos inválido")
                stage = max(stage, event_stage)
                if event["type"] == "funding":
                    if Decimal(event["quantity"]) != quantity or Decimal(event["mark"]) != candle.open:
                        raise TrendSimulationError(f"{row['day']}: base del funding incorrecta")
                    amount = quantity * candle.open * Decimal(event["rate"])
                    if amount != Decimal(event["amount"]):
                        raise TrendSimulationError(f"{row['day']}: importe de funding incorrecto")
                    cash -= amount
                elif event["type"] == "fill":
                    delta = Decimal(event["quantity_delta"])
                    expected_price = candle.open * (1 + SLIPPAGE_RATE if delta > 0 else 1 - SLIPPAGE_RATE)
                    if Decimal(event["price"]) != expected_price:
                        raise TrendSimulationError(f"{row['day']}: precio de ejecución fuera del modelo")
                    fee = abs(delta) * expected_price * FEE_RATE
                    if Decimal(event["fee"]) != fee:
                        raise TrendSimulationError(f"{row['day']}: comisión fuera del modelo")
                    if Decimal(event["from_quantity"]) != quantity:
                        raise TrendSimulationError(f"{row['day']}: posición previa del fill incorrecta")
                    cash -= delta * expected_price + fee
                    quantity += delta
                    if Decimal(event["to_quantity"]) != quantity:
                        raise TrendSimulationError(f"{row['day']}: posición resultante del fill incorrecta")
                elif event["type"] == "liquidation":
                    worst = candle.low if quantity > 0 else candle.high
                    if quantity == 0 or not (
                        cash + quantity * worst <= MAINTENANCE_MARGIN * abs(quantity) * worst
                    ):
                        raise TrendSimulationError(f"{row['day']}: liquidación no justificada")
                    cash, quantity, liquidated = Decimal("0"), Decimal("0"), True
                else:
                    raise TrendSimulationError(f"{row['day']}: evento desconocido")
            if Decimal(row["cash"]) != cash or Decimal(row["quantity"]) != quantity:
                raise TrendSimulationError(f"{row['day']}: caja o posición no reconcilian")
            equity = cash + quantity * candle.close
            if position == len(ledger["daily"]) - 1 and quantity != 0:
                exit_price = candle.close * (1 - SLIPPAGE_RATE if quantity > 0 else 1 + SLIPPAGE_RATE)
                equity = cash + quantity * exit_price - abs(quantity) * exit_price * FEE_RATE
            if Decimal(row["equity"]) != equity:
                raise TrendSimulationError(f"{row['day']}: equity no reconcilia")
    return {"status": "RECONCILED", "days": len(ledger["daily"]), "events": len(ledger["events"])}


def portfolio_metrics(sleeves: list, capital: Decimal) -> dict:
    days = [row["day"] for row in sleeves[0]["daily"]]
    if any([row["day"] for row in sleeve["daily"]] != days for sleeve in sleeves):
        raise TrendSimulationError("Las sleeves no comparten calendario")
    with localcontext(_CONTEXT):
        equity = [sum((Decimal(s["daily"][i]["equity"]) for s in sleeves), Decimal("0"))
                  for i in range(len(days))]
        curve = [capital] + equity
        returns = [curve[i] / curve[i - 1] - 1 if curve[i - 1] > 0 else Decimal("-1")
                   for i in range(1, len(curve))]
        n = len(returns)
        mean = sum(returns, Decimal("0")) / Decimal(n)
        variance = sum(((r - mean) ** 2 for r in returns), Decimal("0")) / Decimal(n - 1) if n > 1 else Decimal("0")
        std = variance.sqrt()
        sharpe = None if std == 0 else mean / std * Decimal(DAYS_PER_YEAR).sqrt()
        peak, max_dd = curve[0], Decimal("0")
        for value in curve:
            peak = max(peak, value)
            if peak > 0:
                max_dd = max(max_dd, (peak - value) / peak)
        years = {}
        previous = capital
        for day, value in zip(days, equity):
            year = day[:4]
            years.setdefault(year, {"start": previous})
            years[year]["end"] = value
            previous = value
        yearly = {year: str(v["end"] / v["start"] - 1) if v["start"] > 0 else "-1" for year, v in years.items()}
    return {
        "start_equity": str(capital), "final_equity": str(equity[-1]),
        "net_return": str(equity[-1] / capital - 1), "sharpe": None if sharpe is None else str(sharpe),
        "max_drawdown": str(max_dd), "yearly_returns": yearly, "days": n,
        "equity_curve": [{"day": d, "equity": str(v)} for d, v in zip(days, equity)],
    }


def evaluate_gates(strategy: dict, benchmark: dict, direction_changes: int,
                   reconciliation_ok: bool) -> dict:
    def number(value):
        return None if value is None else Decimal(value)
    sharpe, bh_sharpe = number(strategy["sharpe"]), number(benchmark["sharpe"])
    dd, bh_dd = number(strategy["max_drawdown"]), number(benchmark["max_drawdown"])
    yearly = [Decimal(v) for v in strategy["yearly_returns"].values()]
    need, out_of = GATES["positive_year_fraction"]
    positive = sum(1 for value in yearly if value > 0)
    criteria = [
        ("net_return_positive", strategy["net_return"], "> 0", Decimal(strategy["net_return"]) > 0),
        ("minimum_sharpe", strategy["sharpe"], ">= 0.50", sharpe is not None and sharpe >= GATES["minimum_sharpe"]),
        ("sharpe_vs_buy_and_hold", [strategy["sharpe"], benchmark["sharpe"]], ">= buy & hold",
         sharpe is not None and bh_sharpe is not None and sharpe >= bh_sharpe),
        ("maximum_drawdown", [strategy["max_drawdown"], benchmark["max_drawdown"]], "<= 35% and <= 0.75 x buy & hold",
         dd <= GATES["maximum_drawdown"] and dd <= GATES["maximum_drawdown_vs_buy_and_hold"] * bh_dd),
        ("minimum_direction_changes", direction_changes, ">= 10",
         direction_changes >= GATES["minimum_direction_changes"]),
        ("positive_calendar_years", f"{positive}/{len(yearly)}", ">= 2 of 3",
         bool(yearly) and positive * out_of >= need * len(yearly)),
        ("ledger_reconciled", reconciliation_ok, "RECONCILED", bool(reconciliation_ok)),
    ]
    rows = [{"name": n, "actual": a, "required": r, "passed": bool(p)} for n, a, r, p in criteria]
    passed = sum(1 for row in rows if row["passed"])
    return {"decision": "GO" if passed == len(rows) else "NO_GO", "criteria_passed": passed,
            "criteria_total": len(rows), "criteria": rows, "live_trading_authorized": False}


def run_segment(histories: dict, segment: str) -> dict:
    """Run strategy, long/flat variant and buy & hold for one segment."""
    if segment not in SEGMENTS:
        raise TrendSimulationError(f"Segmento desconocido: {segment}")
    if set(histories) != set(SYMBOLS):
        raise TrendSimulationError("El universo debe ser exactamente BTCUSDT y ETHUSDT")
    start, end = SEGMENTS[segment]
    sleeve_capital = CAPITAL / 2
    results = {}
    for name, factory in (("long_short", lambda: trend_decider(True)),
                          ("long_flat", lambda: trend_decider(False)),
                          ("buy_and_hold", buy_and_hold_decider)):
        sleeves, reconciliation = {}, {}
        for symbol in SYMBOLS:
            data = histories[symbol]
            ledger = simulate_sleeve(data["candles"], data["funding"], start, end,
                                     sleeve_capital, factory())
            try:
                reconciliation[symbol] = reconcile_sleeve_ledger(ledger, data["candles"], data["funding"])
            except TrendSimulationError as error:
                reconciliation[symbol] = {"status": "FAILED", "error": str(error)}
            sleeves[symbol] = ledger
        metrics = portfolio_metrics([sleeves[s] for s in SYMBOLS], CAPITAL)
        results[name] = {
            "metrics": metrics, "sleeves": sleeves, "reconciliation": reconciliation,
            "direction_changes": sum(s["direction_changes"] for s in sleeves.values()),
            "exposure_changes": sum(s["exposure_changes"] for s in sleeves.values()),
            "liquidations": [s for s in SYMBOLS if sleeves[s]["liquidated"]],
        }
    strategy = results["long_short"]
    reconciled = all(
        r["status"] == "RECONCILED" for result in results.values() for r in result["reconciliation"].values()
    )
    decision = evaluate_gates(strategy["metrics"], results["buy_and_hold"]["metrics"],
                              strategy["direction_changes"], reconciled)
    if segment != "holdout":
        decision = {**decision, "decision": f"INFORMATIONAL_{decision['decision']}",
                    "note": "Development segment: informational only; never used to change v1."}
    return {
        "config_id": CONFIG_ID, "segment": segment, "period": [str(start), str(end)],
        "mode": "paper", "decision": decision, "results": results,
        "assumptions": {"fee_rate": str(FEE_RATE), "slippage_rate": str(SLIPPAGE_RATE),
                        "maintenance_margin": str(MAINTENANCE_MARGIN), "target_vol": str(TARGET_VOL),
                        "max_leverage": str(MAX_LEVERAGE), "rebalance_band": str(REBALANCE_BAND),
                        "lookbacks": list(LOOKBACKS), "vol_window": VOL_WINDOW, "capital": str(CAPITAL)},
    }
