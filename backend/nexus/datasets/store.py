"""Content-addressed snapshot store with crash-safe, never-overwriting writes.

Layout (``root`` is ``data/nexus_snapshots`` or ``data/nexus_diagnostics``)::

    objects/<h[:2]>/<h>.jsonl.gz        canonical JSONL, gzip mtime=0  (h = content_sha256)
    objects/<h[:2]>/<h>.manifest.json   provenance manifest (canonical JSON)
    quarantine/                         files set aside by dataset-recover (never deleted)

Write protocol for every file:

1. write a temporary file ``.tmp-<uuid>-<name>`` in the *same* directory;
2. ``flush`` + ``fsync``; re-read and check its SHA-256;
3. publish it with ``os.link``: atomic, and it fails if the name already
   exists, so an existing object is never overwritten, even by a concurrent
   writer; then remove the temporary name;
4. ``fsync`` the directory.

There is **no fallback that can overwrite**: ``os.replace``/``rename`` are never
used to publish. If the filesystem does not support hard links, the write
fails safely (``SnapshotStoreError``); the temporary file stays and
``dataset-recover`` moves it to quarantine. If the final name already exists,
its bytes must be identical (idempotent write); otherwise the write fails and
the existing object is left untouched. Quarantine also moves files with
``os.link`` + ``unlink`` (exclusive), never by renaming over a name.

Objects are written *before* any database row refers to them, so a crash can
leave an unregistered (orphan) object but never a database record without its
file. Every manifest is validated field by field against the object
(``manifest_problems``) before it is trusted.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..errors import NexusError
from ..reproducibility import canonical_json
from .canonical import (
    COMPRESSION, SERIALIZATION, deterministic_gzip, from_canonical_jsonl, gunzip, sha256_bytes,
    to_canonical_jsonl,
)
from .semantics import HEADER_KEY, header_record, semantic_problems

MANIFEST_FORMAT = "nexus-snapshot-manifest-v1"
DATASET_FIELDS = ("source", "venue", "instrument_type", "symbol", "interval", "period_start", "period_end")
INSTRUMENT_TYPES = ("spot", "perpetual", "stock", "index", "news", "other")
STORE_KINDS = ("dataset", "diagnostic")
MANIFEST_FIELDS = frozenset({"format", "kind", "dataset", "provenance", "quality", "content_sha256", "file_sha256",
                             "row_count", "serialization", "compression", "data_file", "nexus_version",
                             "code_commit", "stored_at"})
_HEX = frozenset("0123456789abcdef")
DATA_SUFFIX = ".jsonl.gz"
MANIFEST_SUFFIX = ".manifest.json"
TEMP_PREFIX = ".tmp-"


class SnapshotStoreError(NexusError):
    """A snapshot could not be written, read or verified."""


class FaultInjected(RuntimeError):
    """Raised by test fault hooks to simulate a crash at a given stage."""


@dataclass(frozen=True)
class StoredSnapshot:
    content_sha256: str
    file_sha256: str
    manifest_sha256: str
    relative_path: str          # data file, relative to the store root
    row_count: int
    serialization: str = SERIALIZATION
    compression: str = COMPRESSION


def _fsync_directory(directory: Path) -> None:
    if os.name == "nt":  # Windows cannot fsync a directory handle
        return
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _no_fault(stage: str) -> None:
    return None


class SnapshotStore:
    def __init__(self, root: Path, *, kind: str = "dataset", fault=None):
        if kind not in STORE_KINDS:
            raise ValueError(f"Tipo de almacén desconocido: {kind}")
        self.root = Path(root)
        self.kind = kind
        self._fault = fault or _no_fault

    # ------------------------------------------------------------ paths
    def object_dir(self, content_sha256: str) -> Path:
        return self.root / "objects" / content_sha256[:2]

    def data_path(self, content_sha256: str) -> Path:
        return self.object_dir(content_sha256) / f"{content_sha256}{DATA_SUFFIX}"

    def manifest_path(self, content_sha256: str) -> Path:
        return self.object_dir(content_sha256) / f"{content_sha256}{MANIFEST_SUFFIX}"

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    # ------------------------------------------------------------ writing
    def _write_once(self, final: Path, data: bytes) -> None:
        """Publish ``data`` at ``final`` exactly once; never overwrite anything."""
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists():
            if final.read_bytes() != data:
                raise SnapshotStoreError(f"Ya existe un objeto distinto con el nombre {final.name}: no se sobrescribe")
            return
        temp = final.parent / f"{TEMP_PREFIX}{uuid.uuid4().hex}-{final.name}"
        fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)  # exclusive creation
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        self._fault("after_temp_write")
        if sha256_bytes(temp.read_bytes()) != sha256_bytes(data):
            raise SnapshotStoreError("El archivo temporal no coincide con lo escrito")
        try:
            os.link(temp, final)  # atomic; raises FileExistsError instead of overwriting
        except FileExistsError:
            temp.unlink()
            if final.read_bytes() != data:
                raise SnapshotStoreError(
                    f"Escritura concurrente distinta en {final.name}: se conserva el objeto existente") from None
        except OSError as error:
            # No hard links on this filesystem: fail safely. Nothing is published;
            # the temporary file remains for dataset-recover (quarantine).
            raise SnapshotStoreError(
                f"El sistema de archivos no admite enlaces duros ({error.strerror or error}); NEXUS no publica "
                "sin una operación atómica que impida sobrescribir"
            ) from error
        else:
            temp.unlink()
        _fsync_directory(final.parent)

    def write(self, records: list, manifest_fields: dict) -> StoredSnapshot:
        """Validate, then write the data object and its manifest. Returns what to register.

        The hashed content starts with a header line holding the store kind and
        the dataset identity, so the identity is bound to ``content_sha256``.
        The new manifest is fully validated (structure and semantics) *before*
        anything is written.
        """
        if manifest_fields.get("kind") != self.kind:
            raise SnapshotStoreError(f"Este almacén solo admite manifiestos de tipo {self.kind}")
        records = list(records)
        header = header_record(self.kind, manifest_fields.get("dataset"))
        content = to_canonical_jsonl([header] + records)
        content_sha256 = sha256_bytes(content)
        compressed = deterministic_gzip(content)
        file_sha256 = sha256_bytes(compressed)
        data_path = self.data_path(content_sha256)
        manifest = {
            **manifest_fields,
            "format": MANIFEST_FORMAT,
            "content_sha256": content_sha256,
            "file_sha256": file_sha256,
            "row_count": len(records),
            "serialization": SERIALIZATION,
            "compression": COMPRESSION,
            "data_file": data_path.name,
        }
        manifest_bytes = (canonical_json(manifest) + "\n").encode("utf-8")
        check = dict(actual_file_sha256=file_sha256, actual_rows=len(records), header=header[HEADER_KEY],
                     records=records)
        problems = self.manifest_problems(content_sha256, manifest_bytes, **check)
        if problems:
            raise SnapshotStoreError(f"Manifiesto no válido para este objeto: {problems}")
        self._write_once(data_path, compressed)
        self._fault("after_data_file")
        manifest_path = self.manifest_path(content_sha256)
        if manifest_path.exists():
            # Same content (same identity) stored before: the first manifest is kept,
            # but only if it is fully valid for this object.
            existing = manifest_path.read_bytes()
            problems = self.manifest_problems(content_sha256, existing, **check)
            if problems:
                raise SnapshotStoreError(f"El manifiesto existente de {content_sha256} no es válido: {problems}")
            manifest_bytes = existing
        else:
            try:
                self._write_once(manifest_path, manifest_bytes)
            except SnapshotStoreError:
                # A concurrent writer published a manifest for the same content first
                # (with its own stored_at). Keep it only if it is fully valid.
                if not manifest_path.exists():
                    raise
                existing = manifest_path.read_bytes()
                if self.manifest_problems(content_sha256, existing, **check):
                    raise
                manifest_bytes = existing
        self._fault("after_manifest")
        return StoredSnapshot(
            content_sha256=content_sha256, file_sha256=file_sha256,
            manifest_sha256=sha256_bytes(manifest_bytes),
            relative_path=self.relative(data_path), row_count=len(records),
        )

    # ------------------------------------------------------------ reading
    def read_manifest(self, content_sha256: str) -> dict:
        path = self.manifest_path(content_sha256)
        if not path.is_file():
            raise SnapshotStoreError(f"Falta el manifiesto de {content_sha256}")
        try:
            manifest = parse_strict_json(path.read_bytes())
        except (ValueError, UnicodeDecodeError) as error:
            raise SnapshotStoreError(f"Manifiesto ilegible de {content_sha256}") from error
        if not isinstance(manifest, dict):
            raise SnapshotStoreError(f"Manifiesto con formato inválido de {content_sha256}")
        return manifest

    def manifest_problems(self, content_sha256: str, manifest_raw: bytes, *, actual_file_sha256: str | None,
                          actual_rows: int | None, header=None, records: list | None = None) -> list[str]:
        """Validate a manifest field by field against the object it describes."""
        try:
            manifest = parse_strict_json(manifest_raw)
        except NonFiniteJSONError:
            return ["manifiesto con valores no finitos (NaN o Infinity): no es JSON canónico"]
        except (ValueError, UnicodeDecodeError):
            return ["manifiesto ilegible"]
        if not isinstance(manifest, dict):
            return ["manifiesto con formato inválido (no es un objeto)"]
        problems = []
        missing, extra = MANIFEST_FIELDS - set(manifest), set(manifest) - MANIFEST_FIELDS
        if missing:
            problems.append(f"manifiesto incompleto: faltan {', '.join(sorted(missing))}")
        if extra:
            problems.append(f"manifiesto con campos desconocidos: {', '.join(sorted(extra))}")
        try:
            canonical = (canonical_json(manifest) + "\n").encode("utf-8")
        except ValueError:  # defence in depth: parse_strict_json already rejects NaN/Infinity
            return ["manifiesto con valores no finitos (NaN o Infinity): no es JSON canónico"]
        if canonical != manifest_raw:
            problems.append("el manifiesto no está en forma canónica")
        get = manifest.get
        if get("format") != MANIFEST_FORMAT:
            problems.append("formato de manifiesto no soportado")
        if get("kind") != self.kind:
            problems.append(f"el manifiesto es de tipo {get('kind')!r} y el almacén es de tipo {self.kind!r}")
        if get("content_sha256") != content_sha256:
            problems.append("content_sha256 del manifiesto distinto del contenido")
        if not _is_sha256(get("file_sha256")) or (actual_file_sha256 is not None
                                                  and get("file_sha256") != actual_file_sha256):
            problems.append("file_sha256 del manifiesto distinto de los bytes reales")
        row_count = get("row_count")
        if not isinstance(row_count, int) or isinstance(row_count, bool) or row_count < 0:
            problems.append("row_count del manifiesto no es un entero válido")
        elif actual_rows is not None and row_count != actual_rows:
            problems.append(f"row_count del manifiesto ({row_count}) distinto de las filas reales ({actual_rows})")
        if get("data_file") != f"{content_sha256}{DATA_SUFFIX}":
            problems.append("data_file del manifiesto no corresponde al nombre esperado")
        if get("serialization") != SERIALIZATION:
            problems.append("serialización no soportada")
        if get("compression") != COMPRESSION:
            problems.append("compresión no soportada")
        problems += _dataset_problems(get("dataset"))
        if not isinstance(get("provenance"), dict) or not get("provenance"):
            problems.append("provenance ausente o con estructura inválida")
        quality = get("quality")
        if not isinstance(quality, dict) or not isinstance(quality.get("ok"), bool):
            problems.append("quality ausente o sin campo ok booleano")
        else:
            if quality.get("rows") != row_count:
                problems.append("quality.rows distinto de row_count")
            if self.kind == "dataset" and (quality["ok"] is not True or not isinstance(row_count, int)
                                           or row_count < 1):
                problems.append("un manifiesto de dataset exige quality.ok = true y al menos una fila")
        for field in ("nexus_version", "code_commit", "stored_at"):
            if not isinstance(get(field), str) or not get(field).strip():
                problems.append(f"{field} ausente o vacío")
        if records is None:
            problems.append("no se pudo comprobar el manifiesto contra los registros del objeto")
        else:
            problems += semantic_problems(self.kind, manifest, header, records)
        return problems

    def load_records(self, content_sha256: str) -> list:
        """Read, decompress and verify an object; return its records."""
        return self.load_content(content_sha256)[1]

    def load_content(self, content_sha256: str) -> tuple[dict, list]:
        """(header, records) of a verified object."""
        path = self.data_path(content_sha256)
        if not path.is_file():
            raise SnapshotStoreError(f"Falta el archivo de la instantánea {content_sha256}")
        content = gunzip(path.read_bytes())
        if sha256_bytes(content) != content_sha256:
            raise SnapshotStoreError(f"El contenido de {content_sha256} no coincide con su hash")
        lines = from_canonical_jsonl(content)
        if not lines or set(lines[0]) != {HEADER_KEY}:
            raise SnapshotStoreError(f"El objeto {content_sha256} no tiene cabecera NEXUS")
        return lines[0][HEADER_KEY], lines[1:]

    def verify_object(self, content_sha256: str, *, file_sha256: str | None = None,
                      manifest_sha256: str | None = None, row_count: int | None = None) -> list[str]:
        """Return the list of problems found (empty list = intact)."""
        problems = []
        actual_rows = header = records = None
        data_path, manifest_path = self.data_path(content_sha256), self.manifest_path(content_sha256)
        if not data_path.is_file():
            return [f"falta el archivo de datos {self.relative(data_path)}"]
        raw = data_path.read_bytes()
        if file_sha256 is not None and sha256_bytes(raw) != file_sha256:
            problems.append("el archivo comprimido fue modificado (file_sha256 distinto)")
        try:
            content = gunzip(raw)
        except ValueError as error:
            return problems + [str(error)]
        if sha256_bytes(content) != content_sha256:
            problems.append("el contenido fue modificado (content_sha256 distinto)")
        else:
            try:
                lines = from_canonical_jsonl(content)
            except ValueError as error:
                problems.append(f"contenido no canónico: {error}")
            else:
                if sha256_bytes(to_canonical_jsonl(lines)) != content_sha256:
                    problems.append("la reconstrucción canónica no reproduce el hash")
                if deterministic_gzip(content) != raw:
                    problems.append("la compresión no es la canónica (gzip nivel 9, mtime=0, sin nombre)")
                if not lines or set(lines[0]) != {HEADER_KEY}:
                    problems.append("el contenido no tiene cabecera NEXUS")
                else:
                    header, records = lines[0][HEADER_KEY], lines[1:]
                    actual_rows = len(records)
                    if row_count is not None and actual_rows != row_count:
                        problems.append(f"filas: {actual_rows} en el archivo, {row_count} registradas")
        if not manifest_path.is_file():
            problems.append("falta el manifiesto")
        else:
            manifest_raw = manifest_path.read_bytes()
            if manifest_sha256 is not None and sha256_bytes(manifest_raw) != manifest_sha256:
                problems.append("el manifiesto fue modificado (manifest_sha256 distinto)")
            problems += self.manifest_problems(content_sha256, manifest_raw, actual_file_sha256=sha256_bytes(raw),
                                               actual_rows=actual_rows, header=header, records=records)
        return problems

    # ------------------------------------------------------------ recovery
    def object_hashes(self) -> list[str]:
        objects = self.root / "objects"
        if not objects.is_dir():
            return []
        return sorted(path.name[: -len(DATA_SUFFIX)] for path in objects.glob(f"*/*{DATA_SUFFIX}")
                      if not path.name.startswith(TEMP_PREFIX))

    def manifest_only_hashes(self) -> list[str]:
        objects = self.root / "objects"
        if not objects.is_dir():
            return []
        hashes = []
        for path in objects.glob(f"*/*{MANIFEST_SUFFIX}"):
            digest = path.name[: -len(MANIFEST_SUFFIX)]
            if not self.data_path(digest).exists():
                hashes.append(digest)
        return sorted(hashes)

    def temp_files(self) -> list[Path]:
        objects = self.root / "objects"
        return sorted(objects.glob(f"*/{TEMP_PREFIX}*")) if objects.is_dir() else []

    def quarantine(self, paths: list[Path], reason: str) -> list[str]:
        """Move files aside (never delete). Returns their new relative paths."""
        target = self.root / "quarantine"
        target.mkdir(parents=True, exist_ok=True)
        moved = []
        for path in paths:
            if not path.exists():
                continue
            destination = target / f"{uuid.uuid4().hex}-{path.name}"
            os.link(path, destination)  # exclusive: never replaces an existing quarantined file
            os.unlink(path)
            moved.append(self.relative(destination))
        if moved:
            _fsync_directory(target)
            note = target / f"{uuid.uuid4().hex}-README.txt"
            with open(note, "x", encoding="utf-8") as handle:  # exclusive: never truncates an existing note
                handle.write(f"Motivo: {reason}\nArchivos: {', '.join(moved)}\n")
        return moved


def _is_sha256(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX


def _dataset_problems(dataset) -> list[str]:
    if not isinstance(dataset, dict):
        return ["dataset ausente o con estructura inválida"]
    problems = []
    if set(dataset) != set(DATASET_FIELDS):
        problems.append("dataset con campos incompletos o desconocidos")
    for field in ("source", "venue", "symbol", "interval"):
        if not isinstance(dataset.get(field), str) or not dataset.get(field, "").strip():
            problems.append(f"dataset.{field} ausente o vacío")
    if dataset.get("instrument_type") not in INSTRUMENT_TYPES:
        problems.append("dataset.instrument_type no válido")
    for field in ("period_start", "period_end"):
        value = dataset.get(field)
        if value is not None:
            try:
                date.fromisoformat(value)
            except (TypeError, ValueError):
                problems.append(f"dataset.{field} no es una fecha ISO")
    return problems


class NonFiniteJSONError(ValueError):
    """JSON with NaN, Infinity or -Infinity (accepted by json.loads, never canonical)."""


def _reject_constant(name: str):
    raise NonFiniteJSONError(f"Valor no finito en JSON: {name}")


def parse_strict_json(raw: bytes):
    """json.loads that refuses NaN, Infinity and -Infinity instead of accepting them."""
    return json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
