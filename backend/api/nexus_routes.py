"""Read-only HTTP routes of NEXUS (Laboratorio de Trading), under /api/nexus.

Only GET routes. Each request opens the NEXUS research database in SQLite
read-only mode (``mode=ro``), so these routes cannot write anything, and they
never touch the AI Trader database, the PAPER engine or any exchange.
Experiments are created and changed only with the command-line tool
``scripts/nexus/nexus_cli.py``.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

try:
    from backend.nexus import NEXUS_VERSION, RESEARCH_MODE
    from backend.nexus.config import NexusConfig
    from backend.nexus.domain.states import ExperimentStatus
    from backend.nexus.errors import NexusStorageError, RecordNotFoundError
    from backend.nexus.storage import knowledge_core as kc
    from backend.nexus.storage.db import open_read_only, schema_version
except ImportError:
    from nexus import NEXUS_VERSION, RESEARCH_MODE
    from nexus.config import NexusConfig
    from nexus.domain.states import ExperimentStatus
    from nexus.errors import NexusStorageError, RecordNotFoundError
    from nexus.storage import knowledge_core as kc
    from nexus.storage.db import open_read_only, schema_version

SAFETY = {
    "mode": RESEARCH_MODE,
    "live_trading_authorized": False,
    "orders_enabled": False,
    "paper_execution_enabled": False,
}


def build_router(config: NexusConfig) -> APIRouter:
    router = APIRouter(prefix="/api/nexus", tags=["nexus"])

    def _connect():
        try:
            return open_read_only(config.db_path)
        except NexusStorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    @router.get("/health")
    def nexus_health():
        return {"status": "ok", "nexus_version": NEXUS_VERSION, **SAFETY}

    @router.get("/status")
    def nexus_status():
        connection = _connect()
        try:
            counts = kc.status_counts(connection)
            datasets = kc.list_datasets(connection)
            version = schema_version(connection)
        finally:
            connection.close()
        return {
            "nexus_version": NEXUS_VERSION, "schema_version": version,
            "experiments_by_status": counts, "experiments_total": sum(counts.values()),
            "datasets_total": len(datasets),
            "engines": "Fase 1: solo fundación. Los motores científicos aún no están implementados.",
            **SAFETY,
        }

    @router.get("/experiments")
    def nexus_experiments(status: str | None = Query(None)):
        if status is not None and status not in {s.value for s in ExperimentStatus}:
            raise HTTPException(status_code=400, detail="Estado desconocido")
        connection = _connect()
        try:
            items = kc.list_experiments(connection, status)
        finally:
            connection.close()
        return {"experiments": items, **SAFETY}

    @router.get("/experiments/{experiment_id}")
    def nexus_experiment(experiment_id: str):
        connection = _connect()
        try:
            record = kc.get_experiment(connection, experiment_id)
        except RecordNotFoundError:
            raise HTTPException(status_code=404, detail="Experimento no encontrado") from None
        finally:
            connection.close()
        return {"experiment": record, **SAFETY}

    @router.get("/integrity")
    def nexus_integrity():
        connection = _connect()
        try:
            result = kc.verify_integrity(connection)
        finally:
            connection.close()
        return {"integrity": result, **SAFETY}

    return router
