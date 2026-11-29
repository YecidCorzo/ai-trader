#!/usr/bin/env python3
"""Run the pre-registered daily trend long/short v1 experiment (PAPER research).

Pre-registration: docs/research/trend-long-short-daily-v1-preregistration.md

* ``--segment development`` downloads data only up to 2023-12-31, so hold-out
  data is never fetched during development runs.
* ``--segment holdout`` is evaluated once. It requires both
  ``--confirm-single-holdout-evaluation`` and the environment variable
  ``AI_TRADER_HOLDOUT_CONFIRMED=YES``.

The full JSON report is always written. Exit code 0 means a valid decision
(GO, NO_GO or INFORMATIONAL_*). Exit code 1 means the run was BLOCKED by
data problems or an unreconciled ledger.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from services.binance_vision_data import VisionDataError, load_symbol_history
from services.strategy_journal import (
    build_trade_journal, cost_breakdown, journal_markdown, loss_breakdown, serialize_journal,
)
from services.trend_long_short import (
    CONFIG_ID, DATA_START, SEGMENTS, SYMBOLS, TrendSimulationError, run_segment,
)


def summarize(report: dict) -> dict:
    summary = {"config_id": report["config_id"], "segment": report.get("segment"),
               "status": report["status"], "decision": report.get("decision", {}).get("decision")}
    for name, result in report.get("results", {}).items():
        metrics = result["metrics"]
        summary[name] = {
            "net_return": metrics["net_return"], "sharpe": metrics["sharpe"],
            "max_drawdown": metrics["max_drawdown"], "yearly_returns": metrics["yearly_returns"],
            "direction_changes": result["direction_changes"],
            "exposure_changes": result["exposure_changes"],
            "liquidations": result["liquidations"],
            "fees": {s: v["fees"] for s, v in result["sleeves"].items()},
            "funding_paid": {s: v["funding_paid"] for s, v in result["sleeves"].items()},
            "reconciliation": {s: v["status"] if v["status"] == "RECONCILED" else v
                               for s, v in result["reconciliation"].items()},
        }
    if "decision" in report:
        summary["criteria"] = report["decision"]["criteria"]
    if "error" in report:
        summary["error"] = report["error"]
    return summary


def build_learning_section(report: dict, histories: dict):
    """Descriptive trade journal for the long/short strategy (never changes v1)."""
    try:
        journals = {
            symbol: build_trade_journal(report["results"]["long_short"]["sleeves"][symbol],
                                        histories[symbol]["candles"], symbol)
            for symbol in SYMBOLS
        }
    except TrendSimulationError as error:
        return {"journal_error": str(error)}, None
    trades = [segment for journal in journals.values() for segment in journal]
    breakdown, costs = loss_breakdown(trades), cost_breakdown(trades)
    text = journal_markdown(journals, breakdown, costs,
                            f"Trade journal: {CONFIG_ID} ({report['segment']})")
    return {"journal": {s: serialize_journal(j) for s, j in journals.items()},
            "loss_breakdown": breakdown, "costs": costs, "journal_markdown": text}, text


def main(argv=None, fetch=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--segment", choices=sorted(SEGMENTS), required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--confirm-single-holdout-evaluation", action="store_true")
    args = parser.parse_args(argv)

    if args.segment == "holdout" and not (
        args.confirm_single_holdout_evaluation
        and os.environ.get("AI_TRADER_HOLDOUT_CONFIRMED") == "YES"
    ):
        parser.error("El hold-out se evalúa una sola vez: requiere "
                     "--confirm-single-holdout-evaluation y AI_TRADER_HOLDOUT_CONFIRMED=YES")

    _, end = SEGMENTS[args.segment]
    base = {
        "config_id": CONFIG_ID,
        "segment": args.segment,
        "report_generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "github_run_number": os.environ.get("GITHUB_RUN_NUMBER"),
        "git_commit": os.environ.get("GITHUB_SHA"),
        "data_range": [str(DATA_START), str(end)],
        "safety": {"exchange_credentials_used": False, "exchange_orders_submitted": False,
                   "live_trading_authorized": False,
                   "data_source": "data.binance.vision public monthly files (checksummed)"},
    }
    exit_code = 0
    try:
        histories, provenance = {}, {}
        for symbol in SYMBOLS:
            kwargs = {} if fetch is None else {"fetch": fetch}
            data = load_symbol_history(symbol, DATA_START, end, **kwargs)
            histories[symbol] = {"candles": data["candles"], "funding": data["funding"]}
            provenance[symbol] = data["provenance"]
        report = {**base, **run_segment(histories, args.segment), "provenance": provenance}
        reconciled = all(item["status"] == "RECONCILED"
                         for result in report["results"].values()
                         for item in result["reconciliation"].values())
        report["status"] = "COMPLETED" if reconciled else "BLOCKED"
        if not reconciled:
            exit_code = 1
        else:
            report["learning"], _ = build_learning_section(report, histories)
    except (VisionDataError, TrendSimulationError) as error:
        report = {**base, "status": "BLOCKED", "error": f"{type(error).__name__}: {error}",
                  "decision": {"decision": "NO_GO", "data_integrity_blocked": True,
                               "criteria": [], "live_trading_authorized": False}}
        exit_code = 1

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(summarize(report), indent=2, sort_keys=True, default=str))
    if report.get("learning", {}).get("journal_markdown"):
        output.with_suffix(".journal.md").write_text(report["learning"]["journal_markdown"], encoding="utf-8")
        print(report["learning"]["journal_markdown"])
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
