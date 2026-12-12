#!/usr/bin/env python3
"""Run the pre-registered EMA cross 6h v1 experiment (PAPER research).

Pre-registration: docs/research/ema-cross-6h-v1-preregistration.md

* ``--segment development`` downloads data only up to 2023-12-31, so hold-out
  data is never fetched during development runs.
* ``--segment holdout`` is evaluated once. It requires both
  ``--confirm-single-holdout-evaluation`` and the environment variable
  ``AI_TRADER_HOLDOUT_CONFIRMED=YES``.

The full JSON report is always written. Exit code 0 means a valid decision
(GO, NO_GO or INFORMATIONAL_*). Exit code 1 means the run was BLOCKED by data
problems or an unreconciled ledger.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from services.binance_vision_data import VisionDataError
from services.binance_vision_intraday import load_symbol_history_6h
from services.ema_cross_6h import CONFIG_ID, DATA_START, SEGMENTS, SYMBOLS, run_segment
from services.trend_long_short import TrendSimulationError


def summarize(report: dict) -> dict:
    summary = {"config_id": report["config_id"], "segment": report.get("segment"),
               "status": report["status"], "decision": report.get("decision", {}).get("decision")}
    for name, result in report.get("results", {}).items():
        metrics = result["metrics"]
        summary[name] = {
            "net_return": metrics["net_return"], "sharpe": metrics["sharpe"],
            "max_drawdown": metrics["max_drawdown"], "yearly_returns": metrics["yearly_returns"],
            "trade_stats": result["trade_stats"], "liquidations": result["liquidations"],
            "reconciliation": {s: v["status"] if v["status"] == "RECONCILED" else v
                               for s, v in result["reconciliation"].items()},
        }
    if "decision" in report:
        summary["criteria"] = report["decision"]["criteria"]
    if "error" in report:
        summary["error"] = report["error"]
    return summary


def trades_markdown(report: dict) -> str:
    """Every long/short trade with its exit reason, for the published journal."""
    lines = [f"# Trades: {report['config_id']} ({report['segment']})", "",
             "| Symbol | Direction | Entry (UTC) | Exit (UTC) | Exit reason | Net P&L (USDT) |",
             "|---|---|---|---|---|---:|"]
    sleeves = report["results"]["long_short"]["sleeves"]
    for symbol in SYMBOLS:
        for trade in sleeves[symbol]["trades"]:
            lines.append(f"| {symbol} | {trade['direction']} | {trade['entry_bar']} | {trade['exit_bar']} | "
                         f"{trade['exit_reason']} | {float(trade['net_pnl']):,.2f} |")
    return "\n".join(lines) + "\n"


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
                   "data_source": "data.binance.vision public monthly 6h files (checksummed)"},
    }
    exit_code = 0
    try:
        histories, provenance = {}, {}
        for symbol in SYMBOLS:
            kwargs = {} if fetch is None else {"fetch": fetch}
            data = load_symbol_history_6h(symbol, DATA_START, end, **kwargs)
            histories[symbol] = {"candles": data["candles"], "funding": data["funding"]}
            provenance[symbol] = data["provenance"]
        report = {**base, **run_segment(histories, args.segment), "provenance": provenance}
        reconciled = all(item["status"] == "RECONCILED"
                         for result in report["results"].values()
                         for item in result["reconciliation"].values())
        report["status"] = "COMPLETED" if reconciled else "BLOCKED"
        if not reconciled:
            exit_code = 1
    except (VisionDataError, TrendSimulationError) as error:
        report = {**base, "status": "BLOCKED", "error": f"{type(error).__name__}: {error}",
                  "decision": {"decision": "NO_GO", "data_integrity_blocked": True,
                               "criteria": [], "live_trading_authorized": False}}
        exit_code = 1

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(summarize(report), indent=2, sort_keys=True, default=str))
    if report["status"] == "COMPLETED":
        output.with_suffix(".trades.md").write_text(trades_markdown(report), encoding="utf-8")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
