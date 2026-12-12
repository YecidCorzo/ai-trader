"""Knowledge Core: the append-only scientific record of NEXUS.

Rules enforced here and by the database triggers:

* Nothing is ever updated or deleted. A correction is a new version with a
  reason; a decision is a new status event; failed experiments stay forever.
* The pre-registered design (hypothesis, variables, period, hold-out...) is
  frozen once an experiment leaves PROPOSED / NEEDS_MORE_DATA.
* Approval, validation and PAPER candidacy require a human and a reference.
* Every write adds an entry to a hash-chained audit log, and every version
  stores a content hash, so silent edits made outside NEXUS are detectable.

Read functions take any connection (the web API passes a read-only one).
Writes go through ``KnowledgeCore`` with a writable connection.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

from ..domain.models import EXPERIMENT_ID, PREREGISTERED_FIELDS, ExperimentDesign
from ..domain.states import (
    DESIGN_EDITABLE_STATES, RESULTS_FORBIDDEN_STATES, TERMINAL_STATES, ActorType, ExperimentStatus, check_transition,
)
from ..errors import DataQualityError, ImmutableRecordError, InvalidTransitionError, RecordNotFoundError
from ..reproducibility import (
    canonical_json, current_code_commit, environment_fingerprint, sha256_json, sha256_text, utc_now,
)

GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class DatasetRef:
    dataset_id: str
    version: int
    created: bool

    @property
    def ref(self) -> str:
        return f"{self.dataset_id}@{self.version}"

_JSON_FIELDS = ("variables", "equations", "parameters", "config", "data_sources",
                "dataset_versions", "seeds", "results", "metrics", "limitations",
                "refutation_attempts")
_TEXT_FIELDS = ("research_question", "hypothesis", "rationale", "period_start", "period_end",
                "holdout_start", "holdout_end", "expected_outcome", "decision")


# ---------------------------------------------------------------- hashing

def _version_hash_payload(row: dict) -> dict:
    return {key: row[key] for key in sorted(row) if key != "content_sha256"}


def audit_entry_hash(prev_hash: str, entry: dict) -> str:
    return sha256_text(prev_hash + canonical_json(entry))


# ---------------------------------------------------------------- reads

def current_status(connection: sqlite3.Connection, experiment_id: str) -> ExperimentStatus:
    row = connection.execute(
        "SELECT to_status FROM experiment_status_events WHERE experiment_id = ? "
        "ORDER BY event_id DESC LIMIT 1", (experiment_id,),
    ).fetchone()
    if row is None:
        raise RecordNotFoundError(f"No existe el experimento {experiment_id}")
    return ExperimentStatus(row["to_status"])


def _version_to_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    design = {}
    for name in _JSON_FIELDS:
        design[name] = json.loads(data.pop(f"{name}_json"))
    for name in _TEXT_FIELDS:
        design[name] = data.pop(name)
    data["environment"] = json.loads(data.pop("environment_json"))
    data["design"] = design
    return data


def get_experiment(connection: sqlite3.Connection, experiment_id: str) -> dict:
    head = connection.execute(
        "SELECT * FROM experiments WHERE experiment_id = ?", (experiment_id,)
    ).fetchone()
    if head is None:
        raise RecordNotFoundError(f"No existe el experimento {experiment_id}")
    versions = [_version_to_dict(row) for row in connection.execute(
        "SELECT * FROM experiment_versions WHERE experiment_id = ? ORDER BY version", (experiment_id,))]
    events = [dict(row) for row in connection.execute(
        "SELECT * FROM experiment_status_events WHERE experiment_id = ? ORDER BY event_id", (experiment_id,))]
    approved = [e["created_at"] for e in events
                if e["to_status"] == ExperimentStatus.APPROVED_FOR_EXPERIMENT.value]
    return {
        **dict(head),
        "status": events[-1]["to_status"],
        "approved_at": approved[-1] if approved else None,
        "current_version": versions[-1]["version"],
        "versions": versions,
        "status_history": events,
    }


def list_experiments(connection: sqlite3.Connection, status: str | None = None) -> list[dict]:
    rows = connection.execute(
        """SELECT e.experiment_id, e.title, e.created_at, e.created_by,
                  (SELECT to_status FROM experiment_status_events s WHERE s.experiment_id = e.experiment_id
                   ORDER BY event_id DESC LIMIT 1) AS status,
                  (SELECT MAX(version) FROM experiment_versions v WHERE v.experiment_id = e.experiment_id)
                   AS current_version
           FROM experiments e ORDER BY e.experiment_id"""
    ).fetchall()
    items = [dict(row) for row in rows]
    if status is not None:
        status = ExperimentStatus(status).value
        items = [item for item in items if item["status"] == status]
    return items


def status_counts(connection: sqlite3.Connection) -> dict:
    counts = {state.value: 0 for state in ExperimentStatus}
    for item in list_experiments(connection):
        counts[item["status"]] += 1
    return counts


def list_datasets(connection: sqlite3.Connection) -> list[dict]:
    rows = connection.execute(
        """SELECT d.*, s.file_sha256, s.manifest_sha256, s.relative_path, s.serialization, s.compression
           FROM datasets d LEFT JOIN dataset_snapshots s
             ON s.dataset_id = d.dataset_id AND s.version = d.version
           ORDER BY d.dataset_id, d.version""").fetchall()
    out = []
    for row in rows:
        data = dict(row)
        data["provenance"] = json.loads(data.pop("provenance_json"))
        data["quality"] = json.loads(data.pop("quality_json"))
        out.append(data)
    return out


def list_diagnostics(connection: sqlite3.Connection) -> list[dict]:
    out = []
    for row in connection.execute("SELECT * FROM data_diagnostics ORDER BY diagnostic_id"):
        data = dict(row)
        data["provenance"] = json.loads(data.pop("provenance_json"))
        data["quality"] = json.loads(data.pop("quality_json"))
        out.append(data)
    return out


def get_dataset(connection: sqlite3.Connection, dataset_id: str, version: int) -> dict:
    for item in list_datasets(connection):
        if item["dataset_id"] == dataset_id and item["version"] == version:
            return item
    raise RecordNotFoundError(f"No existe el dataset {dataset_id}@{version}")


def verify_integrity(connection: sqlite3.Connection) -> dict:
    """Recompute the audit hash chain and every version's content hash."""
    problems = []
    previous = GENESIS_HASH
    entries = 0
    for row in connection.execute("SELECT * FROM audit_log ORDER BY seq"):
        entries += 1
        entry = {k: row[k] for k in ("created_at", "actor", "action", "entity_type", "entity_id")}
        entry["payload"] = json.loads(row["payload_json"])
        if row["prev_hash"] != previous:
            problems.append(f"audit_log seq {row['seq']}: prev_hash no encadena")
        if audit_entry_hash(row["prev_hash"], entry) != row["entry_hash"]:
            problems.append(f"audit_log seq {row['seq']}: contenido alterado")
        previous = row["entry_hash"]
    versions = 0
    for row in connection.execute("SELECT * FROM experiment_versions ORDER BY experiment_id, version"):
        versions += 1
        data = dict(row)
        if sha256_json(_version_hash_payload(data)) != data["content_sha256"]:
            problems.append(f"{data['experiment_id']} v{data['version']}: contenido alterado")
    return {"ok": not problems, "audit_entries": entries, "versions_checked": versions,
            "problems": problems}


# ---------------------------------------------------------------- writes

class KnowledgeCore:
    """Append-only writer. Every public method is one atomic transaction."""

    def __init__(self, connection: sqlite3.Connection, *, code_commit: str | None = None):
        if connection.isolation_level is not None:
            raise ValueError("KnowledgeCore necesita una conexión en modo autocommit (isolation_level=None)")
        self._db = connection
        self._code_commit = code_commit or current_code_commit()

    @contextmanager
    def _transaction(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def _audit(self, actor: str, action: str, entity_type: str, entity_id: str, payload: dict) -> None:
        row = self._db.execute("SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        prev_hash = row["entry_hash"] if row else GENESIS_HASH
        entry = {"created_at": utc_now(), "actor": actor, "action": action,
                 "entity_type": entity_type, "entity_id": entity_id, "payload": payload}
        self._db.execute(
            """INSERT INTO audit_log (created_at, actor, action, entity_type, entity_id,
                                      payload_json, prev_hash, entry_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (entry["created_at"], actor, action, entity_type, entity_id,
             canonical_json(payload), prev_hash, audit_entry_hash(prev_hash, entry)),
        )

    def _next_experiment_id(self) -> str:
        row = self._db.execute("SELECT MAX(experiment_id) FROM experiments").fetchone()
        number = int(row[0][3:]) + 1 if row[0] else 1
        return f"NX-{number:04d}"

    def _insert_version(self, experiment_id: str, version: int, design: ExperimentDesign,
                        actor: str, reason: str, status: ExperimentStatus) -> dict:
        data = design.to_dict()
        row = {
            "experiment_id": experiment_id, "version": version, "created_at": utc_now(),
            "created_by": actor, "change_reason": reason, "status_at_creation": status.value,
            "config_sha256": sha256_json(data["config"]), "code_commit": self._code_commit,
            "environment_json": canonical_json(environment_fingerprint()),
        }
        for name in _JSON_FIELDS:
            row[f"{name}_json"] = canonical_json(data[name])
        for name in _TEXT_FIELDS:
            row[name] = data[name]
        row["content_sha256"] = sha256_json(_version_hash_payload(row))
        columns = ", ".join(row)
        self._db.execute(
            f"INSERT INTO experiment_versions ({columns}) VALUES ({', '.join('?' for _ in row)})",
            tuple(row.values()),
        )
        return row

    def propose(self, title: str, design: ExperimentDesign, *, actor: str,
                experiment_id: str | None = None) -> str:
        """Register a hypothesis *before* any experiment runs (status PROPOSED)."""
        if not isinstance(design, ExperimentDesign):
            raise TypeError("design debe ser un ExperimentDesign")
        if design.results or design.metrics:
            raise ImmutableRecordError("Una propuesta no puede llegar con resultados: primero se registra la hipótesis")
        with self._transaction():
            self._check_dataset_refs(design)
            if experiment_id is None:
                experiment_id = self._next_experiment_id()
            elif not EXPERIMENT_ID.match(experiment_id):
                raise ValueError("El identificador debe tener la forma NX-0000")
            now = utc_now()
            self._db.execute(
                "INSERT INTO experiments (experiment_id, title, created_at, created_by) VALUES (?, ?, ?, ?)",
                (experiment_id, title, now, actor),
            )
            row = self._insert_version(experiment_id, 1, design, actor, "Pre-registro inicial",
                                       ExperimentStatus.PROPOSED)
            self._db.execute(
                """INSERT INTO experiment_status_events
                   (experiment_id, from_status, to_status, actor, actor_type, reason, created_at)
                   VALUES (?, NULL, 'PROPOSED', ?, ?, 'Hipótesis registrada', ?)""",
                (experiment_id, actor, ActorType.HUMAN.value, now),
            )
            self._audit(actor, "experiment.proposed", "experiment", experiment_id,
                        {"title": title, "version": 1, "content_sha256": row["content_sha256"]})
        return experiment_id

    def add_version(self, experiment_id: str, design: ExperimentDesign, *, actor: str,
                    change_reason: str) -> int:
        """Record a new version (results, metrics, refutations...). Never overwrites."""
        if not (change_reason or "").strip():
            raise ValueError("Toda nueva versión necesita un motivo")
        with self._transaction():
            status = current_status(self._db, experiment_id)
            if status in TERMINAL_STATES:
                raise ImmutableRecordError(f"{experiment_id} está {status.value}: su registro es definitivo")
            latest = self._db.execute(
                "SELECT * FROM experiment_versions WHERE experiment_id = ? ORDER BY version DESC LIMIT 1",
                (experiment_id,),
            ).fetchone()
            previous = _version_to_dict(latest)["design"]
            # Frozen once the design was ever approved, whatever the current state:
            # going back to NEEDS_MORE_DATA or PROPOSED must not reopen the design.
            ever_approved = self._db.execute(
                "SELECT 1 FROM experiment_status_events WHERE experiment_id = ? AND to_status = ? LIMIT 1",
                (experiment_id, ExperimentStatus.APPROVED_FOR_EXPERIMENT.value),
            ).fetchone() is not None
            if ever_approved or status not in DESIGN_EDITABLE_STATES:
                changed = [name for name in PREREGISTERED_FIELDS
                           if previous[name] != design.to_dict()[name]]
                if changed:
                    raise ImmutableRecordError(
                        "El diseño pre-registrado ya está congelado; cambiarlo exige un experimento nuevo. "
                        f"Campos modificados: {', '.join(changed)}"
                    )
            if status in RESULTS_FORBIDDEN_STATES and (design.results or design.metrics):
                raise ImmutableRecordError(
                    f"{experiment_id} está {status.value}: no se registran resultados ni métricas "
                    "hasta que el experimento esté RUNNING"
                )
            self._check_dataset_refs(design)
            version = latest["version"] + 1
            row = self._insert_version(experiment_id, version, design, actor, change_reason, status)
            self._audit(actor, "experiment.version_added", "experiment", experiment_id,
                        {"version": version, "reason": change_reason, "content_sha256": row["content_sha256"]})
        return version

    def transition(self, experiment_id: str, target: ExperimentStatus | str, *, actor: str,
                   actor_type: ActorType | str, reason: str, approval_reference: str | None = None) -> None:
        if not (reason or "").strip():
            raise InvalidTransitionError("Todo cambio de estado necesita un motivo")
        target, actor_type = ExperimentStatus(target), ActorType(actor_type)
        with self._transaction():
            current = current_status(self._db, experiment_id)
            check_transition(current, target, actor_type, approval_reference)
            self._db.execute(
                """INSERT INTO experiment_status_events
                   (experiment_id, from_status, to_status, actor, actor_type, reason,
                    approval_reference, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (experiment_id, current.value, target.value, actor, actor_type.value, reason,
                 approval_reference, utc_now()),
            )
            self._audit(actor, "experiment.status_changed", "experiment", experiment_id,
                        {"from": current.value, "to": target.value, "actor_type": actor_type.value,
                         "reason": reason, "approval_reference": approval_reference})

    def _check_dataset_refs(self, design: ExperimentDesign) -> None:
        """Experiments may only cite research datasets that exist (never DG-*)."""
        for ref in design.dataset_versions:
            dataset_id, version = ref.split("@")
            row = self._db.execute("SELECT 1 FROM datasets WHERE dataset_id = ? AND version = ?",
                                   (dataset_id, int(version))).fetchone()
            if row is None:
                raise RecordNotFoundError(f"El dataset {ref} no existe en el Knowledge Core")

    def register_dataset(self, *, source: str, venue: str, instrument_type: str, symbol: str,
                         interval: str, period_start: str | None, period_end: str | None,
                         snapshot, provenance: dict, quality: dict, actor: str) -> DatasetRef:
        """Record a *research* dataset version backed by a stored snapshot.

        * Only data that passed every quality check (``quality["ok"] is True``)
          and has at least one row can become a dataset; the database enforces
          it too. Defective data goes to ``register_diagnostic`` instead.
        * The snapshot (``StoredSnapshot``) must already be written: its row is
          inserted first and the dataset row cannot exist without it.
        * A dataset is identified by source, venue, instrument, symbol,
          interval and period. Reading identical content again reuses the
          latest version; different content creates a new version and every
          previous version is kept.
        """
        row_count = snapshot.row_count
        if not isinstance(row_count, int) or isinstance(row_count, bool) or row_count < 1:
            raise DataQualityError("Un dataset sin filas no puede registrarse")
        if quality.get("empty") or quality.get("rows") == 0:
            raise DataQualityError("El informe de calidad indica que no hay datos")
        if quality.get("ok") is not True:
            raise DataQualityError(
                "Solo se registran como datasets de investigación los datos que superan la calidad (ok=true)"
            )
        with self._transaction():
            existing = self._db.execute(
                """SELECT dataset_id, MAX(version) AS version FROM datasets
                   WHERE source = ? AND venue = ? AND instrument_type = ? AND symbol = ? AND interval = ?
                     AND period_start IS ? AND period_end IS ?
                   GROUP BY dataset_id""",
                (source, venue, instrument_type, symbol, interval, period_start, period_end),
            ).fetchone()
            if existing is not None:
                dataset_id = existing["dataset_id"]
                latest = self._db.execute(
                    "SELECT content_sha256 FROM datasets WHERE dataset_id = ? AND version = ?",
                    (dataset_id, existing["version"]),
                ).fetchone()
                if latest["content_sha256"] == snapshot.content_sha256:
                    return DatasetRef(dataset_id, existing["version"], created=False)
                version = existing["version"] + 1
            else:
                row = self._db.execute("SELECT MAX(dataset_id) FROM datasets").fetchone()
                dataset_id = f"DS-{(int(row[0][3:]) + 1 if row[0] else 1):04d}"
                version = 1
            now = utc_now()
            self._db.execute(
                """INSERT INTO dataset_snapshots (dataset_id, version, content_sha256, file_sha256,
                       manifest_sha256, relative_path, serialization, compression, row_count, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (dataset_id, version, snapshot.content_sha256, snapshot.file_sha256, snapshot.manifest_sha256,
                 snapshot.relative_path, snapshot.serialization, snapshot.compression, row_count, now),
            )
            self._db.execute(
                """INSERT INTO datasets (dataset_id, version, source, venue, instrument_type, symbol,
                       interval, period_start, period_end, row_count, content_sha256,
                       provenance_json, quality_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (dataset_id, version, source, venue, instrument_type, symbol, interval, period_start,
                 period_end, row_count, snapshot.content_sha256, canonical_json(provenance),
                 canonical_json(quality), now),
            )
            self._audit(actor, "dataset.registered", "dataset", f"{dataset_id}@{version}",
                        {"content_sha256": snapshot.content_sha256, "file_sha256": snapshot.file_sha256,
                         "manifest_sha256": snapshot.manifest_sha256, "row_count": row_count})
        return DatasetRef(dataset_id, version, created=True)

    def register_diagnostic(self, *, source: str, venue: str, instrument_type: str, symbol: str,
                            interval: str, period_start: str | None, period_end: str | None,
                            snapshot, provenance: dict, quality: dict, reason: str, actor: str) -> str:
        """Keep defective data for diagnosis only (DG-*), separate from datasets."""
        if not (reason or "").strip():
            raise ValueError("Un diagnóstico necesita un motivo")
        with self._transaction():
            existing = self._db.execute(
                "SELECT diagnostic_id FROM data_diagnostics WHERE content_sha256 = ? AND source = ? AND symbol = ?",
                (snapshot.content_sha256, source, symbol),
            ).fetchone()
            if existing is not None:
                return existing["diagnostic_id"]
            row = self._db.execute("SELECT MAX(diagnostic_id) FROM data_diagnostics").fetchone()
            diagnostic_id = f"DG-{(int(row[0][3:]) + 1 if row[0] else 1):04d}"
            self._db.execute(
                """INSERT INTO data_diagnostics (diagnostic_id, source, venue, instrument_type, symbol, interval,
                       period_start, period_end, row_count, content_sha256, file_sha256, manifest_sha256,
                       relative_path, reason, quality_json, provenance_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (diagnostic_id, source, venue, instrument_type, symbol, interval, period_start, period_end,
                 snapshot.row_count, snapshot.content_sha256, snapshot.file_sha256, snapshot.manifest_sha256,
                 snapshot.relative_path, reason, canonical_json(quality), canonical_json(provenance), utc_now()),
            )
            self._audit(actor, "diagnostic.registered", "diagnostic", diagnostic_id,
                        {"content_sha256": snapshot.content_sha256, "reason": reason})
        return diagnostic_id
