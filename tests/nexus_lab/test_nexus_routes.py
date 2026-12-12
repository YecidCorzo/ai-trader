import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus.config import NexusConfig
from nexus.domain.models import ExperimentDesign
from nexus.storage import knowledge_core as kc
from nexus.storage.db import open_writable
from tests.nexus_lab.helpers import design_dict, temp_dir

try:
    from backend.api.nexus_routes import build_router
except ImportError:
    from api.nexus_routes import build_router


class NexusRoutesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_dir()
        self.path = Path(self._tmp.name) / "nexus.sqlite3"
        app = FastAPI()
        app.include_router(build_router(NexusConfig(enabled=True, db_path=self.path)))
        self.client = TestClient(app)

    def tearDown(self):
        self._tmp.cleanup()

    def seed(self):
        db = open_writable(self.path)
        core = kc.KnowledgeCore(db, code_commit="test")
        core.propose("Uno", ExperimentDesign.from_dict(design_dict()), actor="PO")
        second = core.propose("Dos", ExperimentDesign.from_dict(design_dict()), actor="PO")
        core.transition(second, "REJECTED", actor="PO", actor_type="human", reason="descartado")
        db.close()

    def test_health_declares_research_only(self):
        body = self.client.get("/api/nexus/health").json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["mode"], "RESEARCH_ONLY")
        self.assertFalse(body["live_trading_authorized"])
        self.assertFalse(body["orders_enabled"])

    def test_uninitialised_database_is_503_not_created(self):
        response = self.client.get("/api/nexus/status")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(self.path.exists())

    def test_status_and_experiments(self):
        self.seed()
        status = self.client.get("/api/nexus/status").json()
        self.assertEqual(status["experiments_total"], 2)
        self.assertEqual(status["experiments_by_status"]["REJECTED"], 1)
        listing = self.client.get("/api/nexus/experiments", params={"status": "PROPOSED"}).json()
        self.assertEqual([e["experiment_id"] for e in listing["experiments"]], ["NX-0001"])
        record = self.client.get("/api/nexus/experiments/NX-0002").json()["experiment"]
        self.assertEqual(record["status"], "REJECTED")
        self.assertEqual(self.client.get("/api/nexus/experiments/NX-0099").status_code, 404)
        self.assertEqual(self.client.get("/api/nexus/experiments", params={"status": "LIVE"}).status_code, 400)
        self.assertTrue(self.client.get("/api/nexus/integrity").json()["integrity"]["ok"])

    def test_write_methods_do_not_exist(self):
        self.seed()
        for method in ("post", "put", "patch", "delete"):
            for path in ("/api/nexus/experiments", "/api/nexus/experiments/NX-0001", "/api/nexus/status"):
                with self.subTest(method=method, path=path):
                    self.assertEqual(getattr(self.client, method)(path).status_code, 405)


if __name__ == "__main__":
    unittest.main()
