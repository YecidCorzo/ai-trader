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

from ..domain.models import DATASET_ID, EXPERIMENT_ID, PREREGISTERED_FIELDS, ExperimentDesign
from ..domain.states import (
    DESIGN_EDITABLE_STATES, RESULTS_FORBIDDEN_STATES, TERMINAL_STATES, ActorType, ExperimentStatus, check_transition,
)
from ..errors import DataQualityError, ImmutableRecordError, InvalidTransitionError, RecordNotFoundError
from ..reproducibility import (
    canonical_json, current_code_commit, environment_fingerprint, sha256_json, sha256_text, utc_now,
)

GENESIS_HASH = "0" * 64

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
    rows = connection.execute("SELECT * FROM datasets ORDER BY dataset_id, version").fetchall()
    out = []
    for row in rows:
        data = dict(row)
        data["provenance"] = json.loads(data.pop("provenance_json"))
        data["quality"] = json.loads(data.pop("quality_json"))
        out.append(data)
    return out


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

    def register_dataset(self, *, source: str, venue: str, instrument_type: str, symbol: str,
                         interval: str, period_start: str | None, period_end: str | None,
                         row_count: int, content_sha256: str, provenance: dict, quality: dict,
                         actor: str, dataset_id: str | None = None) -> tuple[str, int]:
        """Record a *research* dataset version (source, hash, quality).

        Only data that passed every quality check can become a dataset that
        experiments may use: the quality report must say ``ok`` is exactly
        ``True``. Empty series and defective data are refused here and by the
        database. Defective data kept for diagnosis will live in a separate
        store (Phase 2), never in this table.
        """
        if not isinstance(row_count, int) or isinstance(row_count, bool) or row_count < 1:
            raise DataQualityError("Un dataset sin filas no puede registrarse")
        if quality.get("empty") or quality.get("rows") == 0:
            raise DataQualityError("El informe de calidad indica que no hay datos")
        if quality.get("ok") is not True:
            raise DataQualityError(
                "Solo se registran como datasets de investigación los datos que superan la calidad (ok=true)"
            )
        with self._transaction():
            if dataset_id is None:
                row = self._db.execute("SELECT MAX(dataset_id) FROM datasets").fetchone()
                dataset_id = f"DS-{(int(row[0][3:]) + 1 if row[0] else 1):04d}"
            elif not DATASET_ID.match(dataset_id):
                raise ValueError("El identificador debe tener la forma DS-0000")
            row = self._db.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 FROM datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
            version = int(row[0])
            self._db.execute(
                """INSERT INTO datasets (dataset_id, version, source, venue, instrument_type, symbol,
                       interval, period_start, period_end, row_count, content_sha256,
                       provenance_json, quality_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (dataset_id, version, source, venue, instrument_type, symbol, interval, period_start,
                 period_end, row_count, content_sha256, canonical_json(provenance),
                 canonical_json(quality), utc_now()),
            )
            self._audit(actor, "dataset.registered", "dataset", f"{dataset_id}@{version}",
                        {"content_sha256": content_sha256, "row_count": row_count})
        return dataset_id, version
