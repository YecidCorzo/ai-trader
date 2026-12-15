"""Connections and migrations of the NEXUS research database.

* ``open_writable`` creates the file if needed and applies migrations. Only
  command-line tools and tests call it; the web API never does.
* ``open_read_only`` opens an existing database with SQLite ``mode=ro``: the
  NEXUS web routes physically cannot write.

Applied migrations are recorded with their SHA-256. If a migration file is
edited after being applied, opening the database fails (no silent drift).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from ..errors import NexusStorageError
from ..reproducibility import utc_now

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(?P<version>\d{4})_[a-z0-9_]+\.sql$")
APPLICATION_ID = 0x4E585553  # "NXUS": marks the file as a NEXUS database


def _configure(connection: sqlite3.Connection) -> sqlite3.Connection:
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def _migrations() -> list[tuple[int, str, str, str]]:
    found = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = _MIGRATION_NAME.match(path.name)
        if not match:
            raise NexusStorageError(f"Nombre de migración no válido: {path.name}")
        script = path.read_text(encoding="utf-8")
        found.append((int(match.group("version")), path.name, script,
                      hashlib.sha256(script.encode("utf-8")).hexdigest()))
    versions = [item[0] for item in found]
    if versions != list(range(1, len(versions) + 1)):
        raise NexusStorageError("Las migraciones de NEXUS deben ser consecutivas desde 0001")
    return found


def schema_version(connection: sqlite3.Connection) -> int:
    try:
        row = connection.execute("SELECT MAX(version) FROM nexus_schema_migrations").fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0] or 0)


def apply_migrations(connection: sqlite3.Connection) -> int:
    """Apply pending migrations; verify the checksums of applied ones."""
    connection.execute(
        """CREATE TABLE IF NOT EXISTS nexus_schema_migrations (
               version INTEGER PRIMARY KEY, name TEXT NOT NULL,
               sha256 TEXT NOT NULL, applied_at TEXT NOT NULL)"""
    )
    applied = {row["version"]: row["sha256"] for row in
               connection.execute("SELECT version, sha256 FROM nexus_schema_migrations")}
    for version, name, script, digest in _migrations():
        if version in applied:
            if applied[version] != digest:
                raise NexusStorageError(f"La migración {name} cambió después de aplicarse")
            continue
        try:
            connection.execute("BEGIN IMMEDIATE")
            for statement in _split_statements(script):
                connection.execute(statement)
            connection.execute(
                "INSERT INTO nexus_schema_migrations (version, name, sha256, applied_at) VALUES (?, ?, ?, ?)",
                (version, name, digest, utc_now()),
            )
            connection.execute("COMMIT")
        except sqlite3.Error as error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise NexusStorageError(f"No se pudo aplicar la migración {name}: {error}") from error
    return schema_version(connection)


def _split_statements(script: str) -> list[str]:
    """Split at complete statements (triggers contain inner semicolons)."""
    statements, pending = [], ""
    for line in script.splitlines(keepends=True):
        if not pending and line.lstrip().startswith("--"):
            continue
        pending += line
        if sqlite3.complete_statement(pending):
            if pending.strip():
                statements.append(pending.strip())
            pending = ""
    if pending.strip():
        raise NexusStorageError("Migración con una sentencia incompleta")
    return statements


def open_writable(path: Path) -> sqlite3.Connection:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
    except (OSError, sqlite3.Error) as error:
        raise NexusStorageError(f"No se pudo abrir la base de NEXUS: {error}") from error
    _configure(connection)
    app_id = connection.execute("PRAGMA application_id").fetchone()[0]
    has_tables = connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
    if app_id not in (0, APPLICATION_ID) or (app_id == 0 and has_tables):
        connection.close()
        raise NexusStorageError("El archivo no es una base de datos de NEXUS")
    if app_id == 0:
        connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        connection.execute("PRAGMA journal_mode = WAL")
    apply_migrations(connection)
    return connection


def open_read_only(path: Path) -> sqlite3.Connection:
    path = Path(path)
    if not path.is_file():
        raise NexusStorageError("La base de datos de NEXUS no existe todavía (ejecuta init-db)")
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as error:
        raise NexusStorageError(f"No se pudo abrir la base de NEXUS: {error}") from error
    _configure(connection)
    try:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
    except sqlite3.DatabaseError as error:
        connection.close()
        raise NexusStorageError("El archivo no es una base de datos SQLite válida") from error
    if app_id != APPLICATION_ID:
        connection.close()
        raise NexusStorageError("El archivo no es una base de datos de NEXUS")
    expected = len(_migrations())
    if schema_version(connection) != expected:
        connection.close()
        raise NexusStorageError("La base de NEXUS no está migrada a la versión actual")
    return connection
