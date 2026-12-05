"""Losing streaks of trend long/short v1, explained for the demo account (display only, issue #177).

Trend following wins with a few large trades and many small losses, so long
losing streaks are normal. This module only describes them. It does not change
v1 sizing (20% volatility target, capped at 1.0x) or any rule.

Per-trade results here are an approximation from the dashboard's direction
changes: entry and exit at the next daily open, the v1 exposure at entry, and
the v1 cost model (0.10% fee + 0.05% slippage per side). Funding is not
included, so these are not the reconciled research ledger.
"""
from __future__ import annotations

from decimal import Decimal

ROUND_TRIP_COST = 2 * (Decimal("0.001") + Decimal("0.0005"))
# Development run with the reconciled journal (PR #150): 92 trades, 24% winners.
REFERENCE = {"trades": 92, "win_rate": "0.24", "source": "en el run de desarrollo 2020-07 a 2023, PR #150"}
STREAK_LENGTHS = (5, 10, 15)
PERIOD_TRADES = 100
RISK_LEVELS = ("0.01", "0.03", "0.05")


def closed_trades(events: list) -> list:
    """Closed v1 trades between consecutive direction changes (the open trade is excluded)."""
    trades = []
    for entry, exit_ in zip(events, events[1:]):
        if entry.get("execution_open") is None or exit_.get("execution_open") is None:
            continue
        sign = Decimal(1) if entry["direction"] == "LONG" else Decimal(-1)
        start, end = Decimal(entry["execution_open"]), Decimal(exit_["execution_open"])
        move = sign * (end - start) / start
        exposure = Decimal(entry["leverage"])
        account = exposure * (move - ROUND_TRIP_COST)
        trades.append({"entry": entry["execute_on"], "exit": exit_["execute_on"], "direction": entry["direction"],
                       "exposure": str(exposure), "account_return": str(account), "win": account > 0})
    return trades


def longest_losing_streak(trades: list) -> dict:
    """Longest run of consecutive losing trades and what it cost the account with v1 sizing."""
    best_len, best_cost, run_len, run_equity = 0, Decimal("0"), 0, Decimal("1")
    best_range = None
    run_start = None
    for trade in trades:
        if trade["win"]:
            run_len, run_equity, run_start = 0, Decimal("1"), None
            continue
        if run_len == 0:
            run_start = trade["entry"]
        run_len += 1
        run_equity *= 1 + Decimal(trade["account_return"])
        cost = 1 - run_equity
        if run_len > best_len or (run_len == best_len and cost > best_cost):
            best_len, best_cost, best_range = run_len, cost, (run_start, trade["exit"])
    return {"length": best_len, "account_drop": str(best_cost),
            "from": best_range[0] if best_range else None, "to": best_range[1] if best_range else None}


def probability_of_streak(loss_rate: float, trades: int, length: int) -> float:
    """Exact probability of at least one run of >= ``length`` losses in ``trades`` independent trades."""
    if length <= 0:
        return 1.0
    if trades < length:
        return 0.0
    # state[i] = probability that the current losing run has length i and no run reached ``length`` yet
    state = [1.0] + [0.0] * (length - 1)
    for _ in range(trades):
        nxt = [0.0] * length
        nxt[0] = sum(state) * (1 - loss_rate)
        for i in range(length - 1):
            nxt[i + 1] = state[i] * loss_rate
        state = nxt
    return 1.0 - sum(state)


def streak_summary(events: list) -> dict:
    trades = closed_trades(events)
    wins = sum(1 for t in trades if t["win"])
    loss_rate = 1 - float(REFERENCE["win_rate"])
    return {
        "recent": {
            "trades": len(trades), "winners": wins,
            "win_rate": None if not trades else str(Decimal(wins) / Decimal(len(trades))),
            "from": trades[0]["entry"] if trades else None,
            "longest_losing_streak": longest_losing_streak(trades),
        },
        "reference": REFERENCE,
        "probabilities": {
            "trades": PERIOD_TRADES,
            "at_least": {str(k): round(probability_of_streak(loss_rate, PERIOD_TRADES, k), 4)
                         for k in STREAK_LENGTHS},
        },
        "risk_levels": list(RISK_LEVELS),
        "streak_lengths": list(STREAK_LENGTHS),
        "note": "Aproximado: aperturas diarias, exposición de v1 y costes de v1, sin funding. Solo informativo.",
    }
