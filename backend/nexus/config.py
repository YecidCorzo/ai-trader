"""NEXUS configuration, read from the environment without side effects.

Environment variables:

* ``NEXUS_ENABLED``  — ``true``/``false`` (default ``false``). Anything else is
  a configuration error, so a typo never enables NEXUS by accident.
* ``NEXUS_DB_PATH``  — research database. Default
  ``<repo>/data/nexus_research.sqlite3``. It must never be the AI Trader
  database (``AI_TRADER_DB_PATH`` or ``<repo>/data/ai_trader.sqlite3``).
* ``NEXUS_SNAPSHOT_DIR`` / ``NEXUS_DIAGNOSTICS_DIR`` — content-addressed
  snapshot stores for research datasets and for defective data (kept apart).
  Defaults ``<repo>/data/nexus_snapshots`` and ``<repo>/data/nexus_diagnostics``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .errors import NexusConfigError

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPOSITORY_ROOT / "data" / "nexus_research.sqlite3"
DEFAULT_SNAPSHOT_DIR = REPOSITORY_ROOT / "data" / "nexus_snapshots"
DEFAULT_DIAGNOSTICS_DIR = REPOSITORY_ROOT / "data" / "nexus_diagnostics"
AI_TRADER_DEFAULT_DB_PATH = REPOSITORY_ROOT / "data" / "ai_trader.sqlite3"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}


def parse_enabled(raw: str | None) -> bool:
    """Strict boolean parsing: unknown values are an error, never ``True``."""
    value = (raw or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise NexusConfigError(
        f"NEXUS_ENABLED debe ser true o false (valor recibido: {raw!r})"
    )


def ai_trader_db_path(env: Mapping[str, str]) -> Path:
    """Path of the AI Trader database, mirrored from infrastructure.database.

    NEXUS does not import AI Trader's database module; a test checks that this
    mirror stays identical to ``infrastructure.database.resolve_database_path``.
    """
    configured = env.get("AI_TRADER_DB_PATH")
    if configured:
        return Path(configured).expanduser()
    return AI_TRADER_DEFAULT_DB_PATH


def _absolute(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


@dataclass(frozen=True)
class NexusConfig:
    enabled: bool
    db_path: Path
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR
    diagnostics_dir: Path = DEFAULT_DIAGNOSTICS_DIR

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "NexusConfig":
        env = os.environ if env is None else env
        enabled = parse_enabled(env.get("NEXUS_ENABLED"))
        raw_path = (env.get("NEXUS_DB_PATH") or "").strip()
        db_path = Path(raw_path).expanduser() if raw_path else DEFAULT_DB_PATH
        snapshot_dir = Path((env.get("NEXUS_SNAPSHOT_DIR") or "").strip() or DEFAULT_SNAPSHOT_DIR).expanduser()
        diagnostics_dir = Path((env.get("NEXUS_DIAGNOSTICS_DIR") or "").strip()
                               or DEFAULT_DIAGNOSTICS_DIR).expanduser()
        config = cls(enabled=enabled, db_path=db_path, snapshot_dir=snapshot_dir, diagnostics_dir=diagnostics_dir)
        config.validate(env)
        return config

    def validate(self, env: Mapping[str, str]) -> None:
        if str(self.db_path) == ":memory:":
            raise NexusConfigError("NEXUS_DB_PATH debe ser un archivo, no ':memory:'")
        if self.db_path.suffix not in {".sqlite3", ".sqlite", ".db"}:
            raise NexusConfigError("NEXUS_DB_PATH debe terminar en .sqlite3, .sqlite o .db")
        if _absolute(self.db_path) == _absolute(ai_trader_db_path(env)):
            raise NexusConfigError(
                "NEXUS_DB_PATH no puede ser la base de datos de AI Trader: "
                "NEXUS usa almacenamiento independiente"
            )
        if self.db_path.name == AI_TRADER_DEFAULT_DB_PATH.name:
            raise NexusConfigError("NEXUS_DB_PATH no puede llamarse ai_trader.sqlite3")
        snapshots, diagnostics = _absolute(self.snapshot_dir), _absolute(self.diagnostics_dir)
        if snapshots == diagnostics or snapshots in diagnostics.parents or diagnostics in snapshots.parents:
            raise NexusConfigError("Las instantáneas de investigación y las de diagnóstico deben estar separadas")
