"""Tests for the read-only EMA 5/13/21/55/200 dashboard chart."""

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from indicators.ema import calculate_ema_series
from services.ema_chart import (
    EMA_PERIODS, FETCH_CANDLES, WARMUP_FACTOR, EmaChartError, build_ema_chart,
)
from services.market_services import MarketDataError

HOUR_MS = 3_600_000
STEP_MS = 6 * HOUR_MS


def klines(closes, start_ms=1_700_000_000_000, step_ms=STEP_MS):
    rows = []
    for i, close in enumerate(closes):
        open_ms = start_ms + i * step_ms
        rows.append([open_ms, str(close), str(close + 1), str(close - 1), str(close),
                     "10", open_ms + step_ms - 1])
    return rows


def after_last_close(rows):
    return rows[-1][6] + 1


class BuildEmaChartTests(unittest.TestCase):
    def test_lines_match_project_ema_and_respect_warm_up(self):
        closes = [100 + (i % 17) for i in range(700)]
        chart = build_ema_chart(klines(closes), after_last_close(klines(closes)))
        self.assertEqual(chart["periods"], list(EMA_PERIODS))
        self.assertEqual(len(chart["candles"]), 300)
        first_shown = 700 - 300
        for period in EMA_PERIODS:
            expected = calculate_ema_series([float(c) for c in closes], period)
            line = chart["ema"][str(period)]
            start = max(first_shown, WARMUP_FACTOR * period - 1)
            self.assertEqual(len(line), 700 - start)
            self.assertAlmostEqual(line[-1]["value"], expected[-1], places=6)

    def test_short_history_hides_lines_that_are_not_warmed_up(self):
        closes = [100 + i for i in range(100)]
        chart = build_ema_chart(klines(closes), after_last_close(klines(closes)))
        self.assertEqual(chart["ema"]["200"], [])
        self.assertEqual(chart["ema"]["55"], [])
        self.assertTrue(chart["ema"]["21"])
        self.assertIsNone(chart["last_closed"]["ema"]["200"])
        self.assertEqual(chart["last_closed"]["order"], "INCOMPLETO")

    def test_rising_market_is_bullish_ordered(self):
        closes = [100 * 1.002 ** i for i in range(900)]
        chart = build_ema_chart(klines(closes), after_last_close(klines(closes)))
        self.assertEqual(chart["last_closed"]["order"], "ALCISTA_ORDENADO")

    def test_falling_market_is_bearish_ordered(self):
        closes = [100 * 0.998 ** i for i in range(900)]
        chart = build_ema_chart(klines(closes), after_last_close(klines(closes)))
        self.assertEqual(chart["last_closed"]["order"], "BAJISTA_ORDENADO")

    def test_detects_up_and_down_crosses_on_closed_candles(self):
        closes = [100.0] * 80 + [90.0] * 20 + [120.0] * 20 + [80.0] * 20
        rows = klines(closes)
        chart = build_ema_chart(rows, after_last_close(rows))
        directions = [cross["direction"] for cross in chart["crosses"]]
        self.assertEqual(directions, ["DOWN", "UP", "DOWN"])
        self.assertEqual(chart["crosses"][1]["time"], rows[100][0] // 1000)

    def test_forming_candle_is_flagged_and_never_creates_a_cross(self):
        closes = [100.0] * 80 + [90.0] * 20 + [200.0]
        rows = klines(closes)
        now_ms = rows[-1][0] + HOUR_MS  # last candle still open
        chart = build_ema_chart(rows, now_ms)
        self.assertFalse(chart["candles"][-1]["closed"])
        self.assertTrue(all(c["closed"] for c in chart["candles"][:-1]))
        self.assertNotIn("UP", [c["direction"] for c in chart["crosses"]])
        self.assertEqual(chart["last_closed"]["time"], rows[-2][0] // 1000)
        self.assertEqual(chart["forming"]["ms_to_close"], STEP_MS - HOUR_MS)
        # The forming candle still gets a provisional EMA point, like TradingView.
        self.assertEqual(chart["ema"]["5"][-1]["time"], rows[-1][0] // 1000)

    def test_rejects_empty_or_malformed_rows(self):
        with self.assertRaises(EmaChartError):
            build_ema_chart([], 0)
        with self.assertRaises(EmaChartError):
            build_ema_chart([[1, "x"]], 0)


class EmaChartRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_route_returns_chart_and_requests_warm_up_candles(self):
        rows = klines([100 + (i % 9) for i in range(FETCH_CANDLES)])
        with patch("backend.main._market") as market:
            market.return_value[0].get_candles.return_value = rows
            market.return_value = (market.return_value[0], "BTC/USDT")
            response = self.client.get("/api/chart/ema?symbol=BTCUSDT&interval=4h")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["symbol"], "BTC/USDT")
        self.assertEqual(body["interval"], "4h")
        self.assertEqual(len(body["candles"]), 300)
        market.return_value[0].get_candles.assert_called_once_with(
            interval="4h", limit=FETCH_CANDLES)

    def test_default_interval_is_six_hours(self):
        rows = klines([100] * 50)
        with patch("backend.main._market") as market:
            service = market.return_value[0]
            service.get_candles.return_value = rows
            market.return_value = (service, "BTC/USDT")
            response = self.client.get("/api/chart/ema")
        self.assertEqual(response.json()["interval"], "6h")

    def test_rejects_unsupported_interval_without_calling_binance(self):
        with patch("backend.main._market") as market:
            response = self.client.get("/api/chart/ema?interval=1m")
        self.assertEqual(response.status_code, 400)
        market.assert_not_called()

    def test_rejects_unsupported_symbol(self):
        response = self.client.get("/api/chart/ema?symbol=DOGEUSDT")
        self.assertEqual(response.status_code, 400)

    def test_upstream_failure_maps_to_http_error_not_500(self):
        with patch("backend.main._market") as market:
            service = market.return_value[0]
            service.get_candles.side_effect = MarketDataError("down", status_code=503)
            market.return_value = (service, "BTC/USDT")
            response = self.client.get("/api/chart/ema")
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
