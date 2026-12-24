""""Mi plan": today's bottom estimate, the monthly pick, the portfolio review and its routes (no network)."""
import math
import tempfile
import threading
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import alert_routes, myplan_routes
from backend.main import app
from backend.services import my_plan as mp
from backend.services.price_alerts import AlertStore
from backend.services.stock_market_service import StockCandle

HOOK = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68


def candles_from(closes, spread=0.01):
    start = date(2025, 1, 1)
    return [StockCandle(start + timedelta(days=i), c, c * (1 + spread), c * (1 - spread), c) for i, c in enumerate(closes)]


def bouncing(n=400, floor=80.0, top=120.0, end=95.0):
    """Swings between a floor (touched several times) and a top, ending at ``end``."""
    closes = []
    for i in range(n - 20):
        phase = (i % 60) / 60
        closes.append(floor + (top - floor) * (1 - abs(2 * phase - 1)))
    closes += [closes[-1] + (end - closes[-1]) * (k + 1) / 20 for k in range(20)]
    return closes


class BottomEstimateTests(unittest.TestCase):
    def test_touch_probability(self):
        self.assertEqual(mp.touch_probability(100, 110, 0.5, 0.25), 1.0)
        near = mp.touch_probability(100, 95, 0.5, 0.25)
        far = mp.touch_probability(100, 60, 0.5, 0.25)
        self.assertGreater(near, far)
        self.assertAlmostEqual(mp.touch_probability(100, 100 * math.exp(-0.25), 0.5, 0.25), 2 * mp._phi(-1), places=6)

    def test_zone_comes_from_this_markets_own_support(self):
        estimate = mp.bottom_estimate(candles_from(bouncing()))
        self.assertEqual(estimate["zone"]["source"], "soporte")
        self.assertLess(estimate["zone"]["high"], 95)
        self.assertGreater(estimate["zone"]["low"], 75)
        self.assertIn("compradores", estimate["why"])
        self.assertTrue(0 < estimate["probability_3m"] < 1)
        self.assertEqual(len(estimate["signs"]), 4)

    def test_without_support_the_volatility_range_is_used(self):
        closes = [200 * (0.997 ** i) for i in range(300)]       # straight fall: no swing lows below
        estimate = mp.bottom_estimate(candles_from(closes, spread=0.0005))
        self.assertEqual(estimate["zone"]["source"], "volatilidad")
        self.assertLess(estimate["zone"]["low"], estimate["zone"]["high"])
        with self.assertRaises(ValueError):
            mp.bottom_estimate(candles_from(closes[:50]))

    def test_inside_the_zone_is_cheap(self):
        closes = bouncing(end=81.0)
        estimate = mp.bottom_estimate(candles_from(closes))
        self.assertTrue(estimate["inside"])
        self.assertEqual(estimate["status"], "barata")
        self.assertEqual(estimate["probability_3m"], 1.0)


def fake_estimate(last, high, signs, status="normal", inside=False):
    return {"last": last, "zone": {"low": high * 0.9, "high": high}, "signs_ok": signs, "status": status,
            "status_label": {"barata": "🟢 Barata", "normal": "🟡 Normal", "cara": "🔴 Cara"}[status], "inside": inside}


class PickAndPortfolioTests(unittest.TestCase):
    def test_monthly_money_goes_to_the_one_closest_to_its_bottom(self):
        items = [{"symbol": "AAPL", "label": "AAPL", "estimate": fake_estimate(200, 150, 1, "cara")},
                 {"symbol": "COIN", "label": "COIN", "estimate": fake_estimate(98, 90, 2)},
                 {"symbol": "X", "label": "X", "estimate": None}]
        pick = mp.pick_for_month(items, 100)
        self.assertEqual(pick["symbol"], "COIN")
        self.assertEqual(pick["order"]["type"], "límite")
        self.assertIn("90", pick["how"])
        self.assertIn("AAPL", pick["why"])
        inside = [{"symbol": "BTCUSDT", "label": "BTC", "estimate": fake_estimate(45000, 46000, 1, "barata", True)}]
        self.assertEqual(mp.pick_for_month(inside, 100)["order"]["type"], "mercado")
        self.assertIsNone(mp.pick_for_month([{"symbol": "X", "estimate": None}], 100))

    def test_portfolio_review_finds_concentration_broken_bottom_and_cheap(self):
        purchases = [{"symbol": "COIN", "date": "2026-10-01", "amount": 100, "price": 120, "units": 100 / 120},
                     {"symbol": "COIN", "date": "2026-11-01", "amount": 100, "price": 100, "units": 1.0},
                     {"symbol": "BTCUSDT", "date": "2026-11-01", "amount": 50, "price": 50000, "units": 0.001}]
        review = mp.portfolio_review(purchases, {"COIN": 80.0, "BTCUSDT": 45000.0},
                                     {"COIN": fake_estimate(80, 95, 1), "BTCUSDT": fake_estimate(45000, 46000, 3, "barata", True)})
        coin = next(p for p in review["positions"] if p["symbol"] == "COIN")
        self.assertAlmostEqual(coin["average"], 200 / (100 / 120 + 1), places=2)
        self.assertEqual(coin["buys"], 2)
        levels = [f["level"] for f in review["findings"]]
        self.assertEqual(levels[0], "alerta")                       # COIN fell below its estimated bottom
        self.assertIn("aviso", levels)                               # COIN is most of the portfolio
        self.assertIn("oportunidad", levels)                         # BTC is cheap
        self.assertLess(review["summary"]["result"], 0)
        self.assertIn("Todavía no", mp.portfolio_review([], {}, {})["headline"])


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(myplan_routes, "store", mp.PlanStore(Path(self.tmp.name))),
            mock.patch.object(alert_routes, "store", AlertStore(Path(self.tmp.name))),
            mock.patch.object(myplan_routes, "trading_signals", return_value=[
                {"symbol": "BTCUSDT", "label": "BTC", "direction": "SHORT", "new_today": False, "exit_level": 68860.25,
                 "exit_rule": "Cambia a LONG si…", "error": None}]),
            mock.patch.object(myplan_routes, "market", side_effect=lambda s: {
                "symbol": s, "label": s, "name": s, "currency": "USD", "is_crypto": s.endswith("USDT"),
                "estimate": fake_estimate(98.0 if s == "COIN" else 45000.0, 90.0 if s == "COIN" else 40000.0, 2),
                "error": None}),
            mock.patch.dict("os.environ", {"DISCORD_WEBHOOK_URL": ""}),
            mock.patch.object(myplan_routes, "fed_wind", return_value={"wind": "neutral", "label": "🏦", "text": "x", "press": []}),
        ]
        for p in self.patches:
            p.start()
        self.client = TestClient(app)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_plan_settings_and_purchases(self):
        body = self.client.get("/api/myplan").json()
        self.assertEqual(body["settings"]["monthly"], 100.0)
        self.assertEqual([i["symbol"] for i in body["items"]], mp.DEFAULT_LIST)
        self.assertIn(body["pick"]["symbol"], mp.DEFAULT_LIST)
        self.assertEqual(body["trading"][0]["direction"], "SHORT")
        saved = self.client.put("/api/myplan/settings", json={"markets": ["coin", "btc"], "monthly": 150}).json()
        self.assertEqual(saved, {"list": ["COIN", "BTCUSDT"], "monthly": 150.0})
        added = self.client.post("/api/myplan/portfolio", json={"symbol": "COIN", "date": "2026-12-01", "amount": 100, "price": 100})
        self.assertEqual(added.status_code, 201)
        future = self.client.post("/api/myplan/portfolio", json={"symbol": "COIN", "date": "2099-01-01", "amount": 1, "price": 1})
        self.assertEqual(future.status_code, 400)
        review = self.client.get("/api/myplan").json()["portfolio"]
        self.assertEqual(review["positions"][0]["symbol"], "COIN")
        self.assertEqual(review["positions"][0]["result"], -2.0)
        self.assertEqual(self.client.delete("/api/myplan/portfolio/" + added.json()["id"]).status_code, 200)

    def test_a_hung_source_never_blocks_the_page(self):
        release, calls = threading.Event(), []

        def hung_fed():
            calls.append(1)
            release.wait(10)
            return {"wind": "a favor", "label": "Fed", "text": "", "press": []}
        with mock.patch.object(myplan_routes, "fed_wind", side_effect=hung_fed), \
                mock.patch.object(myplan_routes, "PLAN_DEADLINE_SECONDS", 0.5), \
                mock.patch.dict(myplan_routes._jobs, {}, clear=True):
            started = time.monotonic()
            body = self.client.get("/api/myplan").json()
            self.assertLess(time.monotonic() - started, 3)
            self.assertEqual(body["late"], ["la Fed"])
            self.assertIsNone(body["fed"]["wind"])
            self.assertIsNotNone(body["pick"])                     # the rest of the plan is there
            release.set()
            body = self.client.get("/api/myplan").json()           # the late answer is used, not asked again
            self.assertEqual((body["late"], body["fed"]["wind"], len(calls)), ([], "a favor", 1))

    def test_sources_load_at_the_same_time_and_a_late_market_is_named(self):
        def slow(symbol):
            time.sleep(5 if symbol == "COIN" else 0.4)
            return {"symbol": symbol, "label": symbol, "name": symbol, "currency": "USD",
                    "estimate": fake_estimate(98.0, 90.0, 2), "error": None}
        with mock.patch.object(myplan_routes, "market", side_effect=slow), \
                mock.patch.object(myplan_routes, "PLAN_DEADLINE_SECONDS", 1.0), \
                mock.patch.dict(myplan_routes._jobs, {}, clear=True):
            started = time.monotonic()
            body = self.client.get("/api/myplan").json()
            self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(body["late"], ["COIN"])
        self.assertIn("sigue cargando", body["items"][0]["error"])
        self.assertNotEqual(body["pick"]["symbol"], "COIN")

    def test_watcher_writes_to_discord_once_per_day(self):
        myplan_routes.store.add_purchase(symbol="COIN", day="2026-12-01", amount=100, price=100)
        self.assertEqual(myplan_routes.watch_portfolio(force=True), [])          # no webhook yet
        alert_routes.store.save_webhook(HOOK)
        with mock.patch.object(myplan_routes, "market", return_value={
                "symbol": "COIN", "label": "COIN", "currency": "USD",
                "estimate": fake_estimate(70.0, 95.0, 1), "error": None}):
            post = mock.Mock(return_value=mock.Mock(status_code=204))
            sent = myplan_routes.watch_portfolio(force=True, http_post=post)
            self.assertEqual([f["level"] for f in sent], ["alerta"])
            self.assertIn("COIN", post.call_args[1]["json"]["content"])
            self.assertEqual(myplan_routes.watch_portfolio(force=True, http_post=post), [])   # once per day


if __name__ == "__main__":
    unittest.main()
