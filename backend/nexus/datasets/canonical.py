"""Canonical JSONL serialisation and deterministic compression.

* One record per line, keys sorted, separators ``(",", ":")``, UTF-8, no
  NaN/Infinity, every line (the last one included) ends with ``\\n``.
* The scientific identity of a dataset is ``content_sha256``: the SHA-256 of
  these canonical *uncompressed* bytes. The same content always gives the same
  hash, whatever the compression.
* Compression is gzip level 9 with ``mtime=0`` and no file name in the header,
  so the compressed file is byte-identical too (``file_sha256``).
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import zlib

from ..reproducibility import canonical_json

SERIALIZATION = "nexus-jsonl-v1"
COMPRESSION = "gzip-l9-mtime0"


class CanonicalFormatError(ValueError):
    """Bytes that are not canonical NEXUS JSONL."""


def to_canonical_jsonl(records: list) -> bytes:
    if not isinstance(records, list):
        raise CanonicalFormatError("Los registros deben ser una lista")
    lines = []
    for record in records:
        if not isinstance(record, dict):
            raise CanonicalFormatError("Cada registro debe ser un objeto")
        lines.append(canonical_json(record))
    return "".join(line + "\n" for line in lines).encode("utf-8")


def from_canonical_jsonl(data: bytes) -> list:
    """Parse canonical JSONL and check that it is *exactly* canonical."""
    if not data:
        return []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise CanonicalFormatError("El contenido no es UTF-8") from error
    if not text.endswith("\n"):
        raise CanonicalFormatError("Falta el salto de línea final")
    records = []
    for number, line in enumerate(text[:-1].split("\n"), start=1):
        try:
            record = json.loads(line, parse_constant=_reject_constant)
        except (json.JSONDecodeError, ValueError) as error:
            raise CanonicalFormatError(f"Línea {number} no es JSON") from error
        try:
            canonical = canonical_json(record) if isinstance(record, dict) else None
        except ValueError as error:  # NaN / Infinity are never canonical
            raise CanonicalFormatError(f"Línea {number}: {error}") from error
        if canonical != line:
            raise CanonicalFormatError(f"Línea {number} no está en forma canónica")
        records.append(record)
    return records


def _reject_constant(name: str):
    raise ValueError(f"Valor no finito en JSON: {name}")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def deterministic_gzip(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=buffer, mtime=0) as handle:
        handle.write(data)
    return buffer.getvalue()


def gunzip(data: bytes) -> bytes:
    try:
        return gzip.decompress(data)
    except (OSError, EOFError, zlib.error) as error:  # zlib.error: corrupted deflate stream
        raise CanonicalFormatError("Archivo gzip dañado o truncado") from error
