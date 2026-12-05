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
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path

from services.binance_vision_data import VisionDataError, default_fetch
from services.trend_long_short import CONFIG_ID, TrendSimulationError
from services.trend_forward_record import (  # noqa: F401  (re-exported for callers and tests)
    FORWARD_START, MAX_STALENESS_DAYS, REFERENCE_PERIOD, build_report, latest_published_day,
)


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
