"""NEXUS command-line tool: the only way to write to the Knowledge Core.

Run from the repository root:

    PYTHONPATH=backend python scripts/nexus/nexus_cli.py init-db
    PYTHONPATH=backend python scripts/nexus/nexus_cli.py propose --file docs/nexus/experiments/NX-0001.json --actor "Product Owner"
    PYTHONPATH=backend python scripts/nexus/nexus_cli.py list
    PYTHONPATH=backend python scripts/nexus/nexus_cli.py show NX-0001
    PYTHONPATH=backend python scripts/nexus/nexus_cli.py transition NX-0001 APPROVED_FOR_EXPERIMENT \
        --actor "ChatGPT (arquitectura)" --actor-type human --reason "..." --approval-reference "..."
    PYTHONPATH=backend python scripts/nexus/nexus_cli.py verify

Datasets (Phase 2, stage 1: Binance spot and USDT-M perpetual):

    ... nexus_cli.py sources
    ... nexus_cli.py snapshot --source binance_spot_klines --symbol BTCUSDT --interval 1d --start 2024-01-01 --end 2024-12-31
    ... nexus_cli.py snapshot --source binance_perp_klines --symbol BTCUSDT --interval 1d --start 2024-01-01 --end 2024-12-31
    ... nexus_cli.py snapshot --source binance_perp_funding --symbol BTCUSDT --start 2024-01-01 --end 2024-12-31
    ... nexus_cli.py datasets | diagnostics
    ... nexus_cli.py dataset-verify [DS-0001@1]
    ... nexus_cli.py dataset-reconstruct DS-0001@1
    ... nexus_cli.py dataset-recover [--register | --quarantine]

It writes only to the NEXUS research database (NEXUS_DB_PATH or
data/nexus_research.sqlite3). It never contacts an exchange and has no
command that trades. Works whether NEXUS_ENABLED is true or false: the flag
controls the web routes only.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from datetime import date  # noqa: E402

from nexus.config import NexusConfig  # noqa: E402
from nexus.datasets import pipeline  # noqa: E402
from nexus.datasets.store import SnapshotStore  # noqa: E402
from nexus.ingestion.binance_perp import BinancePerpArchiveAdapter  # noqa: E402
from nexus.ingestion.binance_spot import BinanceSpotCandleAdapter  # noqa: E402
from nexus.ingestion.registry import SOURCES  # noqa: E402
from nexus.domain.models import ExperimentDesign  # noqa: E402
from nexus.errors import NexusError  # noqa: E402
from nexus.logging_setup import configure_cli_logging, get_logger  # noqa: E402
from nexus.storage import knowledge_core as kc  # noqa: E402
from nexus.storage.db import open_read_only, open_writable  # noqa: E402


def _config(args) -> NexusConfig:
    config = NexusConfig.from_env()
    if args.db:
        config = NexusConfig(enabled=config.enabled, db_path=Path(args.db), snapshot_dir=config.snapshot_dir,
                             diagnostics_dir=config.diagnostics_dir)
        config.validate(os.environ)
    return config


def _print(value) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NEXUS Knowledge Core (solo investigación)")
    parser.add_argument("--db", help="Ruta de la base de NEXUS (por defecto NEXUS_DB_PATH)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db", help="Crea o migra la base de investigación")
    sub.add_parser("list", help="Lista los experimentos")
    show = sub.add_parser("show", help="Muestra un experimento con su historial")
    show.add_argument("experiment_id")
    propose = sub.add_parser("propose", help="Registra una hipótesis (PROPOSED) desde un JSON")
    propose.add_argument("--file", required=True)
    propose.add_argument("--actor", required=True)
    version = sub.add_parser("add-version", help="Añade una versión (resultados, refutaciones...)")
    version.add_argument("experiment_id")
    version.add_argument("--file", required=True)
    version.add_argument("--actor", required=True)
    version.add_argument("--reason", required=True)
    transition = sub.add_parser("transition", help="Cambia el estado de un experimento")
    transition.add_argument("experiment_id")
    transition.add_argument("target")
    transition.add_argument("--actor", required=True)
    transition.add_argument("--actor-type", required=True, choices=["human", "system", "agent"])
    transition.add_argument("--reason", required=True)
    transition.add_argument("--approval-reference")
    sub.add_parser("verify", help="Verifica la cadena de auditoría y los hashes")
    sub.add_parser("sources", help="Fichas de las fuentes de datos de la etapa 1")
    snap = sub.add_parser("snapshot", help="Lee una fuente, guarda la instantánea y la registra")
    snap.add_argument("--source", required=True, choices=sorted(SOURCES))
    snap.add_argument("--symbol", required=True)
    snap.add_argument("--interval", default="1d")
    snap.add_argument("--start", required=True, type=date.fromisoformat)
    snap.add_argument("--end", required=True, type=date.fromisoformat)
    snap.add_argument("--actor", default="nexus-cli")
    sub.add_parser("datasets", help="Lista los datasets de investigación")
    sub.add_parser("diagnostics", help="Lista los datos defectuosos guardados para diagnóstico")
    dverify = sub.add_parser("dataset-verify", help="Verifica las instantáneas de los datasets")
    dverify.add_argument("ref", nargs="?")
    drebuild = sub.add_parser("dataset-reconstruct", help="Reconstruye un dataset y compara el hash")
    drebuild.add_argument("ref")
    drecover = sub.add_parser("dataset-recover", help="Busca objetos huérfanos y temporales")
    mode = drecover.add_mutually_exclusive_group()
    mode.add_argument("--register", action="store_true")
    mode.add_argument("--quarantine", action="store_true")
    drecover.add_argument("--actor", default="nexus-cli")
    args = parser.parse_args(argv)
    if args.command == "sources":
        _print(SOURCES)
        return 0

    configure_cli_logging()
    log = get_logger("cli")
    try:
        config = _config(args)
        research = SnapshotStore(config.snapshot_dir)
        diagnostics = SnapshotStore(config.diagnostics_dir, kind="diagnostic")
        if args.command in {"datasets", "diagnostics", "dataset-verify", "dataset-reconstruct"}:
            connection = open_read_only(config.db_path)
            try:
                if args.command == "datasets":
                    _print(kc.list_datasets(connection))
                elif args.command == "diagnostics":
                    _print(kc.list_diagnostics(connection))
                elif args.command == "dataset-verify":
                    result = pipeline.verify_datasets(connection, research, ref=args.ref)
                    result["records_without_file"] = pipeline.dangling_records(connection, research, diagnostics)
                    _print(result)
                    return 0 if result["ok"] and not result["records_without_file"] else 2
                else:
                    result = pipeline.reconstruct(connection, research, args.ref)
                    result.pop("records")
                    _print(result)
                    return 0 if result["identical"] else 2
            finally:
                connection.close()
            return 0
        if args.command in {"list", "show", "verify"}:
            connection = open_read_only(config.db_path)
            try:
                if args.command == "list":
                    _print(kc.list_experiments(connection))
                elif args.command == "show":
                    _print(kc.get_experiment(connection, args.experiment_id))
                else:
                    result = kc.verify_integrity(connection)
                    _print(result)
                    return 0 if result["ok"] else 2
            finally:
                connection.close()
            return 0
        connection = open_writable(config.db_path)
        try:
            core = kc.KnowledgeCore(connection)
            if args.command == "init-db":
                log.info("Base de NEXUS lista", extra={"db_path": str(config.db_path)})
            elif args.command == "propose":
                spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
                experiment_id = core.propose(spec["title"], ExperimentDesign.from_dict(spec["design"]),
                                             actor=args.actor, experiment_id=spec.get("experiment_id"))
                log.info("Hipótesis registrada", extra={"experiment_id": experiment_id})
            elif args.command == "add-version":
                spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
                number = core.add_version(args.experiment_id, ExperimentDesign.from_dict(spec["design"]),
                                          actor=args.actor, change_reason=args.reason)
                log.info("Versión registrada", extra={"experiment_id": args.experiment_id, "version": number})
            elif args.command == "snapshot":
                if args.source == "binance_spot_klines":
                    fetched = BinanceSpotCandleAdapter().fetch_period(args.symbol, args.interval, args.start, args.end)
                elif args.source == "binance_perp_klines":
                    fetched = BinancePerpArchiveAdapter().fetch_klines(args.symbol, args.interval, args.start,
                                                                       args.end)
                else:
                    fetched = BinancePerpArchiveAdapter().fetch_funding(args.symbol, args.start, args.end)
                result = pipeline.snapshot_and_register(core, research, diagnostics, fetched, actor=args.actor)
                _print(result)
            elif args.command == "dataset-recover":
                action = "register" if args.register else "quarantine" if args.quarantine else "report"
                _print(pipeline.recover(core, connection, research, diagnostics, actor=args.actor, action=action))
            elif args.command == "transition":
                core.transition(args.experiment_id, args.target, actor=args.actor,
                                actor_type=args.actor_type, reason=args.reason,
                                approval_reference=args.approval_reference)
                log.info("Estado cambiado", extra={"experiment_id": args.experiment_id, "to": args.target})
        finally:
            connection.close()
    except (NexusError, ValueError, KeyError, OSError, sqlite3.Error) as error:
        log.error("Operación rechazada: %s", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
