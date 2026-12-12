"""NEXUS Phase 2, stage 1: evidence with REAL Binance data.

Runs in GitHub Actions (the development sandbox has no access to Binance).
Everything is written to temporary directories; nothing touches AI Trader.

1. Coverage, measured (not assumed):
   * spot: daily history of BTC/ETH/SOL (first/last candle, rows, gaps) and
     which intervals the API actually serves;
   * USDT-M perpetual: first/last published monthly archive (1d, 6h,
     funding) found by probing the published .CHECKSUM files, then the full
     daily klines and funding history loaded and checked.
2. Reference datasets for 2024 (spot 1d, perpetual 1d, funding), built twice
   from two independent reads in two empty workspaces; hashes compared.
3. Reconstruction from snapshots, verification, tamper detection.
4. Crash between filesystem and SQLite at every stage, then recovery.
5. AI Trader database byte-identical before/after.

Usage:  PYTHONPATH=backend python scripts/nexus/phase2_evidence.py --output artifacts/nexus_phase2_evidence.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from infrastructure.database import migrate_database  # noqa: E402  (only to build a throwaway AI Trader DB)
from nexus.datasets import pipeline  # noqa: E402
from nexus.datasets.store import FaultInjected, SnapshotStore  # noqa: E402
from nexus.ingestion.binance_perp import BinancePerpArchiveAdapter  # noqa: E402
from nexus.ingestion.binance_spot import BinanceSpotCandleAdapter  # noqa: E402
from nexus.datasets.records import funding_quality_report, kline_record, record_to_candle  # noqa: E402
from nexus.normalization.candles import quality_report  # noqa: E402
from nexus.storage import knowledge_core as kc  # noqa: E402
from nexus.storage.db import open_writable  # noqa: E402
from services import binance_vision_data as vision  # noqa: E402
from services import binance_vision_intraday as vision6h  # noqa: E402
from services.market_services import MarketService  # noqa: E402

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
SPOT_INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d")
REFERENCE = (date(2024, 1, 1), date(2024, 12, 31))


def iso(ms):
    return None if ms is None else datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


def month_list(first: date, last: date):
    out, (y, m) = [], (first.year, first.month)
    while (y, m) <= (last.year, last.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def published(url: str) -> bool:
    try:
        vision.default_fetch(url + ".CHECKSUM")
        return True
    except vision.NotPublishedError:
        return False


def first_last_published(url_for, months):
    """Binary search of the first published month, then the last one (archives are contiguous)."""
    lo, hi, first = 0, len(months) - 1, None
    while lo <= hi:
        mid = (lo + hi) // 2
        if published(url_for(*months[mid])):
            first, hi = mid, mid - 1
        else:
            lo = mid + 1
    if first is None:
        return None, None
    lo, hi, last = first, len(months) - 1, first
    while lo <= hi:
        mid = (lo + hi) // 2
        if published(url_for(*months[mid])):
            last, lo = mid, mid + 1
        else:
            hi = mid - 1
    fmt = lambda ym: f"{ym[0]:04d}-{ym[1]:02d}"  # noqa: E731
    return fmt(months[first]), fmt(months[last])


def summarise_quality(report: dict) -> dict:
    keys = ("ok", "rows", "first_open_time_ms", "last_open_time_ms", "expected_rows", "coverage", "duplicates",
            "gaps", "missing_candles", "out_of_order", "invalid_values", "forming", "interval_mismatch")
    out = {k: report.get(k) for k in keys if k in report}
    out["first"], out["last"] = iso(report.get("first_open_time_ms")), iso(report.get("last_open_time_ms"))
    out["gap_details"] = [i for i in report.get("issues", []) if i.get("issue") == "hueco"][:20]
    for item in out["gap_details"]:
        item["after"] = iso(item.get("after_open_time_ms"))
    return out


def measure_spot() -> dict:
    result = {"daily_history": {}, "intervals_served": {}}
    now_ms = int(time.time() * 1000)
    for symbol in SYMBOLS:
        rows = MarketService(symbol).get_candles(interval="1d", limit=5000, closed_only=True)
        records = [kline_record(r, symbol) for r in rows]
        candles = [record_to_candle(r, venue="binance", instrument_type="spot", symbol=symbol, interval="1d")
                   for r in records]
        summary = summarise_quality(quality_report(candles, interval="1d", now_ms=now_ms))
        summary["history_exhausted"] = len(rows) < 5000  # fewer than requested = the real start was reached
        result["daily_history"][symbol] = summary
    for interval in SPOT_INTERVALS:
        try:
            rows = MarketService("BTCUSDT").get_candles(interval=interval, limit=3, closed_only=True)
            result["intervals_served"][interval] = {"ok": len(rows) >= 1, "rows": len(rows)}
        except Exception as error:  # evidence: record the failure, keep measuring
            result["intervals_served"][interval] = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    return result


def measure_perp() -> dict:
    today = datetime.now(timezone.utc).date()
    months = month_list(date(2019, 1, 1), today)
    out = {}
    for symbol in SYMBOLS:
        entry = {
            "monthly_published": {
                "klines_1d": first_last_published(lambda y, m: vision.kline_url(symbol, y, m), months),
                "klines_6h": first_last_published(lambda y, m: vision6h.kline_6h_url(symbol, y, m), months),
                "funding": first_last_published(lambda y, m: vision.funding_url(symbol, y, m), months),
            }
        }
        first, last = entry["monthly_published"]["klines_1d"]
        if first:
            start = date.fromisoformat(first + "-01")
            ly, lm = map(int, last.split("-"))
            end = date(ly + (lm == 12), lm % 12 + 1, 1) - timedelta(days=1)
            adapter = BinancePerpArchiveAdapter()
            fetched = adapter.fetch_klines(symbol, "1d", start, end)
            candles = [record_to_candle(r, venue="binance", instrument_type="perpetual", symbol=symbol,
                                        interval="1d") for r in fetched["records"]]
            entry["daily_history"] = summarise_quality(
                quality_report(candles, interval="1d", now_ms=int(time.time() * 1000)))
            entry["daily_history"]["archives_verified"] = len(fetched["provenance"]["archives"])
        ffirst, flast = entry["monthly_published"]["funding"]
        if ffirst:
            start = date.fromisoformat(ffirst + "-01")
            ly, lm = map(int, flast.split("-"))
            end = date(ly + (lm == 12), lm % 12 + 1, 1) - timedelta(days=1)
            funding = BinancePerpArchiveAdapter().fetch_funding(symbol, start, end)
            first_ms = funding["quality"]["first_time_ms"]
            # Listing day: count missing days only from the first real event.
            real = funding_quality_report(
                funding["records"], period_start_ms=first_ms - first_ms % 86_400_000,
                period_end_ms=int(datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp() * 1000)
                + 86_400_000) if first_ms else funding["quality"]
            times = [r["funding_time_ms"] for r in funding["records"]]
            irregular = []
            for a, b in zip(times, times[1:]):
                hours = round((b - a) / 3_600_000, 3)
                if hours != 8.0:
                    if irregular and irregular[-1]["hours"] == hours and irregular[-1]["_last"] == a:
                        irregular[-1].update(to=iso(b), _last=b, intervals=irregular[-1]["intervals"] + 1)
                    else:
                        irregular.append({"from": iso(a), "to": iso(b), "hours": hours, "intervals": 1, "_last": b})
            for item in irregular:
                item.pop("_last")
            entry["funding_history"] = {
                "ok": real["ok"], "events": real["rows"], "first": iso(real["first_time_ms"]),
                "last": iso(real["last_time_ms"]), "missing_days": real["missing_days"],
                "duplicates": real["duplicates"], "observed_intervals_hours": real["observed_intervals_hours"],
                "archives_verified": len(funding["provenance"]["archives"]),
                "non_8h_intervals": irregular[:40],
            }
        out[symbol] = entry
    return out


class Workspace:
    def __init__(self, root: Path, fault=None):
        self.db = open_writable(root / "nexus.sqlite3")
        self.core = kc.KnowledgeCore(self.db)
        self.research = SnapshotStore(root / "snapshots", fault=fault)
        self.diagnostics = SnapshotStore(root / "diagnostics", fault=fault)


def reference_fetches() -> dict:
    start, end = REFERENCE
    perp = BinancePerpArchiveAdapter()
    return {
        "spot_BTCUSDT_1d_2024": BinanceSpotCandleAdapter().fetch_period("BTCUSDT", "1d", start, end),
        "perp_BTCUSDT_1d_2024": perp.fetch_klines("BTCUSDT", "1d", start, end),
        "funding_BTCUSDT_2024": perp.fetch_funding("BTCUSDT", start, end),
    }


def sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def datasets_evidence(tmp: Path) -> dict:
    out = {"builds": {}, "identical_between_builds": {}}
    workspaces = {}
    for build in ("A", "B"):  # two independent reads into two empty workspaces
        ws = Workspace(tmp / f"build_{build}")
        workspaces[build] = ws
        out["builds"][build] = {}
        for name, fetched in reference_fetches().items():
            result = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
            result["quality_ok"] = fetched["quality"]["ok"]
            result["source_archives"] = len(fetched["provenance"].get("archives", [])) or None
            out["builds"][build][name] = result
    for name in out["builds"]["A"]:
        a, b = out["builds"]["A"][name], out["builds"]["B"][name]
        out["identical_between_builds"][name] = {
            "content_sha256": a["content_sha256"] == b["content_sha256"],
            "file_sha256": a["file_sha256"] == b["file_sha256"],
            "file_bytes": sha_file(workspaces["A"].research.root / a["relative_path"])
            == sha_file(workspaces["B"].research.root / b["relative_path"]),
        }
    ws = workspaces["A"]
    out["reconstruction"] = {}
    for name, result in out["builds"]["A"].items():
        if result["kind"] == "dataset":
            rebuilt = pipeline.reconstruct(ws.db, ws.research, result["ref"])
            rebuilt.pop("records")
            out["reconstruction"][name] = rebuilt
    out["verify"] = pipeline.verify_datasets(ws.db, ws.research)
    out["records_without_file"] = pipeline.dangling_records(ws.db, ws.research, ws.diagnostics)
    out["knowledge_core_integrity"] = kc.verify_integrity(ws.db)
    # Re-reading identical data reuses the version (previous versions untouched).
    again = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics,
                                           reference_fetches()["perp_BTCUSDT_1d_2024"], actor="ci")
    out["reread_reuses_version"] = {"ref": again["ref"], "created": again["created"]}
    # Tamper detection on workspace B.
    wb = workspaces["B"]
    target_result = out["builds"]["B"]["perp_BTCUSDT_1d_2024"]
    target = wb.research.root / target_result["relative_path"]
    raw = target.read_bytes()
    target.write_bytes(raw[:-9] + bytes([raw[-9] ^ 1]) + raw[-8:])
    tampered = pipeline.verify_datasets(wb.db, wb.research)
    out["tamper_detection"] = {"detected": not tampered["ok"],
                               "failing": [d["ref"] for d in tampered["datasets"] if not d["ok"]]}
    return out


def failure_evidence(tmp: Path, fetched: dict) -> dict:
    out = {}
    for stage in ("after_temp_write", "after_data_file", "after_manifest", "before_register"):
        def fault(current, stage=stage):
            if current == stage:
                raise FaultInjected(stage)
        ws = Workspace(tmp / f"crash_{stage}", fault=fault)
        crashed = False
        try:
            pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci", fault=fault)
        except FaultInjected:
            crashed = True
        ws.research._fault = ws.diagnostics._fault = (lambda s: None)
        datasets_after_crash = len(kc.list_datasets(ws.db))
        before = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="ci")
        recovered = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="ci", action="register")
        if not kc.list_datasets(ws.db):  # data without manifest: a new read stores and registers it again
            pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
        verification = pipeline.verify_datasets(ws.db, ws.research)
        out[stage] = {
            "crashed": crashed,
            "datasets_after_crash": datasets_after_crash,
            "orphans_found": [o["content_sha256"][:12] for o in before["stores"][0]["orphans"]],
            "temp_files_found": len(before["stores"][0]["temp_files"]),
            "recover_actions": recovered["stores"][0],
            "verify_ok_after_recovery": verification["ok"],
            "content_sha256_after_recovery": [d["content_sha256"] for d in verification["datasets"]],
            "records_without_file": pipeline.dangling_records(ws.db, ws.research, ws.diagnostics),
        }
    return out


def isolation_evidence(tmp: Path) -> dict:
    trader = tmp / "trader" / "ai_trader.sqlite3"
    migrate_database(trader)
    before = {p.name: sha_file(p) for p in trader.parent.iterdir()}
    ws = Workspace(tmp / "isolation")
    for fetched in reference_fetches().values():
        pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
    after = {p.name: sha_file(p) for p in trader.parent.iterdir() if p.name in before}
    return {"ai_trader_db_identical": before == after, "files": sorted(before)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    evidence = {"generated_at": datetime.now(timezone.utc).isoformat(), "errors": {}}
    with tempfile.TemporaryDirectory(prefix="nexus-evidence-") as tmp_name:
        tmp = Path(tmp_name)
        for key, func in (("coverage_spot", measure_spot), ("coverage_perp", measure_perp),
                          ("datasets", lambda: datasets_evidence(tmp)),
                          ("failures", lambda: failure_evidence(tmp, reference_fetches()["spot_BTCUSDT_1d_2024"])),
                          ("isolation", lambda: isolation_evidence(tmp))):
            try:
                evidence[key] = func()
            except Exception:  # evidence must report every failure instead of stopping
                evidence["errors"][key] = traceback.format_exc()[-3000:]
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    checks = acceptance(evidence)
    output.with_suffix(".md").write_text(render_markdown(evidence, checks), encoding="utf-8")
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    return 0 if all(checks.values()) and not evidence["errors"] else 1


def acceptance(e: dict) -> dict:
    d, f = e.get("datasets", {}), e.get("failures", {})
    builds = d.get("builds", {}).get("A", {})
    return {
        "1_spot_dataset_reproducible": builds.get("spot_BTCUSDT_1d_2024", {}).get("kind") == "dataset"
        and all(d.get("identical_between_builds", {}).get("spot_BTCUSDT_1d_2024", {}).values() or [False]),
        "2_perp_dataset_reproducible": builds.get("perp_BTCUSDT_1d_2024", {}).get("kind") == "dataset"
        and all(d.get("identical_between_builds", {}).get("perp_BTCUSDT_1d_2024", {}).values() or [False])
        and all(d.get("identical_between_builds", {}).get("funding_BTCUSDT_2024", {}).values() or [False]),
        "3_reconstruction_identical": bool(d.get("reconstruction"))
        and all(r["identical"] for r in d["reconstruction"].values()),
        "4_integrity_verified": d.get("verify", {}).get("ok") is True
        and d.get("tamper_detection", {}).get("detected") is True,
        "5_orphans_recovered": bool(f) and all(s["verify_ok_after_recovery"] for s in f.values()),
        "6_fs_sqlite_failures_simulated": bool(f) and all(s["crashed"] for s in f.values()),
        "7_previous_versions_kept": d.get("reread_reuses_version", {}).get("created") is False,
        "8_no_records_without_file": d.get("records_without_file") == []
        and all(s["records_without_file"] == [] for s in f.values()),
        "9_ai_trader_untouched": e.get("isolation", {}).get("ai_trader_db_identical") is True,
    }


def render_markdown(e: dict, checks: dict) -> str:
    lines = ["## NEXUS Fase 2 · etapa 1 · evidencia con datos reales de Binance", "",
             f"Generado: {e['generated_at']}", "", "### Criterios de aceptación", ""]
    lines += [f"- {'✅' if ok else '❌'} {name}" for name, ok in checks.items()]
    if e["errors"]:
        lines += ["", "### Errores", ""] + [f"- **{k}**: `{v.strip().splitlines()[-1]}`" for k, v in e["errors"].items()]
    spot = e.get("coverage_spot", {})
    if spot:
        lines += ["", "### Cobertura medida — Binance spot (1d)", "",
                  "| Símbolo | Primera vela | Última vela | Filas | Huecos | Velas faltantes | Duplicadas | Inicio real alcanzado |",
                  "|---|---|---|---|---|---|---|---|"]
        for s, q in spot["daily_history"].items():
            lines.append(f"| {s} | {q['first']} | {q['last']} | {q['rows']} | {q['gaps']} | {q['missing_candles']} | "
                         f"{q['duplicates']} | {q['history_exhausted']} |")
        served = ", ".join(k for k, v in spot["intervals_served"].items() if v.get("ok"))
        lines += ["", f"Intervalos servidos por la API (comprobados): {served}"]
    perp = e.get("coverage_perp", {})
    if perp:
        lines += ["", "### Cobertura medida — Binance USDT-M perpetuo", "",
                  "| Símbolo | Meses 1d | Meses 6h | Meses funding | Primera vela 1d | Última vela 1d | Filas | Huecos | "
                  "Eventos funding | Días sin funding | Intervalos funding (h: nº) |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for s, p in perp.items():
            mp, dh, fh = p["monthly_published"], p.get("daily_history", {}), p.get("funding_history", {})
            lines.append(f"| {s} | {mp['klines_1d'][0]}→{mp['klines_1d'][1]} | {mp['klines_6h'][0]}→{mp['klines_6h'][1]} | "
                         f"{mp['funding'][0]}→{mp['funding'][1]} | {dh.get('first')} | {dh.get('last')} | {dh.get('rows')} | "
                         f"{dh.get('gaps')} | {fh.get('events')} | {fh.get('missing_days')} | "
                         f"{fh.get('observed_intervals_hours')} |")
        details = []
        for s, p in perp.items():
            for gap in p.get("daily_history", {}).get("gap_details", []):
                details.append(f"- {s} perpetuo 1d: faltan {gap.get('missing_candles')} vela(s) después de {gap.get('after')}")
            for run in p.get("funding_history", {}).get("non_8h_intervals", []):
                details.append(f"- {s} funding cada {run['hours']} h: {run['from']} → {run['to']} ({run['intervals']} intervalos)")
        for s, q in spot.get("daily_history", {}).items():
            for gap in q.get("gap_details", []):
                details.append(f"- {s} spot 1d: faltan {gap.get('missing_candles')} vela(s) después de {gap.get('after')}")
        if details:
            lines += ["", "#### Detalle de huecos e intervalos de funding distintos de 8 h", ""] + details
    d = e.get("datasets", {})
    if d:
        lines += ["", "### Datasets de referencia 2024 (dos lecturas independientes)", "",
                  "| Dataset | Ref | Filas | content_sha256 | file_sha256 | Idénticos A/B |", "|---|---|---|---|---|---|"]
        for name, r in d["builds"]["A"].items():
            same = all(d["identical_between_builds"][name].values())
            lines.append(f"| {name} | {r['ref']} | {r['row_count']} | `{r['content_sha256']}` | `{r['file_sha256']}` | "
                         f"{'sí' if same else 'NO'} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
