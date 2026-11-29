import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.market_context import fetch_funding_rate, market_context
from tests.test_trend_signal_history import DAY, START, rows
from tests.test_trend_long_short import up_then_down


class Response:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload


class MarketContextTests(unittest.TestCase):
    def test_short_after_a_crash_gets_a_caution(self):
        closes = [100.0] * 60 + [100.0 * 0.97 ** i for i in range(1, 15)]
        context = market_context(closes, "SHORT", 0.0001)
        self.assertEqual(context["rsi_state"], "bajo")
        self.assertIn("La regla no cambia", context["caution"])
        self.assertTrue(context["macd_in_favour"])
        self.assertTrue(context["funding_note"].startswith("Cobras"))
        self.assertTrue(context["informational_only"])

    def test_long_after_a_spike_gets_a_caution_and_pays_funding(self):
        closes = [100.0] * 60 + [100.0 * 1.03 ** i for i in range(1, 15)]
        context = market_context(closes, "LONG", 0.0002)
        self.assertEqual(context["rsi_state"], "alto")
        self.assertIsNotNone(context["caution"])
        self.assertTrue(context["funding_note"].startswith("Pagas"))

    def test_no_caution_when_rsi_is_normal_and_momentum_against_is_reported(self):
        closes = [100.0 + (i % 5) for i in range(80)]
        context = market_context(closes, "LONG", None)
        self.assertEqual(context["rsi_state"], "normal")
        self.assertIsNone(context["caution"])
        self.assertIsNone(context["funding_note"])

    def test_funding_fetch_fails_soft(self):
        self.assertIsNone(fetch_funding_rate("BTCUSDT", http_get=lambda *a, **k: Response({}, 451)))
        self.assertIsNone(fetch_funding_rate("BTCUSDT", http_get=lambda *a, **k: Response({"x": 1})))
        self.assertEqual(fetch_funding_rate("BTCUSDT", http_get=lambda *a, **k: Response(
            {"lastFundingRate": "0.00010000"})), 0.0001)

    def test_endpoint_includes_context_without_changing_the_signal(self):
        from services.trend_signal_history import parse_perp_klines as app_parse
        candles = app_parse(rows(up_then_down(320, 200)), START + 600 * DAY)
        client = TestClient(app)
        with patch("backend.main.fetch_perp_daily_candles", return_value=candles), \
                patch("backend.main.fetch_funding_rate", return_value=None):
            with_context = client.get("/api/trend-signals", params={"symbol": "BTCUSDT"}).json()
        self.assertIn("rsi_14", with_context["context"])
        with patch("backend.main.fetch_perp_daily_candles", return_value=candles), \
                patch("backend.main.fetch_funding_rate", return_value=None), \
                patch("backend.main.market_context", side_effect=ValueError("x")):
            without = client.get("/api/trend-signals", params={"symbol": "BTCUSDT"}).json()
        self.assertIsNone(without["context"])
        self.assertEqual(with_context["current"], without["current"])


if __name__ == "__main__":
    unittest.main()
