"""Forward PAPER record for trend long/short v1, shared by the daily runner and the dashboard.

Rebuilds the forward record from checksum-verified public data on every call,
with no stored state. Moved unchanged from ``scripts/run_trend_ls_v1_forward.py``
so the dashboard can show the same degradation monitor. The only addition is
``reference_daily``: the mean and standard deviation of the reference daily
returns that the monitor already uses, so the dashboard can draw the expected
band. No rule, parameter or threshold changes. PAPER only.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
import os

from services.binance_vision_data import (
    NotPublishedError, VisionDataError, daily_kline_url, default_fetch, load_forward_history,
)
from services.strategy_journal import build_trade_journal, evaluate_degradation
from services.trend_long_short import (
    CAPITAL, CONFIG_ID, DATA_START, SYMBOLS, TrendSimulationError, portfolio_metrics,
    reconcile_sleeve_ledger, simulate_sleeve, trend_decider,
)
from services.trend_signal_history import signal_history

FORWARD_START = date(2026, 12, 1)
REFERENCE_PERIOD = (date(2020, 7, 19), date(2026, 11, 27))
MAX_STALENESS_DAYS = 3


def latest_published_day(today: date, fetch) -> date:
    """Most recent day whose daily kline archive exists for every symbol."""
    for back in range(1, MAX_STALENESS_DAYS + 1):
        day = today - timedelta(days=back)
        try:
            for symbol in SYMBOLS:
                fetch(daily_kline_url(symbol, day) + ".CHECKSUM")
            return day
        except NotPublishedError:
            continue
    raise VisionDataError(f"No hay velas diarias publicadas en los últimos {MAX_STALENESS_DAYS} días")


def _returns(curve: list, start_equity: Decimal) -> list:
    values = [start_equity] + [Decimal(point["equity"]) for point in curve]
    return [str(values[i] / values[i - 1] - 1) for i in range(1, len(values)) if values[i - 1] > 0]


def build_report(today: date, fetch=default_fetch) -> dict:
    end = latest_published_day(today, fetch)
    histories, signals, sleeves, reference_sleeves = {}, {}, {}, {}
    reconciliation, missing_funding, provenance_count = {}, {}, 0
    for symbol in SYMBOLS:
        data = load_forward_history(symbol, DATA_START, end, fetch)
        histories[symbol] = data
        provenance_count += len(data["provenance"])
        missing_funding[symbol] = data["funding_missing_months"]
        history = signal_history(data["candles"], symbol)
        current = history["current"]
        signals[symbol] = {
            "direction": current["direction"],
            "new_entry_at_last_close": current["new_entry_today"],
            "since_execute_on": current["since_execute_on"],
            "exit_level": current["exit_level"],
            "exit_rule": current["exit_rule"],
            "target_exposure": current["leverage"],
            "last_close": current["last_close"],
            "events_since_forward_start": [e for e in history["events"]
                                           if e["execute_on"] >= str(FORWARD_START)],
        }
        if end >= FORWARD_START:
            ledger = simulate_sleeve(data["candles"], data["funding"], FORWARD_START, end,
                                     CAPITAL / 2, trend_decider(True))
            try:
                reconciliation[symbol] = reconcile_sleeve_ledger(ledger, data["candles"], data["funding"])["status"]
            except TrendSimulationError as error:
                reconciliation[symbol] = f"FAILED: {error}"
            sleeves[symbol] = ledger
        reference_sleeves[symbol] = simulate_sleeve(data["candles"], data["funding"], REFERENCE_PERIOD[0],
                                                    REFERENCE_PERIOD[1], CAPITAL / 2, trend_decider(True))

    report = {
        "config_id": CONFIG_ID, "mode": "paper", "kind": "forward_paper_record",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "data_through_close_of": str(end), "forward_start": str(FORWARD_START),
        "signals": signals, "funding_missing_months": missing_funding,
        "archives_verified": provenance_count,
        "github_run_id": os.environ.get("GITHUB_RUN_ID"), "git_commit": os.environ.get("GITHUB_SHA"),
        "safety": {"exchange_orders_submitted": False, "live_trading_authorized": False},
    }
    if sleeves:
        metrics = portfolio_metrics([sleeves[s] for s in SYMBOLS], CAPITAL)
        reference = portfolio_metrics([reference_sleeves[s] for s in SYMBOLS], CAPITAL)
        trades = []
        for symbol in SYMBOLS:
            trades.extend(build_trade_journal(sleeves[symbol], histories[symbol]["candles"], symbol))
        report["forward"] = {
            "days": metrics["days"], "net_return": metrics["net_return"], "final_equity": metrics["final_equity"],
            "max_drawdown": metrics["max_drawdown"], "reconciliation": reconciliation,
            "fees": {s: sleeves[s]["fees"] for s in SYMBOLS},
            "funding_paid": {s: sleeves[s]["funding_paid"] for s in SYMBOLS},
            "trades": len(trades), "liquidations": [s for s in SYMBOLS if sleeves[s]["liquidated"]],
            "note": "Funding for months listed in funding_missing_months is not yet published and is not included.",
        }
        reference_returns = _returns(reference["equity_curve"], CAPITAL)
        report["degradation"] = evaluate_degradation(reference_returns, _returns(metrics["equity_curve"], CAPITAL))
        report["reference_daily"] = reference_daily_stats(reference_returns)
    report["status"] = ("COMPLETED" if all(v == "RECONCILED" for v in reconciliation.values())
                        else "BLOCKED")
    return report


def reference_daily_stats(reference_returns: list) -> dict:
    """Mean and sample standard deviation of the reference daily returns (same formula as the monitor)."""
    with localcontext() as ctx:
        ctx.prec = 28
        values = [Decimal(r) for r in reference_returns]
        mean = sum(values, Decimal("0")) / Decimal(len(values))
        std = (sum(((r - mean) ** 2 for r in values), Decimal("0")) / Decimal(len(values) - 1)).sqrt()
    return {"days": len(values), "mean": str(mean), "std": str(std)}
