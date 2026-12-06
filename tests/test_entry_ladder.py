"""Three staggered entries and one stop, built from past crises (no network)."""
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import stock_routes
from backend.main import app
from backend.services.entry_ladder import LadderError, build_ladder


def history(last=97.0, peak=285.0, depths=(-56, -78, -33, -24, -84, -76, -90), crypto=False, lows=()):
    return {
        "is_crypto": crypto,
        "current": {"peak": peak, "last": last},
        "phase": {"last": last},
        "episodes": [{"name": f"Crisis {d}", "max_drawdown_pct": d} for d in depths],
        "structure": {"points": [{"kind": "low", "price": p} for p in lows]},
    }


class LadderTests(unittest.TestCase):
    def test_levels_come_from_deeper_past_falls(self):
        ladder = build_ladder(history(), capital=100000)
        e = ladder["entries"]
        self.assertEqual(e[0]["price"], 97.0)
        # Deeper than today's -66%: -76, -78, -84, -90 -> median -81, deepest -90.
        self.assertAlmostEqual(e[1]["drawdown_pct"], -81.0, places=1)
        self.assertAlmostEqual(e[2]["drawdown_pct"], -90.0, places=1)
        self.assertAlmostEqual(ladder["stop"]["drawdown_pct"], -95.0, places=1)
        self.assertTrue(e[0]["price"] > e[1]["price"] > e[2]["price"] > ladder["stop"]["price"])
        self.assertIn("Crisis -90", e[2]["source"])

    def test_total_loss_with_all_entries_respects_the_risk(self):
        ladder = build_ladder(history(), capital=10000)
        self.assertLessEqual(ladder["max_loss"], 100.0)
        coin = build_ladder(history(last=51000, peak=126000, crypto=True), capital=10000)
        self.assertLessEqual(coin["max_loss"], 100.0)
        self.assertGreater(coin["max_loss"], 99.0)        # fractions use the whole risk budget
        losses = [s["loss_at_stop"] for s in ladder["scenarios"]]
        self.assertEqual(losses, sorted(losses))          # each extra entry adds risk
        ladder = build_ladder(history(), capital=100000)
        averages = [s["average"] for s in ladder["scenarios"]]
        self.assertEqual(averages, sorted(averages, reverse=True))  # each entry lowers the average
        costs = [x["cost"] for x in ladder["entries"]]
        self.assertLess(costs[0], costs[2])               # 30% vs 40% of the money

    def test_stocks_use_whole_shares_and_crypto_fractions(self):
        stock = build_ladder(history(), capital=100000)
        self.assertTrue(all(float(x["units"]).is_integer() for x in stock["entries"]))
        coin = build_ladder(history(last=51000, peak=126000, crypto=True), capital=1000)
        self.assertTrue(any(not float(x["units"]).is_integer() for x in coin["entries"]))
        self.assertEqual(coin["unit_name"], "monedas")

    def test_fallback_when_no_crisis_fell_deeper(self):
        ladder = build_ladder(history(last=20, peak=285, depths=(-56, -33)), capital=10000)
        e = ladder["entries"]
        self.assertIn("Ninguna crisis", e[1]["source"])
        self.assertTrue(e[0]["price"] > e[1]["price"] > e[2]["price"] > ladder["stop"]["price"] > 0)

    def test_snaps_to_a_nearby_candle_support(self):
        base = build_ladder(history(), capital=100000)
        level2 = base["entries"][1]["price"]
        ladder = build_ladder(history(lows=(level2 * 1.02,)), capital=100000)
        self.assertAlmostEqual(ladder["entries"][1]["price"], round(level2 * 1.02 * 1.005, 2), places=1)
        self.assertIn("soporte", ladder["entries"][1]["source"])

    def test_cheap_assets_keep_distinct_levels(self):
        ladder = build_ladder(history(last=0.12, peak=0.40, crypto=True), capital=10000)
        prices = [e["price"] for e in ladder["entries"]] + [ladder["stop"]["price"]]
        self.assertEqual(prices, sorted(set(prices), reverse=True))
        self.assertTrue(all(p < 1 for p in prices))

    def test_invalid_inputs_fail_closed(self):
        for kwargs in ({"capital": 0}, {"capital": 1000, "risk": 0.02}):
            with self.assertRaises(LadderError):
                build_ladder(history(), **kwargs)
        with self.assertRaises(LadderError):
            build_ladder({"current": {}, "episodes": []}, capital=1000)
    def test_small_capital_still_shows_the_levels_and_the_capital_needed(self):
        ladder = build_ladder(history(), capital=1000)
        self.assertEqual(len(ladder["entries"]), 3)
        self.assertFalse(ladder["enough"])
        self.assertGreater(ladder["min_capital"], 1000)
        self.assertIn("necesitarías", ladder["explanation"])
        enough = build_ladder(history(), capital=ladder["min_capital"] + 1)
        self.assertTrue(enough["enough"])
        self.assertTrue(all(e["units"] >= 1 for e in enough["entries"]))
        self.assertLessEqual(enough["max_loss"], (ladder["min_capital"] + 1) * 0.01)


class LadderRouteTests(unittest.TestCase):
    def setUp(self):
        stock_routes._history_cache.clear()
        self.client = TestClient(app)

    def test_ladder_uses_capital_without_refetching(self):
        with mock.patch.object(stock_routes, "compare_history", return_value=history()) as compare:
            small = self.client.get("/api/history/compare", params={"symbol": "COIN", "capital": 200000}).json()
            big = self.client.get("/api/history/compare", params={"symbol": "COIN", "capital": 400000}).json()
        self.assertEqual(compare.call_count, 1)
        self.assertLess(small["ladder"]["max_loss"], big["ladder"]["max_loss"])
        self.assertIsNone(big["ladder_error"])

    def test_ladder_error_does_not_break_the_page(self):
        with mock.patch.object(stock_routes, "compare_history", return_value={"current": {}, "episodes": []}):
            body = self.client.get("/api/history/compare", params={"symbol": "COIN", "capital": 5}).json()
        self.assertIsNone(body["ladder"])
        self.assertTrue(body["ladder_error"])


if __name__ == "__main__":
    unittest.main()
