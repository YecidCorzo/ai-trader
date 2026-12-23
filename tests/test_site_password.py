"""Optional site password (HTTP Basic) for opening AI Trader from a phone."""
import base64
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.security.site_password import SitePasswordMiddleware


def make_client():
    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/alerts")
    def alerts():
        return {"alerts": []}

    @app.get("/api/paper/accounts")
    def paper():
        return {"ok": True}

    app.add_middleware(SitePasswordMiddleware, username="trader", password="secreto123")
    return TestClient(app)


def basic(user, password):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


class SitePasswordTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def test_pages_need_the_password_and_the_browser_is_asked_for_it(self):
        response = self.client.get("/api/alerts")
        self.assertEqual(response.status_code, 401)
        self.assertIn("Basic", response.headers["www-authenticate"])
        self.assertEqual(self.client.get("/api/alerts", headers=basic("trader", "mal")).status_code, 401)
        self.assertEqual(self.client.get("/api/alerts", headers=basic("otro", "secreto123")).status_code, 401)
        self.assertEqual(self.client.get("/api/alerts", headers={"Authorization": "Basic %%%"}).status_code, 401)
        self.assertEqual(self.client.get("/api/alerts", headers=basic("trader", "secreto123")).status_code, 200)

    def test_health_stays_open_and_bearer_only_passes_to_the_paper_api(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        bearer = {"Authorization": "Bearer x"}
        self.assertEqual(self.client.get("/api/paper/accounts", headers=bearer).status_code, 200)
        self.assertEqual(self.client.get("/api/alerts", headers=bearer).status_code, 401)

    def test_short_passwords_are_refused(self):
        with self.assertRaises(ValueError):
            SitePasswordMiddleware(None, username="trader", password="corta")


if __name__ == "__main__":
    unittest.main()
