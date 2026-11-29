"""Trade journal, cost attribution, loss analysis and degradation monitor.

Learning-loop building blocks for the trend long/short v1 research (PAPER only).
They describe what happened. Nothing here changes v1 rules, parameters or
decisions. Lessons become new, separately pre-registered hypotheses.

* ``build_trade_journal`` splits a sleeve ledger into holding segments
  ("trades"), from one change of position sign to the next. It attributes
  fees, slippage and funding to each segment exactly, using ``Decimal``.
* ``loss_breakdown`` groups segments by direction, entry-volatility regime
  and exit reason, to show where money is made or lost.
* ``evaluate_degradation`` compares realized daily returns with a reference
  distribution using fixed, pre-declared thresholds. It returns OK, WARN,
  REDUCE or HALT as a recommendation and never acts by itself.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, localcontext

# Relative import keeps one module identity in both import modes
# (``backend.services`` from the repo root, ``services`` from backend/).
from .trend_long_short import FEE_RATE, SLIPPAGE_RATE, _CONTEXT, TrendSimulationError, trend_signal

DEGRADATION_RULES = {
    "minimum_days_for_z_score": 30,
    "warn_z": Decimal("-1"),
    "reduce_z": Decimal("-2"),
    "halt_z": Decimal("-3"),
    "reduce_drawdown_multiple": Decimal("1.0"),
    "halt_drawdown_multiple": Decimal("1.5"),
}


def _sign(value: Decimal) -> int:
    return (value > 0) - (value < 0)


def _day(open_time: int) -> str:
    return str(datetime.fromtimestamp(open_time / 1000, timezone.utc).date())


def build_trade_journal(ledger: dict, candles: list, symbol: str) -> list:
    """Split a sleeve ledger into holding segments with exact attribution.

    A segment opens when the position moves from flat or from the opposite
    sign, and closes at the next sign change, a liquidation, or the end of the
    period. Each segment's net P&L is the change in sleeve equity between its
    boundaries. On a flip fill, the closing part of the fill (old quantity) is
    charged to the old segment and the opening part to the new one.
    """
    by_day = {_day(c.open_time): (i, c) for i, c in enumerate(candles)}
    closes = [c.close for c in candles]
    events_by_day: dict = {}
    for event in ledger["events"]:
        events_by_day.setdefault(event["day"], []).append(event)

    segments, current = [], None
    cash, quantity = Decimal(ledger["initial_capital"]), Decimal("0")

    def open_segment(day, index, direction, equity):
        features = {}
        if index - 1 >= 0:
            try:
                signal = trend_signal(closes, index - 1)
                features = {"votes": list(signal.votes), "annual_vol": signal.annual_vol,
                            "leverage": signal.leverage}
            except TrendSimulationError:
                features = {}
        return {"symbol": symbol, "direction": "LONG" if direction > 0 else "SHORT",
                "start_day": day, "start_index": index, "start_equity": equity,
                "entry_open": candles[index].open, "fees": Decimal("0"),
                "slippage": Decimal("0"), "funding": Decimal("0"), "fills": 0,
                "features": features}

    def close_segment(segment, day, index, equity, reason):
        window = candles[segment["start_index"]:index + 1]
        entry = segment["entry_open"]
        if segment["direction"] == "LONG":
            adverse = (entry - min(c.low for c in window)) / entry
            favorable = (max(c.high for c in window) - entry) / entry
        else:
            adverse = (max(c.high for c in window) - entry) / entry
            favorable = (entry - min(c.low for c in window)) / entry
        net = equity - segment["start_equity"]
        segment.update({
            "end_day": day, "holding_days": index - segment["start_index"] + 1,
            "end_equity": equity, "net_pnl": net,
            "return": net / segment["start_equity"] if segment["start_equity"] > 0 else Decimal("-1"),
            "gross_pnl": net + segment["fees"] + segment["slippage"] + segment["funding"],
            "max_adverse_excursion": max(adverse, Decimal("0")),
            "max_favorable_excursion": max(favorable, Decimal("0")),
            "exit_reason": reason,
        })
        segment.pop("start_index")
        segments.append(segment)

    with localcontext(_CONTEXT):
        for position, row in enumerate(ledger["daily"]):
            index, candle = by_day[row["day"]]
            for event in events_by_day.get(row["day"], []):
                if event["type"] == "funding":
                    amount = Decimal(event["amount"])
                    cash -= amount
                    if current is not None:
                        current["funding"] += amount
                elif event["type"] == "fill":
                    delta, price = Decimal(event["quantity_delta"]), Decimal(event["price"])
                    old, new = quantity, quantity + delta
                    pre_equity = cash + quantity * candle.open
                    unit_slippage = abs(price - candle.open)
                    unit_fee = price * FEE_RATE
                    flip = old != 0 and _sign(new) != _sign(old)
                    closing = abs(old) if flip else Decimal("0")
                    opening = abs(delta) - closing
                    if current is not None and flip:
                        current["fees"] += closing * unit_fee
                        current["slippage"] += closing * unit_slippage
                        current["fills"] += 1
                        exit_equity = pre_equity - closing * (unit_fee + unit_slippage)
                        close_segment(current, row["day"], index, exit_equity,
                                      "flip" if new != 0 else "flat")
                        current = None
                    if current is None and new != 0:
                        start = pre_equity - closing * (unit_fee + unit_slippage)
                        current = open_segment(row["day"], index, _sign(new), start)
                    if current is not None:
                        current["fees"] += opening * unit_fee
                        current["slippage"] += opening * unit_slippage
                        current["fills"] += 1
                    cash -= delta * price + abs(delta) * price * FEE_RATE
                    quantity = new
                elif event["type"] == "liquidation":
                    cash, quantity = Decimal("0"), Decimal("0")
                    if current is not None:
                        close_segment(current, row["day"], index, Decimal("0"), "liquidation")
                        current = None
            if position == len(ledger["daily"]) - 1 and current is not None:
                # The simulator values the last day at net liquidation without a
                # fill event: attribute that terminal exit fee and slippage here.
                exit_price = candle.close * (1 - SLIPPAGE_RATE if quantity > 0 else 1 + SLIPPAGE_RATE)
                current["fees"] += abs(quantity) * exit_price * FEE_RATE
                current["slippage"] += abs(quantity) * abs(exit_price - candle.close)
                current["terminal_exit_fee"] = abs(quantity) * exit_price * FEE_RATE
                close_segment(current, row["day"], index, Decimal(row["equity"]), "end_of_period")
                current = None
    _check_journal(segments, ledger)
    return segments


def _check_journal(segments: list, ledger: dict) -> None:
    """The journal must account for every fee and funding unit of the ledger."""
    with localcontext(_CONTEXT):
        fees = sum((s["fees"] for s in segments), Decimal("0"))
        funding_in_segments = sum((s["funding"] for s in segments), Decimal("0"))
        ledger_fees = sum((Decimal(e["fee"]) for e in ledger["events"] if e["type"] == "fill"), Decimal("0"))
        ledger_fees += sum((s.get("terminal_exit_fee", Decimal("0")) for s in segments), Decimal("0"))
        tolerance = Decimal("1e-20")
        if abs(fees - ledger_fees) > tolerance:
            raise TrendSimulationError("El diario no reparte todas las comisiones del ledger")
        flat_funding = Decimal(ledger["funding_paid"]) - funding_in_segments
        if abs(flat_funding) > tolerance:
            raise TrendSimulationError("Hay funding fuera de operaciones abiertas")
        # Equity only changes while a position is open, so segment P&L must add
        # up to the sleeve's total P&L.
        total = Decimal(ledger["daily"][-1]["equity"]) - Decimal(ledger["initial_capital"])
        if abs(sum((s["net_pnl"] for s in segments), Decimal("0")) - total) > tolerance:
            raise TrendSimulationError("La suma de las operaciones no reconcilia con la sleeve")


def cost_breakdown(segments: list) -> dict:
    with localcontext(_CONTEXT):
        totals = {key: sum((s[key] for s in segments), Decimal("0"))
                  for key in ("gross_pnl", "fees", "slippage", "funding", "net_pnl")}
    return {key: str(value) for key, value in totals.items()}


def _bucket_volatility(segments: list) -> dict:
    vols = sorted(s["features"]["annual_vol"] for s in segments if "annual_vol" in s["features"])
    if len(vols) < 3:
        return {}
    low, high = vols[len(vols) // 3], vols[(2 * len(vols)) // 3]
    return {"low_below": low, "high_from": high}


def loss_breakdown(segments: list) -> dict:
    """Group segments to show where money is made or lost (descriptive only)."""
    cuts = _bucket_volatility(segments)

    def regime(segment):
        vol = segment["features"].get("annual_vol")
        if vol is None or not cuts:
            return "unknown"
        if vol < cuts["low_below"]:
            return "low_vol"
        return "high_vol" if vol >= cuts["high_from"] else "mid_vol"

    groups = {"direction": lambda s: s["direction"], "volatility_regime": regime,
              "exit_reason": lambda s: s["exit_reason"], "symbol": lambda s: s["symbol"]}
    result = {"volatility_cuts": {k: str(v) for k, v in cuts.items()}}
    with localcontext(_CONTEXT):
        for name, key in groups.items():
            table = {}
            for segment in segments:
                row = table.setdefault(key(segment), {"trades": 0, "winners": 0, "net_pnl": Decimal("0"),
                                                      "fees": Decimal("0"), "funding": Decimal("0"),
                                                      "slippage": Decimal("0")})
                row["trades"] += 1
                row["winners"] += 1 if segment["net_pnl"] > 0 else 0
                for field in ("net_pnl", "fees", "funding", "slippage"):
                    row[field] += segment[field]
            result[name] = {
                label: {"trades": row["trades"], "win_rate": str(Decimal(row["winners"]) / Decimal(row["trades"])),
                        **{f: str(row[f]) for f in ("net_pnl", "fees", "funding", "slippage")}}
                for label, row in sorted(table.items())
            }
    return result


def evaluate_degradation(reference_returns: list, live_returns: list) -> dict:
    """Recommend OK / WARN / REDUCE / HALT from fixed, pre-declared rules."""
    if len(reference_returns) < 2:
        raise TrendSimulationError("Referencia insuficiente para el monitor")
    rules = DEGRADATION_RULES
    with localcontext(_CONTEXT):
        ref = [Decimal(r) for r in reference_returns]
        live = [Decimal(r) for r in live_returns]
        mean = sum(ref, Decimal("0")) / Decimal(len(ref))
        std = (sum(((r - mean) ** 2 for r in ref), Decimal("0")) / Decimal(len(ref) - 1)).sqrt()

        def max_drawdown(returns):
            equity, peak, worst = Decimal("1"), Decimal("1"), Decimal("0")
            for r in returns:
                equity *= 1 + r
                peak = max(peak, equity)
                worst = max(worst, (peak - equity) / peak if peak > 0 else Decimal("1"))
            return worst

        ref_dd, live_dd = max_drawdown(ref), max_drawdown(live)
        z = None
        if len(live) >= rules["minimum_days_for_z_score"] and std > 0:
            z = (sum(live, Decimal("0")) - Decimal(len(live)) * mean) / (std * Decimal(len(live)).sqrt())
    reasons, status = [], "OK"
    order = {"OK": 0, "WARN": 1, "REDUCE": 2, "HALT": 3}

    def escalate(level, reason):
        nonlocal status
        reasons.append(reason)
        if order[level] > order[status]:
            status = level

    if ref_dd > 0 and live_dd > rules["halt_drawdown_multiple"] * ref_dd:
        escalate("HALT", f"drawdown {live_dd} > 1.5 x referencia {ref_dd}")
    elif ref_dd > 0 and live_dd > rules["reduce_drawdown_multiple"] * ref_dd:
        escalate("REDUCE", f"drawdown {live_dd} > referencia {ref_dd}")
    if z is not None:
        if z < rules["halt_z"]:
            escalate("HALT", f"z={z} < -3")
        elif z < rules["reduce_z"]:
            escalate("REDUCE", f"z={z} < -2")
        elif z < rules["warn_z"]:
            escalate("WARN", f"z={z} < -1")
    return {
        "status": status, "reasons": reasons, "live_days": len(live),
        "z_score": None if z is None else str(z), "live_max_drawdown": str(live_dd),
        "reference_max_drawdown": str(ref_dd),
        "recommended_exposure": {"OK": "1.0", "WARN": "1.0", "REDUCE": "0.5", "HALT": "0"}[status],
        "note": "Recommendation only; applying it requires an explicit, versioned decision.",
    }


def journal_markdown(symbol_journals: dict, breakdown: dict, costs: dict, title: str) -> str:
    def fmt(value, places=2):
        return f"{Decimal(value):,.{places}f}"
    lines = [f"# {title}", "", "Descriptive only. It does not change v1 rules or decisions.", "",
             "## Costs (long/short)", "", "| Item | USDT |", "|---|---:|"]
    for key in ("gross_pnl", "slippage", "fees", "funding", "net_pnl"):
        lines.append(f"| {key} | {fmt(costs[key])} |")
    for group in ("direction", "volatility_regime", "exit_reason", "symbol"):
        lines += ["", f"## By {group.replace('_', ' ')}", "",
                  "| Group | Trades | Win rate | Net P&L | Fees | Funding | Slippage |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for label, row in breakdown[group].items():
            lines.append(f"| {label} | {row['trades']} | {Decimal(row['win_rate']) * 100:.1f}% | "
                         f"{fmt(row['net_pnl'])} | {fmt(row['fees'])} | {fmt(row['funding'])} | "
                         f"{fmt(row['slippage'])} |")
    worst = sorted((s for j in symbol_journals.values() for s in j), key=lambda s: s["net_pnl"])[:5]
    lines += ["", "## Five worst trades", "",
              "| Symbol | Direction | Start | End | Days | Net P&L | MAE | Exit |",
              "|---|---|---|---|---:|---:|---:|---|"]
    for s in worst:
        lines.append(f"| {s['symbol']} | {s['direction']} | {s['start_day']} | {s['end_day']} | "
                     f"{s['holding_days']} | {fmt(s['net_pnl'])} | {s['max_adverse_excursion'] * 100:.1f}% | "
                     f"{s['exit_reason']} |")
    return "\n".join(lines) + "\n"


def serialize_journal(segments: list) -> list:
    def convert(value):
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, dict):
            return {k: convert(v) for k, v in value.items()}
        if isinstance(value, list):
            return [convert(v) for v in value]
        return value
    return [convert(segment) for segment in segments]
