"""Optional, fail-safe mounting of NEXUS into the AI Trader FastAPI app.

* ``NEXUS_ENABLED`` is ``false`` by default: nothing is mounted.
* When enabled, NEXUS validates its configuration, checks that its own
  database exists and is migrated (read-only check), then mounts its GET-only
  router. The web app never creates or migrates the database.
* Expected initialisation failures — invalid configuration, missing or broken
  NEXUS database, a NEXUS module that cannot be imported — are logged with
  the traceback and AI Trader keeps running without NEXUS.
* Programming errors (TypeError, AttributeError, ...) are NOT caught here, on
  purpose: they must fail tests and CI instead of being hidden.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Callable, Mapping

from .config import NexusConfig
from .errors import NexusConfigError, NexusInitError, NexusStorageError

logger = logging.getLogger("nexus.integration")


@dataclass(frozen=True)
class NexusMountResult:
    enabled: bool
    mounted: bool
    reason: str


def _default_router_loader(config: NexusConfig):
    try:
        from backend.api.nexus_routes import build_router
    except ImportError:
        from api.nexus_routes import build_router
    return build_router(config)


def _check_storage(config: NexusConfig) -> None:
    from .storage.db import open_read_only
    connection = open_read_only(config.db_path)
    connection.close()


def mount_nexus(app, *, env: Mapping[str, str] | None = None,
                router_loader: Callable | None = None,
                storage_check: Callable | None = None) -> NexusMountResult:
    env = os.environ if env is None else env
    try:
        config = NexusConfig.from_env(env)
    except NexusConfigError:
        logger.exception("Configuración de NEXUS no válida: AI Trader continúa sin NEXUS")
        return NexusMountResult(enabled=False, mounted=False, reason="config_error")
    if not config.enabled:
        logger.info("NEXUS deshabilitado (NEXUS_ENABLED=false)")
        return NexusMountResult(enabled=False, mounted=False, reason="disabled")
    try:
        (storage_check or _check_storage)(config)
        router = (router_loader or _default_router_loader)(config)
    except (NexusInitError, NexusStorageError, ImportError):
        logger.exception("NEXUS no pudo inicializarse: AI Trader continúa sin NEXUS")
        return NexusMountResult(enabled=True, mounted=False, reason="init_error")
    app.include_router(router)
    logger.info("NEXUS montado en /api/nexus (solo lectura, modo investigación)")
    return NexusMountResult(enabled=True, mounted=True, reason="mounted")
