"""'Mi posición abierta': advice for a trade that is already open (PAPER only)."""
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import stock_routes
from backend.main import app
from backend.services.position_review import PositionError, review_position
from tests.test_timeframe_plan import candles, wave_closes


def review(**kw):
    base = dict(direction="LONG", entry=100.0, last=100.0, atr=2.0, signal="LONG", stop=96.0)
    base.update(kw)
    return review_position(**base)


class ReviewRulesTests(unittest.TestCase):
    def test_signal_in_favour_keeps_the_trade(self):
        r = review(last=101)
        self.assertEqual(r["action"], "MANTENER")
        self.assertEqual(r["suggested_stop"], 96)
        self.assertFalse(r["stop_changed"])

    def test_in_favour_and_far_in_profit_suggests_trailing_the_stop(self):
        r = review(last=110)                      # 2.5R
        self.assertEqual(r["action"], "MANTENER")
        self.assertEqual(r["suggested_stop"], 106)  # 110 - 2 ATR
        self.assertTrue(r["stop_changed"])

    def test_signal_against_while_losing_never_widens_the_stop(self):
        r = review(last=98, signal="SHORT")
        self.assertEqual(r["action"], "VIGILAR")
        self.assertEqual(r["suggested_stop"], 96)

    def test_signal_against_with_small_profit_moves_stop_to_entry(self):
        r = review(last=101.5, signal="SHORT")    # 0.75 ATR in profit, under 1R
        self.assertEqual(r["action"], "PROTEGER")
        self.assertEqual(r["suggested_stop"], 100)

    def test_signal_against_with_one_r_profit_secures_gain(self):
        r = review(last=105, signal="SHORT")
        self.assertEqual(r["action"], "ASEGURAR")
        self.assertEqual(r["suggested_stop"], 101)  # 105 - 2 ATR, above the entry

    def test_stop_already_hit(self):
        self.assertEqual(review(last=95.5)["action"], "CERRADA")

    def test_without_stop_asks_for_one_or_to_close(self):
        r = review(stop=None, last=99)
        self.assertEqual(r["action"], "PON UN SL")
        self.assertEqual(r["suggested_stop"], 96)
        self.assertEqual(review(stop=None, last=95)["action"], "CERRAR")

    def test_short_mirrors_long(self):
        r = review(direction="SHORT", entry=100, stop=104, last=90, signal="LONG")
        self.assertEqual(r["action"], "ASEGURAR")
        self.assertEqual(r["suggested_stop"], 94)   # 90 + 2 ATR, below the entry
        self.assertTrue(any("baja el SL" in step for step in r["steps"]))
        self.assertEqual(review(direction="SHORT", stop=104, last=104.5, signal="SHORT")["action"], "CERRADA")

    def test_amounts_with_quantity(self):
        r = review(last=102, quantity=3)
        self.assertEqual(r["pnl"], 6)
        self.assertEqual(r["result_at_stop"], -12)
        self.assertEqual(r["r_multiple"], 0.5)

    def test_neutral_signal_keeps_and_support_note(self):
        r = review(last=101, signal="ESPERAR", support=99)
        self.assertEqual(r["action"], "MANTENER")
        self.assertTrue(any("Soporte cercano" in step for step in r["steps"]))

    def test_invalid_input(self):
        with self.assertRaises(PositionError):
            review(direction="UP")
        with self.assertRaises(PositionError):
            review(entry=0)


class ReviewRouteTests(unittest.TestCase):
    def setUp(self):
        stock_routes._tf_cache.clear()
        self.client = TestClient(app)

    def test_crypto_long_review(self):
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=60)):
            res = self.client.get("/api/position/review",
                                  params={"symbol": "SOLUSDT", "tf": "1h", "direction": "LONG", "entry": 200, "stop": 190})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["signal"], "LONG")
        self.assertIn(body["action"], ("MANTENER",))
        self.assertFalse(body["live_trading_authorized"])
        self.assertIn("en prueba", body["signal_source"])

    def test_btc_daily_uses_the_validated_direction(self):
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=1440)), \
                mock.patch.object(stock_routes, "_validated_direction", return_value="SHORT"):
            body = self.client.get("/api/position/review", params={
                "symbol": "BTCUSDT", "tf": "1d", "direction": "LONG", "entry": 200, "stop": 190}).json()
        self.assertEqual(body["signal"], "SHORT")
        self.assertIn("validada", body["signal_source"])

    def test_rejects_bad_input(self):
        self.assertEqual(self.client.get("/api/position/review", params={
            "symbol": "SOLUSDT", "direction": "UP", "entry": 1}).status_code, 422)
        self.assertEqual(self.client.get("/api/position/review", params={
            "symbol": "SOLUSDT", "direction": "LONG", "entry": -1}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
