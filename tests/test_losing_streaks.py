from decimal import Decimal
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from services.losing_streaks import (
    ROUND_TRIP_COST, closed_trades, longest_losing_streak, probability_of_streak, streak_summary,
)


def event(day, direction, price, leverage="1.0"):
    return {"execute_on": day, "direction": direction, "execution_open": str(price), "leverage": leverage}


class ClosedTradesTests(unittest.TestCase):
    def test_signed_returns_with_costs_and_exposure(self):
        trades = closed_trades([event("d1", "LONG", 100, "0.5"), event("d2", "SHORT", 110), event("d3", "LONG", 99)])
        self.assertEqual(len(trades), 2)
        self.assertEqual(Decimal(trades[0]["account_return"]), Decimal("0.5") * (Decimal("0.10") - ROUND_TRIP_COST))
        self.assertEqual(Decimal(trades[1]["account_return"]), Decimal("0.1") - ROUND_TRIP_COST)
        self.assertTrue(all(t["win"] for t in trades))

    def test_open_trade_and_missing_prices_are_excluded(self):
        trades = closed_trades([event("d1", "LONG", 100), {"execute_on": "d2", "direction": "SHORT",
                                                            "execution_open": None, "leverage": "1"}])
        self.assertEqual(trades, [])


class StreakTests(unittest.TestCase):
    def test_longest_streak_and_its_cost(self):
        trades = [{"entry": f"e{i}", "exit": f"x{i}", "account_return": r, "win": Decimal(r) > 0}
                  for i, r in enumerate(["-0.1", "0.2", "-0.1", "-0.1", "0.05", "-0.5"])]
        streak = longest_losing_streak(trades)
        self.assertEqual(streak["length"], 2)
        self.assertEqual(Decimal(streak["account_drop"]), Decimal("0.19"))
        self.assertEqual((streak["from"], streak["to"]), ("e2", "x3"))

    def test_no_trades(self):
        self.assertEqual(longest_losing_streak([])["length"], 0)

    def test_probability_matches_enumeration(self):
        self.assertAlmostEqual(probability_of_streak(0.5, 3, 2), 3 / 8)
        self.assertAlmostEqual(probability_of_streak(0.5, 1, 2), 0.0)
        self.assertAlmostEqual(probability_of_streak(1.0, 10, 10), 1.0)
        self.assertGreater(probability_of_streak(0.76, 100, 10), probability_of_streak(0.76, 100, 15))

    def test_summary_shape(self):
        summary = streak_summary([event("d1", "LONG", 100), event("d2", "SHORT", 90), event("d3", "LONG", 95)])
        self.assertEqual(summary["recent"]["trades"], 2)
        self.assertEqual(summary["recent"]["longest_losing_streak"]["length"], 2)
        self.assertEqual(set(summary["probabilities"]["at_least"]), {"5", "10", "15"})


class StreaksRouteAndFrontendTests(unittest.TestCase):
    def test_trend_signals_includes_streaks(self):
        history = {"events": [event("d1", "LONG", 100), event("d2", "SHORT", 90)], "current": {"direction": "SHORT"}}
        with patch.object(main, "fetch_perp_daily_candles", return_value=[]), \
                patch.object(main, "signal_history", return_value=history), \
                patch.object(main, "fetch_funding_rate", side_effect=ValueError("x")):
            response = TestClient(main.app).get("/api/trend-signals?symbol=BTCUSDT")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["streaks"]["recent"]["trades"], 1)

    def test_panel_is_wired(self):
        markup = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="streaks-box"', markup)
        self.assertEqual(len(re.findall(r"function\s+renderStreaks\s*\(", markup)), 1)
        self.assertIn("renderStreaks(data.streaks);", markup)


if __name__ == "__main__":
    unittest.main()
