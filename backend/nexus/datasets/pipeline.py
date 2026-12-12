"""Snapshot → register, verification, reconstruction and orphan recovery.

Order of operations (crash-safe):

1. Records are serialised canonically and written to the content-addressed
   store (data file, then manifest), each with an atomic, never-overwriting
   write.
2. Only then, in one SQLite transaction, the snapshot row and the dataset row
   (or the diagnostic row) are inserted, with an audit entry.

A crash before step 2 leaves an *orphan* object: complete, hash-named and
with a manifest holding everything needed to register it. ``recover`` finds
orphans and either registers them (after re-verifying them) or moves them to
quarantine. Nothing is deleted. A database row without its file cannot be
created; a file removed later is reported by ``verify_datasets``.
"""
from __future__ import annotations

import sqlite3

from .. import NEXUS_VERSION
from ..reproducibility import current_code_commit, utc_now
from ..storage import knowledge_core as kc
from .canonical import sha256_bytes, to_canonical_jsonl
from .store import DATASET_FIELDS as _DATASET_KEYS
from ..errors import DataQualityError
from .semantics import HEADER_KEY
from .store import SnapshotStore, SnapshotStoreError, StoredSnapshot


def _no_fault(stage: str) -> None:
    return None


def snapshot_and_register(core: kc.KnowledgeCore, research: SnapshotStore, diagnostics: SnapshotStore,
                          fetched: dict, *, actor: str, fault=None) -> dict:
    """Store a fetched series and register it as dataset (quality ok) or diagnostic."""
    fault = fault or _no_fault
    if research.kind != "dataset" or diagnostics.kind != "diagnostic":
        raise ValueError("Se necesita un almacén de investigación y otro de diagnóstico")
    dataset = {key: fetched["dataset"][key] for key in _DATASET_KEYS}
    quality, records = fetched["quality"], fetched["records"]
    usable = quality.get("ok") is True and bool(records)
    store = research if usable else diagnostics
    manifest_fields = {
        "kind": "dataset" if usable else "diagnostic",
        "dataset": dataset, "provenance": fetched["provenance"], "quality": quality,
        "nexus_version": NEXUS_VERSION, "code_commit": current_code_commit(), "stored_at": utc_now(),
    }
    snapshot = store.write(records, manifest_fields)
    fault("before_register")
    # Register exactly what the stored manifest says (if this content was stored
    # before, its first manifest is the one kept and anchored by manifest_sha256).
    manifest = store.read_manifest(snapshot.content_sha256)
    if usable:
        ref = core.register_dataset(**manifest["dataset"], snapshot=snapshot, provenance=manifest["provenance"],
                                    quality=manifest["quality"], actor=actor)
        return {"kind": "dataset", "ref": ref.ref, "created": ref.created, **_snapshot_info(snapshot)}
    diagnostic_id = core.register_diagnostic(**manifest["dataset"], snapshot=snapshot,
                                             provenance=manifest["provenance"], quality=manifest["quality"],
                                             reason=_failure_reason(manifest["quality"]), actor=actor)
    return {"kind": "diagnostic", "ref": diagnostic_id, "created": True, **_snapshot_info(snapshot)}


def _snapshot_info(snapshot: StoredSnapshot) -> dict:
    return {"content_sha256": snapshot.content_sha256, "file_sha256": snapshot.file_sha256,
            "manifest_sha256": snapshot.manifest_sha256, "row_count": snapshot.row_count,
            "relative_path": snapshot.relative_path}


def _failure_reason(quality: dict) -> str:
    raw = quality.get("issues", []) if isinstance(quality, dict) else []
    issues = sorted({str(i.get("issue", "?")) for i in raw if isinstance(i, dict)}) if isinstance(raw, list) else []
    return "Calidad no superada: " + (", ".join(issues) if issues else "sin detalle")


def verify_datasets(connection: sqlite3.Connection, research: SnapshotStore, *, ref: str | None = None) -> dict:
    """Check every registered dataset version against its stored snapshot."""
    results = []
    for item in kc.list_datasets(connection):
        item_ref = f"{item['dataset_id']}@{item['version']}"
        if ref is not None and item_ref != ref:
            continue
        problems = []
        if not item.get("relative_path"):
            problems.append("el dataset no tiene instantánea registrada")
        else:
            if research.relative(research.data_path(item["content_sha256"])) != item["relative_path"]:
                problems.append("la ruta registrada no corresponde al hash de contenido")
            problems += research.verify_object(item["content_sha256"], file_sha256=item["file_sha256"],
                                               manifest_sha256=item["manifest_sha256"],
                                               row_count=item["row_count"])
            problems += _registry_vs_manifest(research, item)
        results.append({"ref": item_ref, "ok": not problems, "problems": problems,
                        "content_sha256": item["content_sha256"]})
    if ref is not None and not results:
        raise kc.RecordNotFoundError(f"No existe el dataset {ref}")
    return {"ok": all(r["ok"] for r in results), "checked": len(results), "datasets": results}


def _registry_vs_manifest(store: SnapshotStore, item: dict) -> list[str]:
    """The database row and the manifest must describe the same dataset."""
    try:
        manifest = store.read_manifest(item["content_sha256"])
    except SnapshotStoreError:
        return []  # already reported by verify_object
    problems = []
    dataset = manifest.get("dataset") if isinstance(manifest.get("dataset"), dict) else {}
    for key in _DATASET_KEYS:
        if dataset.get(key) != item.get(key):
            problems.append(f"el manifiesto y el registro difieren en {key}")
    if manifest.get("file_sha256") != item.get("file_sha256"):
        problems.append("el manifiesto y el registro difieren en file_sha256")
    if manifest.get("row_count") != item.get("row_count"):
        problems.append("el manifiesto y el registro difieren en row_count")
    if manifest.get("quality") != item.get("quality"):
        problems.append("el manifiesto y el registro difieren en quality")
    if manifest.get("provenance") != item.get("provenance"):
        problems.append("el manifiesto y el registro difieren en provenance")
    return problems


def reconstruct(connection: sqlite3.Connection, research: SnapshotStore, ref: str) -> dict:
    """Rebuild a dataset from its snapshot and prove the hash is identical."""
    dataset_id, version = ref.split("@")
    item = kc.get_dataset(connection, dataset_id, int(version))
    header, records = research.load_content(item["content_sha256"])
    rebuilt = sha256_bytes(to_canonical_jsonl([{HEADER_KEY: header}] + records))
    return {"ref": ref, "rows": len(records), "registered_content_sha256": item["content_sha256"],
            "reconstructed_content_sha256": rebuilt, "identical": rebuilt == item["content_sha256"],
            "records": records}


def _registered_hashes(connection: sqlite3.Connection, table: str) -> set:
    return {row[0] for row in connection.execute(f"SELECT content_sha256 FROM {table}")}


def recover(core: kc.KnowledgeCore, connection: sqlite3.Connection, research: SnapshotStore,
            diagnostics: SnapshotStore, *, actor: str, action: str = "report") -> dict:
    """Find unregistered objects and temporary files; optionally act on them.

    ``action``: ``report`` (default, changes nothing), ``register`` (verify each
    orphan and register it from its manifest) or ``quarantine`` (move orphans
    and temporary files aside). Nothing is ever deleted.
    """
    if action not in {"report", "register", "quarantine"}:
        raise ValueError("Acción de recuperación desconocida")
    report = {"action": action, "stores": []}
    if research.kind != "dataset" or diagnostics.kind != "diagnostic":
        raise ValueError("Se necesita un almacén de investigación y otro de diagnóstico")
    for store, table in ((research, "dataset_snapshots"), (diagnostics, "data_diagnostics")):
        kind = store.kind
        registered = _registered_hashes(connection, table)
        orphans = [h for h in store.object_hashes() if h not in registered]
        manifest_only = [h for h in store.manifest_only_hashes() if h not in registered]
        temps = store.temp_files()
        entry = {"root": str(store.root), "kind": kind, "orphans": [], "manifest_only": manifest_only,
                 "temp_files": [store.relative(p) for p in temps]}
        for digest in orphans:
            # Full check before trusting anything: file bytes, content hash, rows, canonical
            # form and every manifest field against the object (store.manifest_problems).
            problems = store.verify_object(digest)
            item = {"content_sha256": digest, "intact": not problems, "problems": problems}
            if action == "register" and not problems:
                try:
                    item["registered_as"] = _register_orphan(core, store, digest, actor)
                except (DataQualityError, SnapshotStoreError, ValueError) as error:
                    # Registration refused: report it, quarantine the object, keep going.
                    problems = item["problems"] = [f"registro rechazado: {error}"]
                    item["intact"] = False
                    item["quarantined"] = store.quarantine(
                        [store.data_path(digest), store.manifest_path(digest)], "registro rechazado")
            if action == "quarantine" or (action == "register" and problems and "quarantined" not in item):
                item["quarantined"] = store.quarantine(
                    [store.data_path(digest), store.manifest_path(digest)],
                    "objeto no registrado" if not problems else "objeto no registrado y dañado")
            entry["orphans"].append(item)
        if action in {"register", "quarantine"}:
            if temps:
                entry["temp_quarantined"] = store.quarantine(temps, "escritura interrumpida (archivo temporal)")
            if action == "quarantine" and manifest_only:
                entry["manifest_only_quarantined"] = store.quarantine(
                    [store.manifest_path(h) for h in manifest_only], "manifiesto sin archivo de datos")
        report["stores"].append(entry)
    return report


def _register_orphan(core: kc.KnowledgeCore, store: SnapshotStore, digest: str, actor: str) -> str:
    manifest = store.read_manifest(digest)
    snapshot = StoredSnapshot(
        content_sha256=digest, file_sha256=manifest["file_sha256"],
        manifest_sha256=sha256_bytes(store.manifest_path(digest).read_bytes()),
        relative_path=store.relative(store.data_path(digest)), row_count=manifest["row_count"],
    )
    fields = {key: manifest["dataset"][key] for key in _DATASET_KEYS}
    if store.kind == "dataset":
        return core.register_dataset(**fields, snapshot=snapshot, provenance=manifest["provenance"],
                                     quality=manifest["quality"], actor=actor).ref
    return core.register_diagnostic(**fields, snapshot=snapshot, provenance=manifest["provenance"],
                                    quality=manifest["quality"], reason=_failure_reason(manifest["quality"]),
                                    actor=actor)


def dangling_records(connection: sqlite3.Connection, research: SnapshotStore,
                     diagnostics: SnapshotStore) -> list[str]:
    """Registered datasets/diagnostics whose data file is missing (should be none)."""
    missing = []
    for item in kc.list_datasets(connection):
        if not item.get("relative_path") or not (research.root / item["relative_path"]).is_file():
            missing.append(f"{item['dataset_id']}@{item['version']}")
    for item in kc.list_diagnostics(connection):
        if not (diagnostics.root / item["relative_path"]).is_file():
            missing.append(item["diagnostic_id"])
    return missing


__all__ = ["snapshot_and_register", "verify_datasets", "reconstruct", "recover", "dangling_records",
           "SnapshotStoreError"]
