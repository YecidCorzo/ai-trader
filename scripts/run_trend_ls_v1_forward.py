#!/usr/bin/env python3
"""Daily forward PAPER record for trend long/short v1 (pre-registered next step).

After the GO on the single hold-out, the pre-registration requires at least
90 days of forward PAPER from 2026-12-01. This runner rebuilds the forward
record from verified public data every day. Nothing is stored between runs,
so a missed day cannot corrupt the record. It reports:

* today's v1 signal per symbol: direction, whether the last close created a
  new entry, the exit level and the target exposure;
* the forward PAPER portfolio since 2026-12-01 (10,000 USDT, 50/50,
  same costs), reconciled;
* funding months that Binance has not published yet. They are listed
  explicitly and never estimated;
* the degradation monitor: forward daily returns compared with the
  2020-07-19..2026-11-27 reference, with fixed thresholds.

Data: data.binance.vision monthly archives, plus daily kline archives for the
current month (published about 12-14 hours after the close). All are
checksum-verified. PAPER only. No credentials or orders.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path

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
        report["degradation"] = evaluate_degradation(
            _returns(reference["equity_curve"], CAPITAL), _returns(metrics["equity_curve"], CAPITAL))
    report["status"] = ("COMPLETED" if all(v == "RECONCILED" for v in reconciliation.values())
                        else "BLOCKED")
    return report


def markdown(report: dict) -> str:
    lines = [f"## Trend long/short v1 · registro PAPER diario (datos hasta el cierre del {report['data_through_close_of']})", ""]
    for symbol, signal in report["signals"].items():
        new = "🆕 ENTRADA NUEVA" if signal["new_entry_at_last_close"] else "sin cambios"
        lines.append(f"- **{symbol}**: {signal['direction']} ({new}) · {signal['exit_rule']} · "
                     f"exposición {Decimal(signal['target_exposure']) * 100:.0f}%")
    forward = report.get("forward")
    if forward:
        lines += ["", f"**PAPER desde {report['forward_start']}** ({forward['days']} días): "
                      f"{Decimal(forward['net_return']) * 100:+.2f}% · caída máx. {Decimal(forward['max_drawdown']) * 100:.2f}% · "
                      f"{forward['trades']} operaciones · conciliación {forward['reconciliation']}"]
        degradation = report["degradation"]
        lines.append(f"**Monitor de deterioro:** {degradation['status']} "
                     f"(exposición recomendada {degradation['recommended_exposure']})"
                     + (" · " + "; ".join(degradation["reasons"]) if degradation["reasons"] else ""))
    missing = {s: m for s, m in report["funding_missing_months"].items() if m}
    if missing:
        lines.append(f"_Funding aún no publicado por Binance (no incluido): {missing}_")
    lines.append(f"\nEstado: **{report['status']}** · archivos verificados: {report['archives_verified']}")
    return "\n".join(lines) + "\n"


def main(argv=None, fetch=None, today=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    today = today or datetime.now(timezone.utc).date()
    try:
        report = build_report(today, fetch or default_fetch)
    except (VisionDataError, TrendSimulationError) as error:
        report = {"config_id": CONFIG_ID, "status": "BLOCKED", "error": f"{type(error).__name__}: {error}",
                  "safety": {"exchange_orders_submitted": False, "live_trading_authorized": False}}
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    text = markdown(report) if report["status"] != "BLOCKED" or "signals" in report else \
        f"## Registro PAPER diario: BLOCKED\n\n{report.get('error')}\n"
    print(text)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(text)
    return 0 if report["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
