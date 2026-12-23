"""Discord price alerts: storage, crossing, the message and the routes (no network)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import alert_routes
from backend.main import app
from backend.services.price_alerts import (
    AlertError, AlertStore, alert_message, check_alerts, mask_webhook, send_discord,
)

HOOK = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68


class Response:
    def __init__(self, status_code):
        self.status_code = status_code


class AlertLogicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = AlertStore(Path(self.tmp.name))
        self.env = mock.patch.dict("os.environ", {"DISCORD_WEBHOOK_URL": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_webhook_must_be_a_discord_webhook_and_is_masked(self):
        for bad in ("http://discord.com/api/webhooks/1/x", "https://evil.example/api/webhooks/123456/abc",
                    "https://discord.com/api/webhooks/123456789/short", ""):
            with self.assertRaises(AlertError):
                self.store.save_webhook(bad)
        self.store.save_webhook(HOOK)
        self.assertEqual(self.store.webhook(), HOOK)
        self.assertNotIn("a" * 20, mask_webhook(HOOK))

    def test_alert_rings_once_when_the_price_crosses(self):
        self.store.save_webhook(HOOK)
        below = self.store.add(symbol="EURSEK=X", condition="below", price=11.20, label="Entrada", currency="SEK")
        above = self.store.add(symbol="EURSEK=X", condition="above", price=11.40, label="TP1", currency="SEK")
        post = mock.Mock(return_value=Response(204))
        self.assertEqual(check_alerts(self.store, lambda s: 11.25, http_post=post), [])
        rang = check_alerts(self.store, lambda s: 11.1987, http_post=post)
        self.assertEqual([a["id"] for a in rang], [below["id"]])
        self.assertEqual(post.call_args[0][0], HOOK)
        content = post.call_args[1]["json"]["content"]
        self.assertIn("bajó a **11,1987 SEK**", content)
        self.assertIn("Entrada", content)
        self.assertEqual(post.call_args[1]["json"]["allowed_mentions"], {"parse": []})
        self.assertEqual(check_alerts(self.store, lambda s: 11.0, http_post=post), [])   # rings once
        statuses = {a["id"]: a["status"] for a in self.store.list()}
        self.assertEqual(statuses, {below["id"]: "triggered", above["id"]: "active"})

    def test_failed_send_keeps_the_alert_active_and_bad_prices_are_skipped(self):
        self.store.save_webhook(HOOK)
        self.store.add(symbol="BTCUSDT", condition="above", price=100.0)
        self.store.add(symbol="ETHUSDT", condition="above", price=100.0)

        def price(symbol):
            if symbol == "ETHUSDT":
                raise RuntimeError("no data")
            return 150.0
        self.assertEqual(check_alerts(self.store, price, http_post=mock.Mock(return_value=Response(500))), [])
        self.assertTrue(all(a["status"] == "active" for a in self.store.list()))

    def test_nothing_is_checked_without_a_webhook(self):
        self.store.add(symbol="BTCUSDT", condition="above", price=1.0)
        get_price = mock.Mock(return_value=5.0)
        self.assertEqual(check_alerts(self.store, get_price), [])
        get_price.assert_not_called()

    def test_send_errors_never_show_the_webhook(self):
        with self.assertRaises(AlertError) as ctx:
            send_discord(HOOK, "hola", http_post=mock.Mock(side_effect=ConnectionError("x " + HOOK)))
        self.assertNotIn(HOOK, str(ctx.exception))
        with self.assertRaises(AlertError):
            send_discord(None, "hola")

    def test_small_prices_keep_their_decimals_in_the_message(self):
        alert = {"symbol": "SEKEUR=X", "name": "Comprar coronas", "condition": "above", "price": 0.0901,
                 "currency": "EUR", "label": "TP1", "note": ""}
        self.assertIn("0,090150", alert_message(alert, 0.09015))


class AlertRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(alert_routes, "store", AlertStore(Path(self.tmp.name)))
        self.patch.start()
        self.env = mock.patch.dict("os.environ", {"DISCORD_WEBHOOK_URL": ""})
        self.env.start()
        self.client = TestClient(app)

    def tearDown(self):
        self.env.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def test_create_list_and_delete(self):
        body = {"symbol": "sek to eur", "condition": "below", "price": 11.2, "label": "Entrada"}
        created = self.client.post("/api/alerts", json=body)
        self.assertEqual(created.status_code, 201, created.json())
        self.assertEqual(created.json()["symbol"], "EURSEK=X")
        listed = self.client.get("/api/alerts").json()
        self.assertEqual(len(listed["alerts"]), 1)
        self.assertFalse(listed["discord_configured"])
        self.assertEqual(self.client.delete("/api/alerts/" + created.json()["id"]).status_code, 200)
        self.assertEqual(self.client.delete("/api/alerts/" + created.json()["id"]).status_code, 404)

    def test_bad_input_is_rejected(self):
        for body in ({"symbol": "7203.T", "condition": "above", "price": 1},
                     {"symbol": "BTCUSDT", "condition": "sideways", "price": 1},
                     {"symbol": "BTCUSDT", "condition": "above", "price": -1}):
            self.assertIn(self.client.post("/api/alerts", json=body).status_code, (400, 422))

    def test_webhook_is_saved_masked_and_tested(self):
        self.assertEqual(self.client.put("/api/alerts/discord", json={"url": "https://example.com/x/y/z"}).status_code, 400)
        saved = self.client.put("/api/alerts/discord", json={"url": HOOK}).json()
        self.assertTrue(saved["discord_configured"])
        self.assertNotIn(HOOK, str(self.client.get("/api/alerts").json()))
        with mock.patch("requests.post", return_value=Response(204)) as post:
            self.assertEqual(self.client.post("/api/alerts/discord/test").status_code, 200)
        self.assertEqual(post.call_args[0][0], HOOK)
        self.assertFalse(self.client.delete("/api/alerts/discord").json()["discord_configured"])
        self.assertEqual(self.client.post("/api/alerts/discord/test").status_code, 409)


if __name__ == "__main__":
    unittest.main()
