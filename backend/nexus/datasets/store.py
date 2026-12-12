"""Content-addressed snapshot store with crash-safe, never-overwriting writes.

Layout (``root`` is ``data/nexus_snapshots`` or ``data/nexus_diagnostics``)::

    objects/<h[:2]>/<h>.jsonl.gz        canonical JSONL, gzip mtime=0  (h = content_sha256)
    objects/<h[:2]>/<h>.manifest.json   provenance manifest (canonical JSON)
    quarantine/                         files set aside by dataset-recover (never deleted)

Write protocol for every file:

1. write a temporary file ``.tmp-<uuid>-<name>`` in the *same* directory;
2. ``flush`` + ``fsync``; re-read and check its SHA-256;
3. publish it with ``os.link`` (atomic and fails if the name exists, so an
   existing object is never overwritten), then remove the temporary name;
4. ``fsync`` the directory.

If the final name already exists, its bytes must be identical (idempotent
write); otherwise the write fails. Objects are written *before* any database
row refers to them, so a crash can leave an unregistered (orphan) object but
never a database record without its file.
"""
from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..errors import NexusError
from ..reproducibility import canonical_json
from .canonical import (
    COMPRESSION, SERIALIZATION, deterministic_gzip, from_canonical_jsonl, gunzip, sha256_bytes,
    to_canonical_jsonl,
)

MANIFEST_FORMAT = "nexus-snapshot-manifest-v1"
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
    def __init__(self, root: Path, *, fault=None):
        self.root = Path(root)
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
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists():
            if final.read_bytes() != data:
                raise SnapshotStoreError(f"Ya existe un objeto distinto con el nombre {final.name}: no se sobrescribe")
            return
        temp = final.parent / f"{TEMP_PREFIX}{uuid.uuid4().hex}-{final.name}"
        with open(temp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        self._fault("after_temp_write")
        if sha256_bytes(temp.read_bytes()) != sha256_bytes(data):
            raise SnapshotStoreError("El archivo temporal no coincide con lo escrito")
        try:
            os.link(temp, final)
        except FileExistsError:
            temp.unlink()
            if final.read_bytes() != data:
                raise SnapshotStoreError(f"Escritura concurrente distinta en {final.name}") from None
        except OSError:
            # Filesystem without hard links: refuse to overwrite, then rename.
            if final.exists():
                temp.unlink()
                raise SnapshotStoreError(f"{final.name} apareció durante la escritura") from None
            os.replace(temp, final)
        else:
            temp.unlink()
        _fsync_directory(final.parent)

    def write(self, records: list, manifest_fields: dict) -> StoredSnapshot:
        """Write the data object, then its manifest. Returns what to register."""
        content = to_canonical_jsonl(records)
        content_sha256 = sha256_bytes(content)
        compressed = deterministic_gzip(content)
        file_sha256 = sha256_bytes(compressed)
        data_path = self.data_path(content_sha256)
        self._write_once(data_path, compressed)
        self._fault("after_data_file")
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
        manifest_path = self.manifest_path(content_sha256)
        if manifest_path.exists():
            # Same content stored before: the first manifest (first provenance) is kept.
            existing = manifest_path.read_bytes()
            if self.read_manifest(content_sha256).get("content_sha256") != content_sha256:
                raise SnapshotStoreError(f"El manifiesto existente no corresponde a {content_sha256}")
            manifest_bytes = existing
        else:
            self._write_once(manifest_path, manifest_bytes)
        self._fault("after_manifest")
        return StoredSnapshot(
            content_sha256=content_sha256, file_sha256=file_sha256,
            manifest_sha256=sha256_bytes(manifest_bytes),
            relative_path=self.relative(data_path), row_count=len(records),
        )

    # ------------------------------------------------------------ reading
    def read_manifest(self, content_sha256: str) -> dict:
        import json
        path = self.manifest_path(content_sha256)
        if not path.is_file():
            raise SnapshotStoreError(f"Falta el manifiesto de {content_sha256}")
        return json.loads(path.read_bytes().decode("utf-8"))

    def load_records(self, content_sha256: str) -> list:
        """Read, decompress and verify an object; return its records."""
        path = self.data_path(content_sha256)
        if not path.is_file():
            raise SnapshotStoreError(f"Falta el archivo de la instantánea {content_sha256}")
        content = gunzip(path.read_bytes())
        if sha256_bytes(content) != content_sha256:
            raise SnapshotStoreError(f"El contenido de {content_sha256} no coincide con su hash")
        return from_canonical_jsonl(content)

    def verify_object(self, content_sha256: str, *, file_sha256: str | None = None,
                      manifest_sha256: str | None = None, row_count: int | None = None) -> list[str]:
        """Return the list of problems found (empty list = intact)."""
        problems = []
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
                records = from_canonical_jsonl(content)
            except ValueError as error:
                problems.append(f"contenido no canónico: {error}")
            else:
                if row_count is not None and len(records) != row_count:
                    problems.append(f"filas: {len(records)} en el archivo, {row_count} registradas")
                if sha256_bytes(to_canonical_jsonl(records)) != content_sha256:
                    problems.append("la reconstrucción canónica no reproduce el hash")
        if not manifest_path.is_file():
            problems.append("falta el manifiesto")
        else:
            manifest_raw = manifest_path.read_bytes()
            if manifest_sha256 is not None and sha256_bytes(manifest_raw) != manifest_sha256:
                problems.append("el manifiesto fue modificado (manifest_sha256 distinto)")
            try:
                manifest = self.read_manifest(content_sha256)
            except (ValueError, UnicodeDecodeError):
                problems.append("manifiesto ilegible")
            else:
                if not isinstance(manifest, dict):
                    problems.append("manifiesto con formato inválido")
                elif manifest.get("content_sha256") != content_sha256:
                    problems.append("el manifiesto no corresponde a este contenido")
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
            destination = target / f"{uuid.uuid4().hex[:8]}-{path.name}"
            shutil.move(str(path), str(destination))
            moved.append(self.relative(destination))
        if moved:
            _fsync_directory(target)
            note = target / f"{uuid.uuid4().hex[:8]}-README.txt"
            note.write_text(f"Motivo: {reason}\nArchivos: {', '.join(moved)}\n", encoding="utf-8")
        return moved
