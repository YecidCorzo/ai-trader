"""Mandatory isolation evidence for NEXUS (decision of 2026-12-12, section 6).

Each test class maps to one numbered requirement:

 1. AI Trader works with NEXUS disabled.
 2. AI Trader works when NEXUS fails to initialise.
 3. NEXUS does not modify existing trading records.
 4. NEXUS does not modify existing strategies.
 5. NEXUS cannot send orders.
 6. NEXUS has no access to order-execution endpoints.
 7. NEXUS uses independent storage.
 8. Market adapters are read-only (see also test_nexus_data.ReadOnlyAdapterTests).
 9. Existing pages keep working.
10. The original suite keeps passing: enforced by CI running the whole suite;
    the PR records the before/after counts.
"""
import ast
import hashlib
import sqlite3
import unittest
from pathlib import Path

from fastapi import FastAPI

from nexus.config import NexusConfig, ai_trader_db_path
from nexus.domain.models import ExperimentDesign
from nexus.errors import NexusConfigError, NexusStorageError
from nexus.integration import mount_nexus
from nexus.storage import knowledge_core as kc
from nexus.storage.db import open_read_only, open_writable
from tests.nexus_lab.helpers import BACKEND, ROOT, design_dict, run_app_probe, temp_dir

NEXUS_SOURCES = sorted((BACKEND / "nexus").rglob("*.py")) + [BACKEND / "api" / "nexus_routes.py",
                                                            ROOT / "scripts" / "nexus" / "nexus_cli.py"]
EXISTING_PAGES = ["/", "/health", "/dashboard/", "/dashboard/montrose.html",
                  "/dashboard/noticias.html", "/dashboard/docs.html"]

# AI Trader modules NEXUS must never import (trading, PAPER, auth, its DB layer).
FORBIDDEN_MODULE_PARTS = ("paper", "repositories", "risk_engine", "circuit_breaker", "trade_ledger",
                          "security", "strategies", "infrastructure", "position_review", "entry_ladder",
                          "stock_plan", "timeframe_plan")
# NEXUS does no networking itself; market data comes only through allow-listed services.
FORBIDDEN_NETWORK_MODULES = ("requests", "httpx", "urllib", "http", "socket", "aiohttp", "websockets", "ssl")
# Read-only market-data services NEXUS may use (stage 1: Binance spot and USDT-M perpetual).
ALLOWED_AI_TRADER_MODULES = {
    prefix + module
    for prefix in ("services.", "backend.services.")
    for module in ("market_services", "binance_vision_data", "binance_vision_intraday")
}
ORDER_ENDPOINT_MARKERS = ("/order", "api/v3/order", "fapi/v1/order", "x-mbx-apikey", "apikey",
                          "api_key", "api_secret", "signature", "testnet", "listenkey")

PROBE_ROUTES = (
    "result = {'mount': None if nexus_mount_result is None else nexus_mount_result.reason,"
    " 'pages': {p: client.get(p).status_code for p in %r},"
    " 'routes': sorted([sorted(m.upper() for m in ops), path] for path, ops in app.openapi()['paths'].items()),"
    " 'nexus_health': client.get('/api/nexus/health').status_code}" % (EXISTING_PAGES,)
)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return names


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _init_nexus_db(path: Path) -> None:
    db = open_writable(path)
    core = kc.KnowledgeCore(db, code_commit="test")
    core.propose("Probe", ExperimentDesign.from_dict(design_dict()), actor="PO")
    db.close()


class R01AppWorksWithNexusDisabled(unittest.TestCase):
    def test_default_is_disabled_and_nothing_is_mounted(self):
        probe = run_app_probe({}, PROBE_ROUTES)
        self.assertEqual(probe["mount"], "disabled")
        self.assertEqual(probe["nexus_health"], 404)
        self.assertFalse([r for r in probe["routes"] if r[1].startswith("/api/nexus")])
        self.assertEqual(set(probe["pages"].values()), {200})

    def test_unit_mount_disabled(self):
        app = FastAPI()
        result = mount_nexus(app, env={})
        self.assertEqual((result.enabled, result.mounted, result.reason), (False, False, "disabled"))
        self.assertFalse([p for p in app.openapi()["paths"] if p.startswith("/api/nexus")])


class R02AppSurvivesNexusInitialisationErrors(unittest.TestCase):
    def test_missing_database(self):
        with temp_dir() as tmp:
            probe = run_app_probe({"NEXUS_ENABLED": "true",
                                   "NEXUS_DB_PATH": str(Path(tmp) / "missing.sqlite3")}, PROBE_ROUTES)
        self.assertEqual(probe["mount"], "init_error")
        self.assertEqual(probe["nexus_health"], 404)
        self.assertEqual(set(probe["pages"].values()), {200})

    def test_corrupt_database_file(self):
        with temp_dir() as tmp:
            broken = Path(tmp) / "broken.sqlite3"
            broken.write_bytes(b"esto no es sqlite" * 100)
            probe = run_app_probe({"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(broken)}, PROBE_ROUTES)
        self.assertEqual(probe["mount"], "init_error")
        self.assertEqual(set(probe["pages"].values()), {200})

    def test_invalid_configuration(self):
        probe = run_app_probe({"NEXUS_ENABLED": "quizas"}, PROBE_ROUTES)
        self.assertEqual(probe["mount"], "config_error")
        self.assertEqual(set(probe["pages"].values()), {200})

    def test_router_import_failure_is_logged_not_raised(self):
        def broken_loader(config):
            raise ImportError("módulo de NEXUS roto")

        app = FastAPI()
        with temp_dir() as tmp, self.assertLogs("nexus.integration", level="ERROR") as logs:
            result = mount_nexus(app, env={"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(Path(tmp) / "n.sqlite3")},
                                 storage_check=lambda config: None, router_loader=broken_loader)
        self.assertEqual(result.reason, "init_error")
        self.assertIn("módulo de NEXUS roto", "\n".join(logs.output))

    def test_programming_errors_are_not_hidden(self):
        def buggy_loader(config):
            raise TypeError("bug de programación")

        with temp_dir() as tmp, self.assertRaises(TypeError):
            mount_nexus(FastAPI(), env={"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(Path(tmp) / "n.sqlite3")},
                        storage_check=lambda config: None, router_loader=buggy_loader)

    def test_enabled_and_healthy_mounts_read_only_routes(self):
        with temp_dir() as tmp:
            path = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(path)
            probe = run_app_probe({"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(path)},
                                  PROBE_ROUTES + "\nresult['status'] = client.get('/api/nexus/status').json()")
        self.assertEqual(probe["mount"], "mounted")
        self.assertEqual(probe["nexus_health"], 200)
        self.assertEqual(probe["status"]["experiments_total"], 1)
        self.assertEqual(set(probe["pages"].values()), {200})


class R03NoChangesToTradingRecords(unittest.TestCase):
    def test_ai_trader_database_is_byte_identical_after_nexus_activity(self):
        with temp_dir() as tmp:
            trader_db = Path(tmp) / "ai_trader.sqlite3"
            from infrastructure.database import migrate_database
            self.assertTrue(migrate_database(trader_db))  # the real AI Trader schema, PAPER ledger included
            before = {p.name: _sha256(p) for p in Path(tmp).iterdir()}
            nexus_db = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(nexus_db)
            probe = run_app_probe(
                {"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(nexus_db), "AI_TRADER_DB_PATH": str(trader_db)},
                "result = [client.get(p).status_code for p in ('/api/nexus/status', '/api/nexus/experiments',"
                " '/api/nexus/experiments/NX-0001', '/api/nexus/integrity')]")
            self.assertEqual(probe, [200, 200, 200, 200])
            after = {p.name: _sha256(p) for p in Path(tmp).iterdir() if p.name in before}
        self.assertEqual(before, after)

    def test_dataset_pipeline_leaves_the_ai_trader_database_identical(self):
        from tests.nexus_lab.test_nexus_datasets import Workspace, spot_fetch, vision_with, START, END, NOW_S
        from nexus.datasets import pipeline
        from nexus.ingestion.binance_perp import BinancePerpArchiveAdapter
        from infrastructure.database import migrate_database
        with temp_dir() as tmp:
            trader_db = Path(tmp) / "trader" / "ai_trader.sqlite3"
            migrate_database(trader_db)
            before = {p.name: _sha256(p) for p in trader_db.parent.iterdir()}
            ws = Workspace(Path(tmp) / "nexus")
            perp = BinancePerpArchiveAdapter(fetch=vision_with(), clock=lambda: NOW_S)
            for fetched in (spot_fetch(), perp.fetch_klines("BTCUSDT", "1d", START, END),
                            perp.fetch_funding("BTCUSDT", START, END)):
                ws.snapshot(fetched)
            pipeline.recover(ws.core, ws.db, ws.research, ws.diagnostics, actor="t", action="register")
            self.assertTrue(pipeline.verify_datasets(ws.db, ws.research)["ok"])
            ws.close()
            self.assertEqual(before, {p.name: _sha256(p) for p in trader_db.parent.iterdir()})

    def test_nexus_code_never_imports_trading_or_paper_modules(self):
        for path in NEXUS_SOURCES:
            for name in _imports(path):
                if name.startswith(("nexus", "backend.nexus", "fastapi", "api.nexus_routes",
                                    "backend.api.nexus_routes")):
                    continue
                for part in FORBIDDEN_MODULE_PARTS:
                    with self.subTest(file=path.name, module=name):
                        self.assertNotIn(part, name.split("."))
                        self.assertFalse(any(part in segment for segment in name.split(".")))


class R04NoChangesToStrategies(unittest.TestCase):
    def test_strategy_and_trading_files_unchanged_by_nexus_activity(self):
        watched = sorted((BACKEND / "strategies").glob("*.py")) + sorted((BACKEND / "services").glob("*.py")) \
            + sorted((BACKEND / "indicators").glob("*.py"))
        before = {p: _sha256(p) for p in watched}
        with temp_dir() as tmp:
            path = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(path)
            db = open_writable(path)
            core = kc.KnowledgeCore(db, code_commit="test")
            core.transition("NX-0001", "REJECTED", actor="PO", actor_type="human", reason="prueba")
            kc.verify_integrity(db)
            db.close()
        self.assertEqual(before, {p: _sha256(p) for p in watched})

    def test_only_allowed_ai_trader_modules_are_the_market_data_clients(self):
        local = ("nexus", "backend.nexus", "api.nexus_routes", "backend.api.nexus_routes")
        stdlib_and_web = {"__future__", "ast", "argparse", "contextlib", "dataclasses", "datetime", "enum",
                          "hashlib", "json", "logging", "math", "os", "pathlib", "platform", "re", "sqlite3",
                          "subprocess", "sys", "time", "typing", "fastapi", "gzip", "io", "shutil", "uuid",
                          "csv", "collections", "decimal", "zlib"}
        for path in NEXUS_SOURCES:
            for name in _imports(path):
                if name.startswith(local) or name.split(".")[0] in stdlib_and_web:
                    continue
                with self.subTest(file=path.name, module=name):
                    self.assertIn(name, ALLOWED_AI_TRADER_MODULES)


class R05CannotSendOrders(unittest.TestCase):
    def test_no_network_clients_in_nexus(self):
        for path in NEXUS_SOURCES:
            for name in _imports(path):
                with self.subTest(file=path.name, module=name):
                    self.assertNotIn(name.split(".")[0], FORBIDDEN_NETWORK_MODULES)

    def test_no_order_endpoints_or_credentials_in_nexus(self):
        for path in NEXUS_SOURCES:
            text = path.read_text(encoding="utf-8").lower()
            for marker in ORDER_ENDPOINT_MARKERS:
                with self.subTest(file=path.name, marker=marker):
                    self.assertNotIn(marker, text)

    def test_no_order_like_functions_or_methods(self):
        for path in NEXUS_SOURCES:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    with self.subTest(file=path.name, function=node.name):
                        self.assertFalse(any(word in node.name.lower()
                                             for word in ("order", "execute", "buy", "sell", "place")))


class R06NoExecutionEndpoints(unittest.TestCase):
    def test_enabling_nexus_adds_only_get_routes_under_api_nexus(self):
        disabled = run_app_probe({}, PROBE_ROUTES)["routes"]
        with temp_dir() as tmp:
            path = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(path)
            enabled = run_app_probe({"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(path)}, PROBE_ROUTES)["routes"]
        added = [route for route in enabled if route not in disabled]
        self.assertTrue(added)
        self.assertEqual([route for route in disabled if route not in enabled], [])
        for methods, path in added:
            with self.subTest(path=path):
                self.assertTrue(path.startswith("/api/nexus/"))
                self.assertEqual(methods, ["GET"])
        paper = [r for r in enabled if r[1].startswith("/api/paper")]
        self.assertEqual(paper, [r for r in disabled if r[1].startswith("/api/paper")])


class R07IndependentStorage(unittest.TestCase):
    def test_cannot_point_nexus_at_the_ai_trader_database(self):
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env({"NEXUS_DB_PATH": str(ai_trader_db_path({}))})
        result = mount_nexus(FastAPI(), env={"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(ai_trader_db_path({}))})
        self.assertEqual(result.reason, "config_error")

    def test_web_layer_opens_the_database_read_only(self):
        with temp_dir() as tmp:
            path = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(path)
            connection = open_read_only(path)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("CREATE TABLE t (x INTEGER)")
            finally:
                connection.close()
        routes_source = (BACKEND / "api" / "nexus_routes.py").read_text(encoding="utf-8")
        self.assertNotIn("open_writable", routes_source)
        self.assertNotIn("KnowledgeCore(", routes_source)

    def test_nexus_never_opens_a_non_nexus_database(self):
        with temp_dir() as tmp:
            other = Path(tmp) / "paper.sqlite3"
            connection = sqlite3.connect(other)
            connection.execute("CREATE TABLE paper_trades (id INTEGER)")
            connection.commit()
            connection.close()
            digest = _sha256(other)
            with self.assertRaises(NexusStorageError):
                open_writable(other)
            self.assertEqual(_sha256(other), digest)


class R09ExistingPagesStillWork(unittest.TestCase):
    def test_pages_and_static_assets_with_nexus_enabled(self):
        assets = ["/dashboard/faro.css", "/dashboard/faro_common.js", "/dashboard/noticias.js"]
        with temp_dir() as tmp:
            path = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(path)
            probe = run_app_probe({"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(path)},
                                  "result = {p: client.get(p).status_code for p in %r}" % (EXISTING_PAGES + assets,))
        self.assertEqual(set(probe.values()), {200})

    def test_backend_directory_import_mode_with_nexus_enabled(self):
        with temp_dir() as tmp:
            path = Path(tmp) / "nexus.sqlite3"
            _init_nexus_db(path)
            probe = run_app_probe({"NEXUS_ENABLED": "true", "NEXUS_DB_PATH": str(path), "PYTHONPATH": ""},
                                  "result = nexus_mount_result.reason", cwd=BACKEND)
        self.assertEqual(probe, "mounted")


if __name__ == "__main__":
    unittest.main()
