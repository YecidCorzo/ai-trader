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
        self.diagnostics = SnapshotStore(root / "diagnostics", kind="diagnostic", fault=fault)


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


EXPECTED_ROWS = {"spot_BTCUSDT_1d_2024": 366, "perp_BTCUSDT_1d_2024": 366, "funding_BTCUSDT_2024": 1098}
FAULT_STAGES = ("after_temp_write", "after_data_file", "after_manifest", "before_register")


def object_fingerprint(store: SnapshotStore) -> dict:
    """SHA-256 of every file under objects/ (to prove originals stay intact)."""
    root = store.root / "objects"
    return {p.relative_to(store.root).as_posix(): sha_file(p) for p in sorted(root.rglob("*")) if p.is_file()}


def datasets_evidence(tmp: Path, state: dict) -> dict:
    out = {"builds": {}, "identical_between_builds": {}}
    workspaces = {}
    for build in ("A", "B"):  # two independent reads into two empty workspaces
        ws = Workspace(tmp / f"build_{build}")
        workspaces[build] = ws
        fetches = reference_fetches()
        if build == "A":
            state["fetches"] = fetches
        out["builds"][build] = {}
        for name, fetched in fetches.items():
            result = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
            result["quality_ok"] = fetched["quality"]["ok"]
            result["source_archives"] = len(fetched["provenance"].get("archives", [])) or None
            out["builds"][build][name] = result
    for name in EXPECTED_ROWS:
        a, b = out["builds"]["A"].get(name, {}), out["builds"]["B"].get(name, {})
        out["identical_between_builds"][name] = {
            "content_sha256": bool(a) and a.get("content_sha256") == b.get("content_sha256"),
            "file_sha256": bool(a) and a.get("file_sha256") == b.get("file_sha256"),
            "file_bytes": bool(a) and bool(b) and a.get("kind") == b.get("kind") == "dataset"
            and sha_file(workspaces["A"].research.root / a["relative_path"])
            == sha_file(workspaces["B"].research.root / b["relative_path"]),
        }
    ws = workspaces["A"]
    state["workspace_A"] = ws
    state["spot_content_sha256"] = out["builds"]["A"]["spot_BTCUSDT_1d_2024"]["content_sha256"]
    out["reconstruction"] = {}
    for name, result in out["builds"]["A"].items():
        if result["kind"] == "dataset":
            rebuilt = pipeline.reconstruct(ws.db, ws.research, result["ref"])
            rebuilt.pop("records")
            rebuilt["matches_build_hash"] = rebuilt["reconstructed_content_sha256"] == result["content_sha256"]
            out["reconstruction"][name] = rebuilt
    out["verify"] = pipeline.verify_datasets(ws.db, ws.research)
    out["records_without_file"] = pipeline.dangling_records(ws.db, ws.research, ws.diagnostics)
    out["knowledge_core_integrity"] = kc.verify_integrity(ws.db)
    state["originals_before"] = object_fingerprint(ws.research)
    # Re-reading identical data reuses the version.
    again = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics,
                                           reference_fetches()["perp_BTCUSDT_1d_2024"], actor="ci")
    out["reread_reuses_version"] = {"ref": again["ref"], "created": again["created"],
                                    "same_ref": again["ref"] == out["builds"]["A"]["perp_BTCUSDT_1d_2024"]["ref"]}
    # Tamper detection on workspace B (never on A).
    wb = workspaces["B"]
    target_result = out["builds"]["B"]["perp_BTCUSDT_1d_2024"]
    target = wb.research.root / target_result["relative_path"]
    raw = target.read_bytes()
    target.write_bytes(raw[:-9] + bytes([raw[-9] ^ 1]) + raw[-8:])
    tampered = pipeline.verify_datasets(wb.db, wb.research)
    out["tamper_detection"] = {"detected": not tampered["ok"],
                               "failing": [d["ref"] for d in tampered["datasets"] if not d["ok"]],
                               "expected": [target_result["ref"]]}
    return out


def revision_evidence(tmp: Path, state: dict) -> dict:
    """A provider revision (one real close changed within its range) creates v2 and keeps v1."""
    import copy
    fetched = copy.deepcopy(state["fetches"]["spot_BTCUSDT_1d_2024"])
    ws = Workspace(tmp / "revision")
    v1 = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
    record = fetched["records"][100]
    low, high = float(record["low"]), float(record["high"])
    record["close"] = f"{(low + high) / 2:.2f}"
    v2 = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
    verification = pipeline.verify_datasets(ws.db, ws.research)
    return {
        "v1": v1["ref"], "v2": v2["ref"], "v2_created": v2["created"],
        "hashes_differ": v1["content_sha256"] != v2["content_sha256"],
        "verify_ok": verification["ok"], "versions_checked": verification["checked"],
        "v1_reconstructs": pipeline.reconstruct(ws.db, ws.research, v1["ref"])["identical"],
        "v2_reconstructs": pipeline.reconstruct(ws.db, ws.research, v2["ref"])["identical"],
    }


def _crash_workspace(tmp: Path, name: str, fetched: dict, stage: str):
    def fault(current):
        if current == stage:
            raise FaultInjected(stage)
    ws = Workspace(tmp / name, fault=fault)
    crashed = False
    try:
        pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci", fault=fault)
    except FaultInjected:
        crashed = True
    ws.research._fault = ws.diagnostics._fault = (lambda s: None)
    return ws, crashed


def failure_evidence(tmp: Path, state: dict) -> dict:
    fetched = state["fetches"]["spot_BTCUSDT_1d_2024"]
    # Expected hash = the one produced by the clean build (identity header included).
    reference = state["spot_content_sha256"]
    out = {"reference_content_sha256": reference, "stages": {}}
    for stage in FAULT_STAGES:
        ws, crashed = _crash_workspace(tmp, f"crash_{stage}", fetched, stage)
        datasets_after_crash = len(kc.list_datasets(ws.db))
        before = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="ci")
        recovered = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="ci", action="register")
        registered_by_recover = [o.get("registered_as") for o in recovered["stores"][0]["orphans"]
                                 if o.get("registered_as")]
        reread = None
        if not kc.list_datasets(ws.db):  # nothing registrable: a new read stores and registers it again
            reread = pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")["ref"]
        verification = pipeline.verify_datasets(ws.db, ws.research)
        out["stages"][stage] = {
            "crashed": crashed,
            "datasets_after_crash": datasets_after_crash,
            "orphans_found": [o["content_sha256"] for o in before["stores"][0]["orphans"]],
            "orphans_intact": [o["intact"] for o in before["stores"][0]["orphans"]],
            "temp_files_found": len(before["stores"][0]["temp_files"]),
            "registered_by_recover": registered_by_recover,
            "quarantined": sum(len(o.get("quarantined", [])) for o in recovered["stores"][0]["orphans"])
            + len(recovered["stores"][0].get("temp_quarantined", [])),
            "registered_by_new_read": reread,
            "verify_ok_after_recovery": verification["ok"],
            "content_sha256_after_recovery": [d["content_sha256"] for d in verification["datasets"]],
            "records_without_file": pipeline.dangling_records(ws.db, ws.research, ws.diagnostics),
        }
    # Failure inside the SQLite transaction (after the files were stored).
    ws = Workspace(tmp / "crash_in_transaction")
    original = kc.KnowledgeCore._audit

    def failing_audit(self, *args, **kwargs):
        raise RuntimeError("fallo simulado dentro de la transacción")
    kc.KnowledgeCore._audit = failing_audit
    try:
        try:
            pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
            crashed = False
        except RuntimeError:
            crashed = True
    finally:
        kc.KnowledgeCore._audit = original
    rows = ws.db.execute("SELECT COUNT(*) FROM dataset_snapshots").fetchone()[0]
    recovered = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="ci", action="register")
    verification = pipeline.verify_datasets(ws.db, ws.research)
    out["stages"]["in_transaction"] = {
        "crashed": crashed, "datasets_after_crash": len(kc.list_datasets(ws.db)) if not crashed else rows,
        "snapshot_rows_after_crash": rows,
        "registered_by_recover": [o.get("registered_as") for o in recovered["stores"][0]["orphans"]
                                  if o.get("registered_as")],
        "verify_ok_after_recovery": verification["ok"],
        "content_sha256_after_recovery": [d["content_sha256"] for d in verification["datasets"]],
        "records_without_file": pipeline.dangling_records(ws.db, ws.research, ws.diagnostics),
    }
    return out


def damaged_orphan_evidence(tmp: Path, state: dict) -> dict:
    """Orphans with damaged data or inconsistent manifests are never registered."""
    from nexus.reproducibility import canonical_json
    fetched = state["fetches"]["spot_BTCUSDT_1d_2024"]

    def edit_manifest(mutate):
        def apply(ws, digest):
            path = ws.research.manifest_path(digest)
            manifest = json.loads(path.read_text(encoding="utf-8"))
            mutate(manifest)
            path.write_bytes((canonical_json(manifest) + "\n").encode("utf-8"))
        return apply

    def flip_data_byte(ws, digest):
        path = ws.research.data_path(digest)
        raw = path.read_bytes()
        path.write_bytes(raw[:-12] + bytes([raw[-12] ^ 0x55]) + raw[-11:])

    def recompress_non_canonical(ws, digest):
        import gzip
        path = ws.research.data_path(digest)
        other = gzip.compress(gzip.decompress(path.read_bytes()), compresslevel=1, mtime=123456)
        path.write_bytes(other)
        edit_manifest(lambda m: m.update(file_sha256=hashlib.sha256(other).hexdigest()))(ws, digest)

    def non_finite(token):
        def apply(ws, digest):
            path = ws.research.manifest_path(digest)
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["quality"]["coverage"] = "__NONFINITE__"
            text = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            path.write_text(text.replace('"__NONFINITE__"', token) + "\n", encoding="utf-8")
        return apply

    cases = {
        "intacto (control)": None,
        "byte de datos alterado": flip_data_byte,
        "manifiesto: content_sha256 incorrecto": edit_manifest(lambda m: m.update(content_sha256="0" * 64)),
        "manifiesto: file_sha256 incorrecto": edit_manifest(lambda m: m.update(file_sha256="f" * 64)),
        "manifiesto: row_count incorrecto": edit_manifest(lambda m: m.update(row_count=m["row_count"] + 1)),
        "manifiesto: data_file incorrecto": edit_manifest(lambda m: m.update(data_file="x.jsonl.gz")),
        "manifiesto: serialización no soportada": edit_manifest(lambda m: m.update(serialization="csv")),
        "manifiesto: falta quality": edit_manifest(lambda m: m.pop("quality")),
        "manifiesto: dataset incompleto": edit_manifest(lambda m: m["dataset"].pop("symbol")),
        "manifiesto: quality.ok falso": edit_manifest(lambda m: m["quality"].update(ok=False)),
        "manifiesto ausente": lambda ws, digest: ws.research.manifest_path(digest).unlink(),
        "manifiesto: identidad falsa (símbolo)": edit_manifest(lambda m: m["dataset"].update(symbol="ETHUSDT")),
        "manifiesto: periodo invertido": edit_manifest(
            lambda m: m["dataset"].update(period_start="2019-06-01", period_end="2018-01-01")),
        "manifiesto: quality ok con huecos": edit_manifest(
            lambda m: m["quality"].update(gaps=7, issues=[{"issue": "hueco"}])),
        "manifiesto: quality.issues no es lista": edit_manifest(lambda m: m["quality"].update(issues="xx")),
        "manifiesto: provenance inválida": edit_manifest(lambda m: m.update(provenance={"x": None})),
        "gzip no canónico con file_sha256 ajustado": recompress_non_canonical,
        "manifiesto: NaN": non_finite("NaN"),
        "manifiesto: Infinity": non_finite("Infinity"),
        "manifiesto: -Infinity": non_finite("-Infinity"),
    }
    out = {}
    for number, (name, damage) in enumerate(cases.items()):
        ws, crashed = _crash_workspace(tmp, f"damaged_{number}", fetched, "before_register")
        digest = ws.research.object_hashes()[0]
        if damage:
            damage(ws, digest)
        report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="ci", action="register")
        orphan = report["stores"][0]["orphans"][0]
        out[name] = {
            "crashed": crashed, "detected_problems": orphan["problems"],
            "registered_as": orphan.get("registered_as"), "quarantined_files": len(orphan.get("quarantined", [])),
            "datasets_after": len(kc.list_datasets(ws.db)),
            "records_without_file": pipeline.dangling_records(ws.db, ws.research, ws.diagnostics),
        }
    return out


def isolation_evidence(tmp: Path, state: dict) -> dict:
    trader = tmp / "trader" / "ai_trader.sqlite3"
    migrate_database(trader)
    before = {p.name: sha_file(p) for p in trader.parent.iterdir()}
    ws = Workspace(tmp / "isolation")
    for fetched in state["fetches"].values():
        pipeline.snapshot_and_register(ws.core, ws.research, ws.diagnostics, fetched, actor="ci")
    after = {p.name: sha_file(p) for p in trader.parent.iterdir() if p.name in before}
    return {"ai_trader_db_identical": bool(before) and before == after, "files": sorted(before)}


def originals_evidence(state: dict) -> dict:
    ws = state["workspace_A"]
    after = object_fingerprint(ws.research)
    verification = pipeline.verify_datasets(ws.db, ws.research)
    return {"files_checked": len(state["originals_before"]),
            "identical": bool(state["originals_before"]) and after == state["originals_before"],
            "verify_ok": verification["ok"]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    evidence = {"generated_at": datetime.now(timezone.utc).isoformat(), "errors": {}}
    state: dict = {}
    with tempfile.TemporaryDirectory(prefix="nexus-evidence-") as tmp_name:
        tmp = Path(tmp_name)
        steps = (("coverage_spot", measure_spot), ("coverage_perp", measure_perp),
                 ("datasets", lambda: datasets_evidence(tmp, state)),
                 ("revision", lambda: revision_evidence(tmp, state)),
                 ("failures", lambda: failure_evidence(tmp, state)),
                 ("damaged_orphans", lambda: damaged_orphan_evidence(tmp, state)),
                 ("isolation", lambda: isolation_evidence(tmp, state)),
                 ("originals", lambda: originals_evidence(state)))
        for key, func in steps:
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


def _all(values) -> bool:
    """True only for a non-empty collection whose items are all true (empty never passes)."""
    values = list(values)
    return bool(values) and all(values)


def acceptance(e: dict) -> dict:
    d = e.get("datasets") or {}
    builds = d.get("builds", {})
    same = d.get("identical_between_builds", {})
    rec = d.get("reconstruction", {})
    stages = (e.get("failures") or {}).get("stages", {})
    reference = (e.get("failures") or {}).get("reference_content_sha256")
    damaged = e.get("damaged_orphans") or {}
    revision = e.get("revision") or {}

    def reproducible(name):
        a, b = builds.get("A", {}).get(name, {}), builds.get("B", {}).get(name, {})
        return (a.get("kind") == b.get("kind") == "dataset" and a.get("row_count") == EXPECTED_ROWS[name]
                and _all(same.get(name, {}).values()))

    def recovered(stage, expect_recover_registration):
        s = stages.get(stage, {})
        ok = (s.get("crashed") is True and s.get("datasets_after_crash") == 0
              and s.get("verify_ok_after_recovery") is True
              and s.get("content_sha256_after_recovery") == [reference] and s.get("records_without_file") == [])
        if expect_recover_registration:
            return ok and s.get("registered_by_recover") == ["DS-0001@1"]
        return ok and not s.get("registered_by_recover") and s.get("registered_by_new_read") == "DS-0001@1" \
            and s.get("quarantined", 0) >= 1

    damaged_cases = [v for k, v in damaged.items() if k != "intacto (control)"]
    control = damaged.get("intacto (control)", {})
    return {
        "1_spot_dataset_reproducible": reproducible("spot_BTCUSDT_1d_2024"),
        "2_perp_dataset_reproducible": reproducible("perp_BTCUSDT_1d_2024") and reproducible("funding_BTCUSDT_2024"),
        "3_three_reconstructions_identical": set(rec) == set(EXPECTED_ROWS)
        and _all(r.get("identical") is True and r.get("matches_build_hash") is True for r in rec.values()),
        "4_integrity_verified": d.get("verify", {}).get("ok") is True and d.get("verify", {}).get("checked") == 3
        and d.get("tamper_detection", {}).get("failing") == d.get("tamper_detection", {}).get("expected")
        and bool(d.get("tamper_detection", {}).get("expected")),
        "5a_valid_orphans_registered_by_recover": bool(reference)
        and _all(recovered(s, True) for s in ("after_manifest", "before_register", "in_transaction"))
        and control.get("registered_as") == "DS-0001@1",
        "5b_damaged_orphans_never_registered": len(damaged_cases) >= 17
        and _all(c.get("registered_as") is None and c.get("datasets_after") == 0 and c.get("detected_problems")
                 and c.get("quarantined_files", 0) >= 1 for c in damaged_cases),
        "6_fs_sqlite_failures_simulated": set(stages) == set(FAULT_STAGES) | {"in_transaction"}
        and _all(s.get("crashed") is True for s in stages.values())
        and _all(recovered(s, False) for s in ("after_temp_write", "after_data_file")),
        "7_previous_versions_kept": revision.get("v1") == "DS-0001@1" and revision.get("v2") == "DS-0001@2"
        and revision.get("hashes_differ") is True and revision.get("v1_reconstructs") is True
        and revision.get("v2_reconstructs") is True and revision.get("versions_checked") == 2
        and revision.get("verify_ok") is True
        and d.get("reread_reuses_version", {}).get("created") is False
        and d.get("reread_reuses_version", {}).get("same_ref") is True,
        "8_no_records_without_file": d.get("records_without_file") == [] and len(stages) == 5
        and _all(s.get("records_without_file") == [] for s in stages.values())
        and _all(c.get("records_without_file") == [] for c in damaged.values()),
        "9_ai_trader_untouched": (e.get("isolation") or {}).get("ai_trader_db_identical") is True,
        "10_original_objects_intact": (e.get("originals") or {}).get("identical") is True
        and (e.get("originals") or {}).get("files_checked", 0) >= 6
        and (e.get("originals") or {}).get("verify_ok") is True,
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
    damaged = e.get("damaged_orphans") or {}
    if damaged:
        lines += ["", f"### Huérfanos dañados (recover --register): {len(damaged) - 1} casos dañados + 1 control", "", "| Caso | Registrado | Archivos en cuarentena | Primer problema detectado |",
                  "|---|---|---|---|"]
        for name, c in damaged.items():
            first = (c.get("detected_problems") or ["—"])[0]
            lines.append(f"| {name} | {c.get('registered_as') or 'no'} | {c.get('quarantined_files')} | {first} |")
    rv = e.get("revision") or {}
    if rv:
        lines += ["", f"Revisión simulada sobre datos reales: {rv.get('v1')} → {rv.get('v2')}; ambas versiones "
                  f"verifican y se reconstruyen: {rv.get('v1_reconstructs') and rv.get('v2_reconstructs')}"]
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
