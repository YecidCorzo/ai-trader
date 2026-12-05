#!/usr/bin/env python3
"""Single transfer exam: the v1 trend long/short rule, unchanged, on SOLUSDT.

Pre-registration: docs/research/trend-long-short-v1-sol-transfer-preregistration.md

* Data start = first daily candle in the 2020-09 SOLUSDT klines archive.
* Exam = data start + 200 days (SMA-200 warm-up) to 2026-11-27, one sleeve of
  10,000 USDT, v1 signal/sizing/costs/liquidation/gates unchanged.
* Evaluated once: needs ``--confirm-single-evaluation`` and
  ``AI_TRADER_SOL_EXAM_CONFIRMED=YES`` (the workflow also refuses repeats).

Exit code 0 = valid decision (GO or NO_GO). Exit code 1 = BLOCKED (data or
reconciliation problem: not an evaluation).
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path

from services.binance_vision_data import (
    VisionDataError, _verified_csv, daily_kline_url, default_fetch, funding_url, kline_url,
    parse_funding_csv, parse_kline_csv, validate_daily_series, validate_funding_coverage,
)
from services.trend_long_short import (
    CAPITAL, CONFIG_ID, LOOKBACKS, TrendSimulationError, buy_and_hold_decider,
    evaluate_gates, portfolio_metrics, reconcile_sleeve_ledger, simulate_sleeve, trend_decider,
)

EXAM_ID = "TREND-LS-V1-TRANSFER-SOLUSDT-PERP-1D"
SYMBOL = "SOLUSDT"
LISTING_MONTH = (2020, 9)
EXAM_END = date(2026, 11, 27)
INFORMATIONAL_START = date(2024, 1, 1)
WARM_UP_DAYS = max(LOOKBACKS)
DAY_MS = 86_400_000


def _day(ms: int) -> date:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).date()


def _months(first: tuple, last: tuple):
    year, month = first
    while (year, month) <= last:
        yield year, month
        month += 1
        if month == 13:
            year, month = year + 1, 1


def load_sol_history(fetch=default_fetch) -> dict:
    """Verified SOLUSDT candles from listing to EXAM_END and funding for the exam period."""
    provenance: list = []
    candles = []
    for year, month in _months(LISTING_MONTH, (EXAM_END.year, EXAM_END.month)):
        candles.extend(parse_kline_csv(_verified_csv(kline_url(SYMBOL, year, month), fetch, provenance),
                                       kline_url(SYMBOL, year, month)))
    candles.sort(key=lambda candle: candle.open_time)
    listing_candles = [c for c in candles if (_day(c.open_time).year, _day(c.open_time).month) == LISTING_MONTH]
    if not listing_candles:
        raise VisionDataError(f"{SYMBOL}: el archivo de {LISTING_MONTH[0]}-{LISTING_MONTH[1]:02d} no tiene velas")
    data_start = _day(listing_candles[0].open_time)
    exam_start = data_start + timedelta(days=WARM_UP_DAYS)
    end_ms = (EXAM_END - date(1970, 1, 1)).days * DAY_MS + DAY_MS
    candles = [c for c in candles if c.open_time < end_ms]
    # Amendment 1 (pre-registration): a day absent from its monthly archive is taken
    # from the official checksummed daily archive of the same day, never interpolated.
    present = {_day(c.open_time) for c in candles}
    filled_days = []
    day = data_start
    while day <= EXAM_END:
        if day not in present:
            url = daily_kline_url(SYMBOL, day)
            rows = parse_kline_csv(_verified_csv(url, fetch, provenance), url)
            candles.extend(c for c in rows if _day(c.open_time) == day)
            filled_days.append(str(day))
        day += timedelta(days=1)
    candles.sort(key=lambda candle: candle.open_time)
    validate_daily_series(candles, data_start, EXAM_END, SYMBOL)

    funding = []
    for year, month in _months((exam_start.year, exam_start.month), (EXAM_END.year, EXAM_END.month)):
        url = funding_url(SYMBOL, year, month)
        funding.extend(parse_funding_csv(_verified_csv(url, fetch, provenance), url))
    start_ms = (exam_start - date(1970, 1, 1)).days * DAY_MS
    funding = sorted((e for e in funding if start_ms <= e.time < end_ms), key=lambda e: e.time)
    validate_funding_coverage(funding, exam_start, EXAM_END, SYMBOL)
    return {"candles": candles, "funding": funding, "provenance": provenance,
            "data_start": data_start, "exam_start": exam_start, "daily_archive_days": filled_days}


def _run(candles, funding, start, end, factory) -> dict:
    ledger = simulate_sleeve(candles, funding, start, end, CAPITAL, factory())
    try:
        reconciliation = reconcile_sleeve_ledger(ledger, candles, funding)
    except TrendSimulationError as error:
        reconciliation = {"status": "FAILED", "error": str(error)}
    return {"metrics": portfolio_metrics([ledger], CAPITAL), "reconciliation": reconciliation,
            "direction_changes": ledger["direction_changes"], "exposure_changes": ledger["exposure_changes"],
            "liquidated": ledger["liquidated"], "fees": ledger["fees"], "funding_paid": ledger["funding_paid"],
            "events": ledger["events"]}


def run_exam(history: dict) -> dict:
    candles, funding = history["candles"], history["funding"]
    start = history["exam_start"]
    results = {name: _run(candles, funding, start, EXAM_END, factory)
               for name, factory in (("long_short", lambda: trend_decider(True)),
                                     ("long_flat", lambda: trend_decider(False)),
                                     ("buy_and_hold", buy_and_hold_decider))}
    reconciled = all(result["reconciliation"]["status"] == "RECONCILED" for result in results.values())
    strategy = results["long_short"]
    decision = evaluate_gates(strategy["metrics"], results["buy_and_hold"]["metrics"],
                              strategy["direction_changes"], reconciled)
    informational = {}
    if start <= INFORMATIONAL_START:
        for name, factory in (("long_short", lambda: trend_decider(True)), ("buy_and_hold", buy_and_hold_decider)):
            run = _run(candles, funding, INFORMATIONAL_START, EXAM_END, factory)
            informational[name] = {key: run["metrics"][key] for key in
                                   ("net_return", "sharpe", "max_drawdown", "yearly_returns")}
    return {"results": results, "decision": decision, "reconciled": reconciled,
            "informational_2024_2026": informational}


def _pct(value) -> str:
    return "N/D" if value is None else f"{Decimal(value) * 100:.2f}%"


def markdown(report: dict) -> str:
    lines = [f"# {EXAM_ID}", "", f"Rule: `{CONFIG_ID}` (unchanged). Status: **{report['status']}**.", ""]
    if report["status"] == "BLOCKED":
        return "\n".join(lines + [f"BLOCKED (not an evaluation): {report.get('error')}", ""])
    filled = report.get("daily_archive_days") or []
    lines += [f"Exam period: {report['exam_period'][0]} to {report['exam_period'][1]} "
              f"(data from {report['data_start']}).",
              "Days missing from monthly archives, taken from official daily archives (amendment 1): "
              + (", ".join(filled) if filled else "none") + ".", "",
              f"## Decision: **{report['decision']['decision']}** "
              f"({report['decision']['criteria_passed']}/{report['decision']['criteria_total']} gates)", "",
              "| Gate | Actual | Required | Passed |", "|---|---|---|---|"]
    for row in report["decision"]["criteria"]:
        lines.append(f"| {row['name']} | {row['actual']} | {row['required']} | {'yes' if row['passed'] else 'NO'} |")
    lines += ["", "| Portfolio | Net return | Sharpe | Max drawdown | Direction changes |", "|---|---|---|---|---|"]
    for name, result in report["results"].items():
        m = result["metrics"]
        sharpe = "N/D" if m["sharpe"] is None else f"{Decimal(m['sharpe']):.3f}"
        lines.append(f"| {name} | {_pct(m['net_return'])} | {sharpe} | {_pct(m['max_drawdown'])} | "
                     f"{result['direction_changes']} |")
    lines += ["", "Yearly (long/short): " + ", ".join(
        f"{year} {_pct(value)}" for year, value in report["results"]["long_short"]["metrics"]["yearly_returns"].items())]
    info = report.get("informational_2024_2026") or {}
    if info:
        lines += ["", "Informational only, 2024-01-01 to 2026-11-27 (not part of the decision): " + "; ".join(
            f"{name} {_pct(v['net_return'])}, max drawdown {_pct(v['max_drawdown'])}" for name, v in info.items())]
    lines += ["", "PAPER research only. A GO authorizes only adding SOL for demo practice and forward PAPER.", ""]
    return "\n".join(lines)


def main(argv=None, fetch=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--confirm-single-evaluation", action="store_true")
    args = parser.parse_args(argv)
    if not (args.confirm_single_evaluation and os.environ.get("AI_TRADER_SOL_EXAM_CONFIRMED") == "YES"):
        parser.error("El examen de SOL se evalúa una sola vez: requiere --confirm-single-evaluation "
                     "y AI_TRADER_SOL_EXAM_CONFIRMED=YES")
    base = {"exam_id": EXAM_ID, "rule_config_id": CONFIG_ID, "symbol": SYMBOL,
            "report_generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "github_run_id": os.environ.get("GITHUB_RUN_ID"), "git_commit": os.environ.get("GITHUB_SHA"),
            "safety": {"exchange_credentials_used": False, "exchange_orders_submitted": False,
                       "live_trading_authorized": False,
                       "data_source": "data.binance.vision public monthly files, plus daily files only for days missing from a monthly file (all checksummed)"}}
    exit_code = 0
    try:
        history = load_sol_history(fetch or default_fetch)
        exam = run_exam(history)
        report = {**base, "status": "COMPLETED" if exam["reconciled"] else "BLOCKED",
                  "data_start": str(history["data_start"]),
                  "exam_period": [str(history["exam_start"]), str(EXAM_END)],
                  "decision": exam["decision"], "results": exam["results"],
                  "informational_2024_2026": exam["informational_2024_2026"],
                  "daily_archive_days": history["daily_archive_days"],
                  "provenance": history["provenance"]}
        if not exam["reconciled"]:
            report["error"] = "Ledger no reconciliado: " + json.dumps(
                {n: r["reconciliation"] for n, r in exam["results"].items()}, default=str)
            exit_code = 1
    except (VisionDataError, TrendSimulationError) as error:
        report = {**base, "status": "BLOCKED", "error": f"{type(error).__name__}: {error}"}
        exit_code = 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    text = markdown(report)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
