#!/usr/bin/env python3
"""Deflated Sharpe Ratio of the already evaluated trend long/short v1 hold-out (descriptive, issue #175).

The hold-out was evaluated once (GO, run 47062635950). This script rebuilds
the same long/short daily returns from the same checksummed public files,
checks that the Sharpe matches the published 0.5176, and reports how much of
that Sharpe could be explained by testing several hypotheses. It never
re-runs the gates, never produces a decision and never changes v1.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import json
import os
from pathlib import Path

from services.binance_vision_data import VisionDataError, load_symbol_history
from services.deflated_sharpe import deflated_sharpe
from services.trend_long_short import (
    CAPITAL, CONFIG_ID, DATA_START, SEGMENTS, SYMBOLS, TrendSimulationError, portfolio_metrics,
    simulate_sleeve, trend_decider,
)

PUBLISHED_SHARPE = Decimal("0.5175646597853888290248591447429800")
TRIALS = (1, 2, 3, 4, 5, 10, 20, 50)


def holdout_returns(fetch=None) -> tuple:
    start, end = SEGMENTS["holdout"]
    sleeves = []
    for symbol in SYMBOLS:
        kwargs = {} if fetch is None else {"fetch": fetch}
        data = load_symbol_history(symbol, DATA_START, end, **kwargs)
        sleeves.append(simulate_sleeve(data["candles"], data["funding"], start, end, CAPITAL / 2, trend_decider(True)))
    metrics = portfolio_metrics(sleeves, CAPITAL)
    curve = [CAPITAL] + [Decimal(p["equity"]) for p in metrics["equity_curve"]]
    return [curve[i] / curve[i - 1] - 1 for i in range(1, len(curve))], Decimal(metrics["sharpe"])


def build(fetch=None) -> dict:
    returns, sharpe = holdout_returns(fetch)
    if abs(sharpe - PUBLISHED_SHARPE) > Decimal("1e-9"):
        raise TrendSimulationError(f"Sharpe reconstruido {sharpe} distinto del publicado {PUBLISHED_SHARPE}")
    return {"config_id": CONFIG_ID, "status": "COMPLETED", "segment": "holdout (already evaluated)",
            "kind": "descriptive_deflated_sharpe", "decision_changed": False,
            "reconstructed_sharpe": str(sharpe), **deflated_sharpe(returns, TRIALS),
            "github_run_id": os.environ.get("GITHUB_RUN_ID"), "git_commit": os.environ.get("GITHUB_SHA")}


def markdown(report: dict) -> str:
    lines = ["## Deflated Sharpe · hold-out v1 (ya evaluado)", "",
             f"- Observaciones diarias: {report['observations']}",
             f"- Sharpe anualizado: {report['sharpe_annualized']:.4f} (publicado 0.5176)",
             f"- Asimetría: {report['skew']:.3f} · curtosis: {report['kurtosis']:.2f}",
             f"- PSR (probabilidad de Sharpe real > 0): {report['psr_vs_zero']:.3f}", "",
             "| Pruebas (N) | Sharpe esperado del mejor de N por azar (anual.) | DSR |", "|---:|---:|---:|"]
    lines += [f"| {r['trials']} | {r['sr0_annualized']:.3f} | {r['dsr']:.3f} |" for r in report["trials"]]
    lines += ["", f"_{report['assumption']}_"]
    return "\n".join(lines) + "\n"


def main(argv=None, fetch=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        report = build(fetch)
        text = markdown(report)
        code = 0
    except (VisionDataError, TrendSimulationError, ValueError) as error:
        report = {"config_id": CONFIG_ID, "status": "BLOCKED", "error": f"{type(error).__name__}: {error}"}
        text = f"## Deflated Sharpe: BLOCKED\n\n{report['error']}\n"
        code = 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
