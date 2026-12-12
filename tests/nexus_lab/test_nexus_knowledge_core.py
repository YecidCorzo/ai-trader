import sqlite3
import unittest
from pathlib import Path

from nexus.domain.models import ExperimentDesign
from nexus.domain.states import ExperimentStatus as S
from nexus.errors import ImmutableRecordError, InvalidTransitionError, NexusStorageError, RecordNotFoundError
from nexus.storage import knowledge_core as kc
from nexus.storage.db import APPLICATION_ID, MIGRATIONS_DIR, open_read_only, open_writable, schema_version
from tests.nexus_lab.helpers import design_dict, temp_dir


from tests.nexus_lab.fixtures import kline_records

K2, K2B, K1 = kline_records(2), kline_records(2, base=41000.0), kline_records(1, base=42000.0)


def design(**overrides):
    return ExperimentDesign.from_dict(design_dict(**overrides))


class KnowledgeCoreTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_dir()
        self.path = Path(self._tmp.name) / "nexus.sqlite3"
        self.db = open_writable(self.path)
        self.core = kc.KnowledgeCore(self.db, code_commit="test-commit")

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def approve_and_run(self, experiment_id):
        self.core.transition(experiment_id, S.APPROVED_FOR_EXPERIMENT, actor="PO", actor_type="human",
                             reason="Diseño revisado", approval_reference="acta-1")
        self.core.transition(experiment_id, S.RUNNING, actor="nexus", actor_type="system", reason="inicio")


class StorageTests(KnowledgeCoreTestCase):
    def test_schema_is_marked_and_versioned(self):
        self.assertEqual(self.db.execute("PRAGMA application_id").fetchone()[0], APPLICATION_ID)
        self.assertEqual(schema_version(self.db), len(list(MIGRATIONS_DIR.glob("*.sql"))))
        self.db.close()
        self.db = open_writable(self.path)  # reopening is idempotent
        self.assertEqual(schema_version(self.db), len(list(MIGRATIONS_DIR.glob("*.sql"))))

    def test_refuses_a_foreign_sqlite_file(self):
        other = Path(self._tmp.name) / "other.sqlite3"
        connection = sqlite3.connect(other)
        connection.execute("CREATE TABLE paper_trades (id INTEGER)")
        connection.commit()
        connection.close()
        with self.assertRaises(NexusStorageError):
            open_writable(other)
        with self.assertRaises(NexusStorageError):
            open_read_only(other)

    def test_read_only_connection_cannot_write(self):
        ro = open_read_only(self.path)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                ro.execute("INSERT INTO experiments VALUES ('NX-0009', 't', 'x', 'y')")
        finally:
            ro.close()

    def test_missing_database_is_a_storage_error(self):
        with self.assertRaises(NexusStorageError):
            open_read_only(Path(self._tmp.name) / "missing.sqlite3")


class ExperimentLifecycleTests(KnowledgeCoreTestCase):
    def test_propose_records_everything_required(self):
        experiment_id = self.core.propose("Compresión de volatilidad", design(), actor="PO")
        self.assertEqual(experiment_id, "NX-0001")
        record = kc.get_experiment(self.db, experiment_id)
        self.assertEqual(record["status"], "PROPOSED")
        self.assertIsNone(record["approved_at"])
        v1 = record["versions"][0]
        for key in ("created_at", "code_commit", "config_sha256", "content_sha256", "environment"):
            self.assertTrue(v1[key])
        self.assertEqual(v1["code_commit"], "test-commit")
        self.assertEqual(v1["design"]["seeds"], [7])
        self.assertEqual(v1["design"]["holdout_start"], "2025-01-01")
        self.assertEqual(self.core.propose("Otra", design(), actor="PO"), "NX-0002")

    def test_cannot_propose_with_results(self):
        with self.assertRaises(ImmutableRecordError):
            self.core.propose("x", design(results={"sharpe": 2}), actor="PO")

    def test_full_lifecycle_keeps_history_and_approval_date(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        self.approve_and_run(experiment_id)
        self.core.add_version(experiment_id, design(results={"b": 0.12}, metrics={"brier": 0.24}),
                              actor="nexus", change_reason="Resultados del walk-forward")
        self.core.transition(experiment_id, S.VALIDATION_PENDING, actor="nexus", actor_type="system",
                             reason="Listo para validar")
        self.core.transition(experiment_id, S.REJECTED, actor="skeptic", actor_type="agent",
                             reason="No supera la referencia fuera de muestra")
        record = kc.get_experiment(self.db, experiment_id)
        self.assertEqual(record["status"], "REJECTED")
        self.assertIsNotNone(record["approved_at"])
        self.assertEqual([v["version"] for v in record["versions"]], [1, 2])
        self.assertEqual([e["to_status"] for e in record["status_history"]],
                         ["PROPOSED", "APPROVED_FOR_EXPERIMENT", "RUNNING", "VALIDATION_PENDING", "REJECTED"])
        # The negative result is kept and still readable.
        self.assertEqual(kc.list_experiments(self.db, "REJECTED")[0]["experiment_id"], experiment_id)

    def test_rejected_experiments_are_final(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        self.core.transition(experiment_id, S.REJECTED, actor="PO", actor_type="human", reason="no")
        with self.assertRaises(ImmutableRecordError):
            self.core.add_version(experiment_id, design(), actor="PO", change_reason="reabrir")
        with self.assertRaises(InvalidTransitionError):
            self.core.transition(experiment_id, S.PROPOSED, actor="PO", actor_type="human", reason="reabrir")

    def test_preregistered_design_is_frozen_after_approval(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        self.core.add_version(experiment_id, design(hypothesis="H1 revisada"), actor="PO",
                              change_reason="Revisión antes de aprobar")
        self.approve_and_run(experiment_id)
        for change in ({"hypothesis": "otra"}, {"holdout_end": "2026-06-30"},
                       {"parameters": {"window": 30}}, {"seeds": [8]}):
            with self.assertRaises(ImmutableRecordError):
                self.core.add_version(experiment_id, design(**{"hypothesis": "H1 revisada", **change}),
                                      actor="nexus", change_reason="intento")

    def test_design_stays_frozen_after_going_back_to_an_editable_state(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        self.approve_and_run(experiment_id)
        self.core.add_version(experiment_id, design(results={"sharpe": 0.1}), actor="nexus",
                              change_reason="Primeros resultados")
        self.core.transition(experiment_id, S.NEEDS_MORE_DATA, actor="agent1", actor_type="agent",
                             reason="Faltan datos")
        with self.assertRaises(ImmutableRecordError):
            self.core.add_version(experiment_id, design(hypothesis="H2 ajustada",
                                                        holdout_start="2024-01-01", holdout_end="2024-02-01"),
                                  actor="agent1", change_reason="reajuste")
        self.core.transition(experiment_id, S.PROPOSED, actor="PO", actor_type="human", reason="reabrir")
        with self.assertRaises(ImmutableRecordError):
            self.core.add_version(experiment_id, design(hypothesis="H2 ajustada"), actor="PO",
                                  change_reason="reajuste")
        # Outcome notes on the unchanged design are still allowed and kept as versions.
        self.core.add_version(experiment_id, design(limitations=["histórico insuficiente"]), actor="PO",
                              change_reason="Nota de limitación")
        self.assertEqual(kc.get_experiment(self.db, experiment_id)["current_version"], 3)

    def test_results_and_metrics_only_from_running_on(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        for outcome in ({"results": {"b": 1}}, {"metrics": {"sharpe": 3}}):
            with self.subTest(state="PROPOSED", **{"outcome": str(outcome)}), \
                    self.assertRaises(ImmutableRecordError):
                self.core.add_version(experiment_id, design(**outcome), actor="PO", change_reason="r")
        self.core.transition(experiment_id, S.APPROVED_FOR_EXPERIMENT, actor="PO", actor_type="human",
                             reason="Diseño revisado", approval_reference="acta-1")
        for outcome in ({"results": {"b": 1}}, {"metrics": {"sharpe": 3}}):
            with self.subTest(state="APPROVED_FOR_EXPERIMENT", **{"outcome": str(outcome)}), \
                    self.assertRaises(ImmutableRecordError):
                self.core.add_version(experiment_id, design(**outcome), actor="nexus", change_reason="r")
        self.assertEqual(kc.get_experiment(self.db, experiment_id)["current_version"], 1)
        self.core.transition(experiment_id, S.RUNNING, actor="nexus", actor_type="system", reason="inicio")
        self.assertEqual(self.core.add_version(experiment_id, design(results={"b": 1}, metrics={"brier": 0.2}),
                                               actor="nexus", change_reason="Resultados"), 2)
        # Later states keep the existing integrity rules.
        self.core.transition(experiment_id, S.VALIDATION_PENDING, actor="nexus", actor_type="system", reason="v")
        self.assertEqual(self.core.add_version(
            experiment_id, design(results={"b": 1}, metrics={"brier": 0.2},
                                  refutation_attempts=["permutación de etiquetas"]),
            actor="skeptic", change_reason="Refutación"), 3)
        with self.assertRaises(ImmutableRecordError):
            self.core.add_version(experiment_id, design(hypothesis="otra", results={"b": 1}),
                                  actor="nexus", change_reason="r")
        self.core.transition(experiment_id, S.NEEDS_MORE_DATA, actor="nexus", actor_type="system", reason="d")
        with self.assertRaises(ImmutableRecordError):
            self.core.add_version(experiment_id, design(results={"b": 2}), actor="nexus", change_reason="r")

    def test_agents_cannot_approve_or_promote(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        with self.assertRaises(InvalidTransitionError):
            self.core.transition(experiment_id, S.APPROVED_FOR_EXPERIMENT, actor="mathematician",
                                 actor_type="agent", reason="me gusta", approval_reference="x")
        self.assertEqual(kc.current_status(self.db, experiment_id), S.PROPOSED)

    def test_failed_write_leaves_nothing_behind(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        before = self.db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        with self.assertRaises(InvalidTransitionError):
            self.core.transition(experiment_id, S.RUNNING, actor="PO", actor_type="human", reason="saltar")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], before)

    def test_unknown_experiment(self):
        with self.assertRaises(RecordNotFoundError):
            kc.get_experiment(self.db, "NX-0404")
        with self.assertRaises(RecordNotFoundError):
            self.core.transition("NX-0404", S.REJECTED, actor="PO", actor_type="human", reason="x")


class ImmutabilityAndAuditTests(KnowledgeCoreTestCase):
    def test_database_refuses_update_and_delete(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        statements = [
            "UPDATE experiments SET title = 'otro'",
            "DELETE FROM experiments",
            "UPDATE experiment_versions SET hypothesis = 'otra'",
            "DELETE FROM experiment_versions",
            "UPDATE experiment_status_events SET to_status = 'VALIDATED_RESEARCH'",
            "DELETE FROM experiment_status_events",
            "UPDATE audit_log SET actor = 'x'",
            "DELETE FROM audit_log",
        ]
        for statement in statements:
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(statement)
        self.assertEqual(kc.get_experiment(self.db, experiment_id)["title"], "x")

    def test_versions_must_be_consecutive(self):
        self.core.propose("x", design(), actor="PO")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO experiment_versions SELECT * FROM experiment_versions")

    def test_integrity_check_passes_and_detects_tampering(self):
        experiment_id = self.core.propose("x", design(), actor="PO")
        self.approve_and_run(experiment_id)
        result = kc.verify_integrity(self.db)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["audit_entries"], 3)
        # Someone bypasses NEXUS: drops the guard and edits history directly.
        self.db.execute("DROP TRIGGER experiment_versions_no_update")
        self.db.execute("DROP TRIGGER audit_log_no_update")
        self.db.execute("UPDATE experiment_versions SET hypothesis = 'reescrita'")
        self.db.execute("UPDATE audit_log SET actor = 'intruso' WHERE seq = 2")
        result = kc.verify_integrity(self.db)
        self.assertFalse(result["ok"])
        self.assertTrue(any("NX-0001 v1" in p for p in result["problems"]))
        self.assertTrue(any("seq 2" in p for p in result["problems"]))

    def _snapshot(self, records):
        from nexus.datasets.store import SnapshotStore
        from tests.nexus_lab.fixtures import manifest_fields
        store = SnapshotStore(Path(self._tmp.name) / "snapshots", kind="dataset" if records else "diagnostic")
        return store.write(records, manifest_fields(records, kind="dataset" if records else "diagnostic"))

    def _register(self, records, quality=None, **overrides):
        fields = dict(source="binance_spot_klines", venue="binance", instrument_type="spot", symbol="BTCUSDT",
                      interval="1d", period_start="2020-01-01", period_end="2020-01-10", provenance={},
                      actor="nexus")
        fields.update(overrides)
        return self.core.register_dataset(snapshot=self._snapshot(records),
                                          quality={"ok": True, "rows": len(records)} if quality is None else quality,
                                          **fields)

    def test_dataset_versions_are_recorded_and_kept(self):
        first = self._register(K2)
        same = self._register(K2)
        revised = self._register(K2B)
        other = self._register(K1, symbol="ETHUSDT")
        self.assertEqual((first.ref, first.created), ("DS-0001@1", True))
        self.assertEqual((same.ref, same.created), ("DS-0001@1", False))
        self.assertEqual((revised.ref, revised.created), ("DS-0001@2", True))
        self.assertEqual(other.ref, "DS-0002@1")
        items = kc.list_datasets(self.db)
        self.assertEqual([f"{i['dataset_id']}@{i['version']}" for i in items], ["DS-0001@1", "DS-0001@2", "DS-0002@1"])
        self.assertTrue(all(i["relative_path"] and i["file_sha256"] for i in items))

    def test_only_quality_ok_data_becomes_a_research_dataset(self):
        from nexus.errors import DataQualityError
        for quality in ({"ok": False, "rows": 2, "gaps": 1}, {"rows": 2}, {"ok": "true", "rows": 2},
                        {"ok": 1, "rows": 2}):
            with self.subTest(quality=quality), self.assertRaises(DataQualityError):
                self._register(K2, quality=quality)
        self.assertEqual(kc.list_datasets(self.db), [])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 0)
        self.assertEqual(self._register(K2).ref, "DS-0001@1")
        self.assertIs(kc.list_datasets(self.db)[0]["quality"]["ok"], True)

    def test_database_refuses_bad_datasets_even_if_code_is_bypassed(self):
        snap = ("INSERT INTO dataset_snapshots VALUES ('DS-0001', 1, ?, ?, ?, 'objects/x', 'nexus-jsonl-v1', "
                "'gzip-l9-mtime0', 5, 'now')")
        self.db.execute(snap, ("a" * 64, "b" * 64, "c" * 64))
        insert = ("INSERT INTO datasets (dataset_id, version, source, venue, instrument_type, symbol, interval, "
                  "row_count, content_sha256, provenance_json, quality_json, created_at) "
                  "VALUES ('DS-0001', 1, 's', 'v', 'spot', 'BTCUSDT', '1d', ?, ?, '{}', ?, 'now')")
        cases = [(5, "a" * 64, '{"ok":false}'), (5, "a" * 64, '{"rows":5}'), (5, "a" * 64, '{"ok":1}'),
                 (5, "a" * 64, "no-json"), (0, "a" * 64, '{"ok":true}'),
                 (5, "d" * 64, '{"ok":true}')]  # last one: no stored snapshot with that content
        for row_count, content, quality_json in cases:
            with self.subTest(quality_json=quality_json, content=content[:4]), \
                    self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(insert, (row_count, content, quality_json))
        self.db.execute(insert, (5, "a" * 64, '{"ok":true}'))
        self.assertEqual(len(kc.list_datasets(self.db)), 1)

    def test_empty_series_cannot_be_registered(self):
        from nexus.errors import DataQualityError
        from nexus.normalization.candles import quality_report
        empty_quality = quality_report([], interval="1d", now_ms=0)
        with self.assertRaises(DataQualityError):
            self._register([], quality=empty_quality)
        with self.assertRaises(DataQualityError):
            self._register(K1, quality=empty_quality)
        self.assertEqual(kc.list_datasets(self.db), [])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 0)

    def test_experiments_may_cite_only_existing_research_datasets(self):
        for ref in ("DG-0001@1", "DS-1", "DS-0001@0"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                design(dataset_versions=[ref])
        with self.assertRaises(RecordNotFoundError):
            self.core.propose("x", design(dataset_versions=["DS-0001@1"]), actor="PO")
        self._register(K1)
        self.assertEqual(self.core.propose("x", design(dataset_versions=["DS-0001@1"]), actor="PO"), "NX-0001")


if __name__ == "__main__":
    unittest.main()
