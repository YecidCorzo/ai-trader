import math
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from services.market_services import MarketDataError
from backend.services.market_volatility import volatility_profile

DAY_MS = 86_400_000


def daily_candles(closes):
    return [{"time": i, "open": c, "high": c * 1.02, "low": c * 0.98, "close": c} for i, c in enumerate(closes)]


def binance_rows(closes):
    return [[i * DAY_MS, str(c), str(c * 1.02), str(c * 0.98), str(c), "1"] for i, c in enumerate(closes)]


class VolatilityProfileTests(unittest.TestCase):
    def test_realized_volatility_matches_independent_formula(self):
        closes = [100 * (1 + 0.03 * math.sin(i)) for i in range(400)]
        profile = volatility_profile(daily_candles(closes))
        returns = [math.log(closes[i] / closes[i - 1]) for i in range(370, 400)]
        mean = sum(returns) / 30
        expected = math.sqrt(sum((r - mean) ** 2 for r in returns) / 29) * math.sqrt(365) * 100
        self.assertAlmostEqual(profile["realized_vol_30d_annual_percent"], round(expected, 2))
        self.assertAlmostEqual(profile["average_daily_range_30d_percent"], 4.0, places=2)

    def test_returns_and_drawdown(self):
        closes = [100.0] * 300 + [200.0] * 50 + [100.0] * 51
        profile = volatility_profile(daily_candles(closes))
        self.assertEqual(profile["max_drawdown_365d_percent"], 50.0)
        self.assertEqual(profile["return_30d_percent"], 0.0)
        self.assertEqual(profile["return_90d_percent"], -50.0)
        self.assertEqual(profile["largest_daily_move_90d_percent"], 50.0)

    def test_levels_are_labelled(self):
        calm = volatility_profile(daily_candles([100.0 + (i % 2) * 0.1 for i in range(60)]))
        wild = volatility_profile(daily_candles([100.0 * (1.1 if i % 2 else 1) for i in range(60)]))
        self.assertEqual(calm["volatility_level"], "baja")
        self.assertEqual(wild["volatility_level"], "alta")

    def test_insufficient_or_invalid_history_fails_closed(self):
        with self.assertRaises(ValueError):
            volatility_profile(daily_candles([100.0] * 10))
        bad = daily_candles([100.0] * 40)
        bad[5]["close"] = float("nan")
        with self.assertRaises(ValueError):
            volatility_profile(bad)


class MarketSelectorApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_unsupported_symbol_is_rejected(self):
        response = self.client.get("/api/price", params={"symbol": "DOGEUSDT"})
        self.assertEqual(response.status_code, 400)

    def test_default_symbol_is_still_sol(self):
        with patch("backend.main.market_service.get_price", return_value=150.0):
            response = self.client.get("/api/price")
        self.assertEqual(response.json()["symbol"], "SOL/USDT")

    def test_btc_uses_its_own_market_service(self):
        with patch("backend.main.MarketService.get_price", return_value=90000.0) as get_price:
            response = self.client.get("/api/price", params={"symbol": "BTCUSDT"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"symbol": "BTC/USDT", "price": 90000.0, "source": "Binance",
                                           "data_type": "real_market_data"})
        self.assertTrue(get_price.called)

    def test_volatility_endpoint(self):
        closes = [100 * (1 + 0.03 * math.sin(i)) for i in range(401)]
        with patch("backend.main.MarketService.get_candles", return_value=binance_rows(closes)):
            response = self.client.get("/api/volatility", params={"symbol": "ETHUSDT"})
        data = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["symbol"], "ETH/USDT")
        self.assertIn("realized_vol_30d_annual_percent", data)
        self.assertIn("no implica más ganancia", data["interpretation"])

    def test_comparison_reports_each_market_and_survives_one_failure(self):
        closes = [100 * (1 + 0.03 * math.sin(i)) for i in range(401)]

        def candles(self_service, **kwargs):
            if self_service.symbol == "BTCUSDT":
                raise MarketDataError("down", status_code=503)
            return binance_rows(closes)

        with patch("backend.main.MarketService.get_candles", autospec=True, side_effect=candles):
            response = self.client.get("/api/market-comparison")
        markets = {m["code"]: m for m in response.json()["markets"]}
        self.assertEqual(set(markets), {"SOLUSDT", "BTCUSDT", "ETHUSDT"})
        self.assertEqual(markets["BTCUSDT"]["status"], "unavailable")
        self.assertEqual(markets["ETHUSDT"]["status"], "ok")
        self.assertIn("No indica qué mercado será más rentable", response.json()["note"])


if __name__ == "__main__":
    unittest.main()
