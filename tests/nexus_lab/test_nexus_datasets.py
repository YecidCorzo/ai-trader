"""Phase 2 stage 1: reproducible, verifiable and recoverable Binance datasets (offline)."""
import gzip
import os
import sqlite3
import unittest
from datetime import date, timedelta
from pathlib import Path

from nexus.datasets import pipeline
from nexus.datasets.canonical import (
    CanonicalFormatError, deterministic_gzip, from_canonical_jsonl, sha256_bytes, to_canonical_jsonl,
)
from nexus.datasets.store import FaultInjected, SnapshotStore, SnapshotStoreError
from nexus.ingestion.binance_perp import BinancePerpArchiveAdapter
from nexus.ingestion.binance_spot import BinanceSpotCandleAdapter
from nexus.storage import knowledge_core as kc
from nexus.storage.db import open_writable
from tests.nexus_lab.fixtures import FakeSpotService, FakeVision, daily_rows, day_ms, publish_perp_month
from tests.nexus_lab.helpers import temp_dir

START, END = date(2024, 1, 1), date(2024, 2, 29)
NOW_S = day_ms(date(2024, 4, 1)) / 1000


def spot_fetch(rows=None):
    FakeSpotService.rows = rows if rows is not None else daily_rows(date(2023, 11, 1), date(2024, 3, 30))
    adapter = BinanceSpotCandleAdapter(service_factory=FakeSpotService, clock=lambda: NOW_S)
    return adapter.fetch_period("BTCUSDT", "1d", START, END)


def vision_with(months=((2024, 1), (2024, 2)), **kwargs):
    vision = FakeVision()
    for year, month in months:
        publish_perp_month(vision, "BTCUSDT", year, month, **kwargs)
    return vision


class Workspace:
    """A fresh NEXUS database plus research and diagnostics stores."""

    def __init__(self, root: Path, fault=None):
        self.root = root
        self.db = open_writable(root / "nexus.sqlite3")
        self.core = kc.KnowledgeCore(self.db, code_commit="test")
        self.research = SnapshotStore(root / "snapshots", fault=fault)
        self.diagnostics = SnapshotStore(root / "diagnostics", fault=fault)

    def snapshot(self, fetched, fault=None):
        return pipeline.snapshot_and_register(self.core, self.research, self.diagnostics, fetched,
                                              actor="test", fault=fault)

    def close(self):
        self.db.close()


class CanonicalTests(unittest.TestCase):
    def test_same_content_same_bytes_whatever_the_key_order(self):
        a = to_canonical_jsonl([{"b": "1.10", "a": 2}, {"a": 3, "b": "x"}])
        b = to_canonical_jsonl([{"a": 2, "b": "1.10"}, {"b": "x", "a": 3}])
        self.assertEqual(a, b)
        self.assertEqual(a, b'{"a":2,"b":"1.10"}\n{"a":3,"b":"x"}\n')
        self.assertEqual(from_canonical_jsonl(a), [{"a": 2, "b": "1.10"}, {"a": 3, "b": "x"}])

    def test_gzip_is_deterministic_and_has_no_timestamp(self):
        data = to_canonical_jsonl([{"i": i} for i in range(500)])
        first, second = deterministic_gzip(data), deterministic_gzip(data)
        self.assertEqual(first, second)
        self.assertEqual(first[4:8], b"\x00\x00\x00\x00")  # MTIME field
        self.assertEqual(gzip.decompress(first), data)
        self.assertNotEqual(sha256_bytes(first), sha256_bytes(data))

    def test_non_canonical_content_is_rejected(self):
        for raw in (b'{"b":1,"a":2}\n', b'{"a": 1}\n', b'{"a":1}', b"not json\n", b'{"a":NaN}\n'):
            with self.subTest(raw=raw), self.assertRaises(CanonicalFormatError):
                from_canonical_jsonl(raw)
        with self.assertRaises(ValueError):
            to_canonical_jsonl([{"x": float("nan")}])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_dir()
        self.store = SnapshotStore(Path(self._tmp.name) / "s")

    def tearDown(self):
        self._tmp.cleanup()

    def test_write_is_idempotent_and_never_overwrites(self):
        first = self.store.write([{"a": 1}], {"dataset": {}, "provenance": {"run": 1}, "quality": {}})
        again = self.store.write([{"a": 1}], {"dataset": {}, "provenance": {"run": 2}, "quality": {}})
        self.assertEqual(first, again)  # the first manifest (first provenance) is kept
        self.assertEqual(self.store.read_manifest(first.content_sha256)["provenance"], {"run": 1})
        self.assertEqual(self.store.temp_files(), [])
        path = self.store.data_path(first.content_sha256)
        original = path.read_bytes()
        other = SnapshotStore(self.store.root)
        with self.assertRaises(SnapshotStoreError):
            other._write_once(path, b"otro contenido")
        self.assertEqual(path.read_bytes(), original)

    def test_verify_detects_every_kind_of_modification(self):
        snap = self.store.write([{"a": i} for i in range(50)], {"dataset": {}, "provenance": {}, "quality": {}})
        args = dict(file_sha256=snap.file_sha256, manifest_sha256=snap.manifest_sha256, row_count=50)
        self.assertEqual(self.store.verify_object(snap.content_sha256, **args), [])
        data = self.store.data_path(snap.content_sha256)
        manifest = self.store.manifest_path(snap.content_sha256)
        good_data, good_manifest = data.read_bytes(), manifest.read_bytes()
        tampered_content = deterministic_gzip(gzip.decompress(good_data).replace(b'"a":7', b'"a":8'))
        cases = {
            "byte alterado": lambda: data.write_bytes(good_data[:-9] + bytes([good_data[-9] ^ 1]) + good_data[-8:]),
            "truncado": lambda: data.write_bytes(good_data[: len(good_data) // 2]),
            "contenido cambiado y recomprimido": lambda: data.write_bytes(tampered_content),
            "ausente": lambda: data.unlink(),
            "manifiesto alterado": lambda: manifest.write_bytes(good_manifest.replace(b'"row_count":50', b'"row_count":51')),
            "manifiesto no es un objeto": lambda: manifest.write_bytes(b"null\n"),
            "manifiesto ilegible": lambda: manifest.write_bytes(b"\xff\xfe"),
        }
        for name, damage in cases.items():
            with self.subTest(case=name):
                damage()
                self.assertTrue(self.store.verify_object(snap.content_sha256, **args))
                data.write_bytes(good_data)
                manifest.write_bytes(good_manifest)
        self.assertEqual(self.store.verify_object(snap.content_sha256, **args), [])

    def test_any_single_corrupted_byte_is_reported_never_raised(self):
        snap = self.store.write([{"a": i} for i in range(50)], {"dataset": {}, "provenance": {}, "quality": {}})
        data = self.store.data_path(snap.content_sha256)
        good = data.read_bytes()
        for position in range(10, len(good)):  # every byte of the deflate stream and trailer
            with self.subTest(position=position):
                data.write_bytes(good[:position] + bytes([good[position] ^ 0xFF]) + good[position + 1:])
                self.assertTrue(self.store.verify_object(snap.content_sha256, file_sha256=snap.file_sha256))
                with self.assertRaises((SnapshotStoreError, CanonicalFormatError)):
                    self.store.load_records(snap.content_sha256)
        data.write_bytes(good)


class ReproducibilityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_dir()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_everything(self, name):
        ws = Workspace(self.base / name)
        vision = vision_with()
        perp = BinancePerpArchiveAdapter(fetch=vision, clock=lambda: NOW_S)
        results = {
            "spot": ws.snapshot(spot_fetch()),
            "perp": ws.snapshot(perp.fetch_klines("BTCUSDT", "1d", START, END)),
            "funding": ws.snapshot(perp.fetch_funding("BTCUSDT", START, END)),
        }
        return ws, results

    def test_two_independent_builds_give_identical_hashes_and_files(self):
        ws_a, a = self.run_everything("a")
        ws_b, b = self.run_everything("b")
        for key in ("spot", "perp", "funding"):
            with self.subTest(dataset=key):
                self.assertEqual(a[key]["kind"], "dataset")
                for field in ("content_sha256", "file_sha256", "row_count", "relative_path"):
                    self.assertEqual(a[key][field], b[key][field])
                self.assertEqual((ws_a.research.root / a[key]["relative_path"]).read_bytes(),
                                 (ws_b.research.root / b[key]["relative_path"]).read_bytes())
        self.assertEqual(a["spot"]["row_count"], 60)
        self.assertEqual(a["funding"]["row_count"], 60 * 3)
        ws_a.close()
        ws_b.close()

    def test_reconstruction_and_verification(self):
        ws, results = self.run_everything("a")
        for key, result in results.items():
            with self.subTest(dataset=key):
                rebuilt = pipeline.reconstruct(ws.db, ws.research, result["ref"])
                self.assertTrue(rebuilt["identical"])
                self.assertEqual(rebuilt["reconstructed_content_sha256"], result["content_sha256"])
        verification = pipeline.verify_datasets(ws.db, ws.research)
        self.assertTrue(verification["ok"], verification)
        self.assertEqual(verification["checked"], 3)
        self.assertEqual(pipeline.dangling_records(ws.db, ws.research, ws.diagnostics), [])
        self.assertTrue(kc.verify_integrity(ws.db)["ok"])
        # Tampering with one stored file is detected for that dataset only.
        target = ws.research.root / results["perp"]["relative_path"]
        raw = target.read_bytes()
        target.write_bytes(raw[:-9] + bytes([raw[-9] ^ 1]) + raw[-8:])
        verification = pipeline.verify_datasets(ws.db, ws.research)
        self.assertFalse(verification["ok"])
        self.assertEqual([d["ref"] for d in verification["datasets"] if not d["ok"]], [results["perp"]["ref"]])
        ws.close()

    def test_rereading_identical_data_reuses_the_version(self):
        ws, first = self.run_everything("a")
        again = ws.snapshot(spot_fetch())
        self.assertEqual((again["ref"], again["created"]), (first["spot"]["ref"], False))
        self.assertEqual(len(kc.list_datasets(ws.db)), 3)
        ws.close()

    def test_revised_source_data_creates_a_new_version_and_keeps_the_old_one(self):
        ws, first = self.run_everything("a")
        rows = daily_rows(date(2023, 11, 1), date(2024, 3, 30))
        index = next(i for i, r in enumerate(rows) if r[0] == day_ms(date(2024, 1, 15)))
        rows[index][4] = f"{float(rows[index][4]) + 1:.2f}"  # the provider revised one close (still within H/L)
        revised = ws.snapshot(spot_fetch(rows))
        self.assertEqual(revised["ref"], first["spot"]["ref"].replace("@1", "@2"))
        self.assertNotEqual(revised["content_sha256"], first["spot"]["content_sha256"])
        verification = pipeline.verify_datasets(ws.db, ws.research)
        self.assertTrue(verification["ok"])
        self.assertEqual(verification["checked"], 4)
        self.assertTrue(pipeline.reconstruct(ws.db, ws.research, first["spot"]["ref"])["identical"])
        ws.close()


class DefectiveDataTests(unittest.TestCase):
    def test_incomplete_period_goes_to_diagnostics_not_datasets(self):
        with temp_dir() as tmp:
            ws = Workspace(Path(tmp))
            rows = [r for r in daily_rows(date(2023, 11, 1), date(2024, 3, 30)) if r[0] != day_ms(date(2024, 2, 1))]
            result = ws.snapshot(spot_fetch(rows))
            self.assertEqual(result["kind"], "diagnostic")
            self.assertTrue(result["ref"].startswith("DG-"))
            self.assertEqual(kc.list_datasets(ws.db), [])
            diag = kc.list_diagnostics(ws.db)[0]
            self.assertIn("hueco", diag["reason"])
            self.assertTrue((ws.diagnostics.root / diag["relative_path"]).is_file())
            self.assertEqual(ws.research.object_hashes(), [])
            ws.close()

    def test_bad_archive_checksum_is_refused(self):
        vision = vision_with(corrupt_checksum=True)
        with self.assertRaises(ValueError):
            BinancePerpArchiveAdapter(fetch=vision).fetch_klines("BTCUSDT", "1d", START, END)

    def test_unpublished_month_is_refused_not_filled(self):
        vision = vision_with(months=((2024, 1),))
        with self.assertRaises(ValueError):
            BinancePerpArchiveAdapter(fetch=vision).fetch_klines("BTCUSDT", "1d", START, END)

    def test_missing_funding_day_is_not_ok(self):
        vision = vision_with(funding_every_hours=48)
        result = BinancePerpArchiveAdapter(fetch=vision, clock=lambda: NOW_S).fetch_funding("BTCUSDT", START, END)
        self.assertFalse(result["quality"]["ok"])
        self.assertGreater(result["quality"]["missing_days"], 0)
        self.assertIn("48.0", result["quality"]["observed_intervals_hours"])


class PerpAdapterTests(unittest.TestCase):
    def test_headerless_and_microsecond_archives_give_the_same_records(self):
        with_header = BinancePerpArchiveAdapter(fetch=vision_with(), clock=lambda: NOW_S)
        headerless = BinancePerpArchiveAdapter(fetch=vision_with(header=False, micro=True), clock=lambda: NOW_S)
        a = with_header.fetch_klines("BTCUSDT", "1d", START, END)
        b = headerless.fetch_klines("BTCUSDT", "1d", START, END)
        self.assertEqual(a["records"], b["records"])
        self.assertTrue(a["quality"]["ok"], a["quality"])
        self.assertEqual(a["records"][0]["open_time_ms"], day_ms(START))
        self.assertEqual(a["records"][0]["volume"], "1000.125")  # exact source text
        self.assertEqual(set(a["records"][0]), {"open_time_ms", "close_time_ms", "open", "high", "low", "close",
                                                "volume", "quote_volume", "trades", "taker_buy_base_volume",
                                                "taker_buy_quote_volume"})

    def test_provenance_lists_every_verified_archive(self):
        vision = vision_with()
        result = BinancePerpArchiveAdapter(fetch=vision, clock=lambda: NOW_S).fetch_klines("BTCUSDT", "1d", START, END)
        archives = result["provenance"]["archives"]
        self.assertEqual(len(archives), 2)
        self.assertTrue(all(a["checksum_verified"] and len(a["archive_sha256"]) == 64 for a in archives))
        self.assertTrue(all(url.startswith("https://data.binance.vision/") for url in vision.requests))

    def test_spot_period_must_be_closed_and_complete(self):
        FakeSpotService.rows = daily_rows(date(2023, 11, 1), date(2024, 3, 30))
        adapter = BinanceSpotCandleAdapter(service_factory=FakeSpotService, clock=lambda: NOW_S)
        with self.assertRaises(ValueError):
            adapter.fetch_period("BTCUSDT", "1d", date(2024, 3, 1), date(2024, 4, 5))
        partial = adapter.fetch_period("BTCUSDT", "1d", date(2023, 10, 1), date(2023, 12, 31))
        self.assertFalse(partial["quality"]["ok"])
        self.assertFalse(partial["quality"]["period_complete"])


class FailureAndRecoveryTests(unittest.TestCase):
    """Crash simulation between the filesystem and SQLite, at every stage."""

    def setUp(self):
        self._tmp = temp_dir()
        self.base = Path(self._tmp.name)
        clean = Workspace(self.base / "clean")
        self.reference = clean.snapshot(spot_fetch())
        clean.close()

    def tearDown(self):
        self._tmp.cleanup()

    def crash(self, stage, name):
        def fault(current):
            if current == stage:
                raise FaultInjected(stage)
        ws = Workspace(self.base / name, fault=fault)
        with self.assertRaises(FaultInjected):
            ws.snapshot(spot_fetch(), fault=fault)
        ws.research._fault = lambda stage: None
        return ws

    def assert_no_dataset_without_file(self, ws):
        self.assertEqual(pipeline.dangling_records(ws.db, ws.research, ws.diagnostics), [])

    def test_crash_after_temp_write_leaves_only_a_temporary_file(self):
        ws = self.crash("after_temp_write", "t")
        self.assertEqual(kc.list_datasets(ws.db), [])
        self.assertEqual(ws.research.object_hashes(), [])
        report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t")
        self.assertEqual(len(report["stores"][0]["temp_files"]), 1)
        report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t", action="quarantine")
        self.assertEqual(len(report["stores"][0]["temp_quarantined"]), 1)
        self.assertEqual(ws.research.temp_files(), [])
        self.assertTrue(any((ws.research.root / "quarantine").iterdir()))
        self.assertEqual(ws.snapshot(spot_fetch())["content_sha256"], self.reference["content_sha256"])
        self.assert_no_dataset_without_file(ws)
        ws.close()

    def test_crash_after_data_file_or_manifest_or_before_register_is_recoverable(self):
        for stage in ("after_data_file", "after_manifest", "before_register"):
            with self.subTest(stage=stage):
                ws = self.crash(stage, stage)
                self.assertEqual(kc.list_datasets(ws.db), [])
                self.assert_no_dataset_without_file(ws)
                report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t")
                orphans = report["stores"][0]["orphans"]
                self.assertEqual([o["content_sha256"] for o in orphans], [self.reference["content_sha256"]])
                if stage == "after_data_file":
                    # Data file without manifest: intact data, but nothing to register it from.
                    self.assertFalse(orphans[0]["intact"])
                    report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t",
                                              action="register")
                    self.assertIn("quarantined", report["stores"][0]["orphans"][0])
                    self.assertEqual(kc.list_datasets(ws.db), [])
                    result = ws.snapshot(spot_fetch())  # a new read stores and registers it again
                    self.assertEqual(result["content_sha256"], self.reference["content_sha256"])
                else:
                    self.assertTrue(orphans[0]["intact"])
                    report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t",
                                              action="register")
                    self.assertEqual(report["stores"][0]["orphans"][0]["registered_as"], "DS-0001@1")
                verification = pipeline.verify_datasets(ws.db, ws.research)
                self.assertTrue(verification["ok"], verification)
                self.assertEqual(verification["datasets"][0]["content_sha256"], self.reference["content_sha256"])
                self.assertEqual(pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics,
                                                  actor="t")["stores"][0]["orphans"], [])
                self.assert_no_dataset_without_file(ws)
                ws.close()

    def test_crash_inside_the_database_transaction_rolls_back_everything(self):
        ws = Workspace(self.base / "tx")
        original = kc.KnowledgeCore._audit

        def failing_audit(self, *args, **kwargs):
            raise sqlite3.OperationalError("disco lleno (simulado)")

        kc.KnowledgeCore._audit = failing_audit
        try:
            with self.assertRaises(sqlite3.OperationalError):
                ws.snapshot(spot_fetch())
        finally:
            kc.KnowledgeCore._audit = original
        self.assertEqual(ws.db.execute("SELECT COUNT(*) FROM dataset_snapshots").fetchone()[0], 0)
        self.assertEqual(kc.list_datasets(ws.db), [])
        report = pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t", action="register")
        self.assertEqual(report["stores"][0]["orphans"][0]["registered_as"], "DS-0001@1")
        self.assertTrue(pipeline.verify_datasets(ws.db, ws.research)["ok"])
        self.assertTrue(kc.verify_integrity(ws.db)["ok"])
        self.assert_no_dataset_without_file(ws)
        ws.close()

    def test_a_dataset_whose_file_disappears_is_reported(self):
        ws = Workspace(self.base / "gone")
        result = ws.snapshot(spot_fetch())
        os.remove(ws.research.root / result["relative_path"])
        self.assertEqual(pipeline.dangling_records(ws.db, ws.research, ws.diagnostics), [result["ref"]])
        self.assertFalse(pipeline.verify_datasets(ws.db, ws.research)["ok"])
        ws.close()

    def test_registering_without_a_stored_snapshot_is_impossible(self):
        ws = Workspace(self.base / "raw")
        with self.assertRaises(sqlite3.IntegrityError):
            ws.db.execute(
                "INSERT INTO datasets (dataset_id, version, source, venue, instrument_type, symbol, interval, "
                "row_count, content_sha256, provenance_json, quality_json, created_at) "
                "VALUES ('DS-0001', 1, 's', 'binance', 'spot', 'BTCUSDT', '1d', 5, ?, '{}', '{\"ok\":true}', 'n')",
                ("e" * 64,))
        self.assertEqual(kc.list_datasets(ws.db), [])
        ws.close()


if __name__ == "__main__":
    unittest.main()
