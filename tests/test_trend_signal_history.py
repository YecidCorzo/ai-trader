from datetime import datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.binance_vision_data import VisionDataError
from backend.services.trend_signal_history import (
    KLINES_URL, fetch_perp_daily_candles, parse_perp_klines, signal_history,
)
from tests.test_trend_long_short import up_then_down

DAY = 86_400_000
START = 1_700_006_400_000 // DAY * DAY


def rows(closes, start=START):
    out, previous = [], closes[0]
    for i, close in enumerate(closes):
        t = start + i * DAY
        high, low = max(previous, close) * 1.01, min(previous, close) * 0.99
        out.append([t, str(previous), str(high), str(low), str(close), "1", t + DAY - 1])
        previous = close
    return out


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload


class ParseTests(unittest.TestCase):
    def test_drops_the_forming_candle_and_keeps_decimals(self):
        data = rows([100, 101, 102])
        now = START + 2 * DAY + 5
        candles = parse_perp_klines(data, now)
        self.assertEqual(len(candles), 2)
        self.assertIsInstance(candles[0].close, Decimal)

    def test_gaps_and_bad_values_fail_closed(self):
        data = rows([100, 101, 102, 103])
        del data[1]
        with self.assertRaisesRegex(VisionDataError, "Hueco"):
            parse_perp_klines(data, START + 10 * DAY)
        bad = rows([100, 101])
        bad[0][4] = "nan"
        with self.assertRaises(VisionDataError):
            parse_perp_klines(bad, START + 10 * DAY)

    def test_fetch_uses_public_klines_only_and_rejects_other_symbols(self):
        calls = []

        def http_get(url, params, timeout):
            calls.append((url, params))
            return FakeResponse(rows([100, 101]))

        fetch_perp_daily_candles("BTCUSDT", http_get=http_get, now_ms=START + 10 * DAY)
        self.assertEqual(calls[0][0], KLINES_URL)
        self.assertEqual(calls[0][1]["interval"], "1d")
        with self.assertRaises(VisionDataError):
            fetch_perp_daily_candles("SOLUSDT", http_get=http_get)
        with self.assertRaisesRegex(VisionDataError, "451"):
            fetch_perp_daily_candles("ETHUSDT", http_get=lambda *a, **k: FakeResponse([], 451))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.candles = parse_perp_klines(rows(up_then_down(320, 200)), START + 600 * DAY)

    def test_events_alternate_and_match_current_state(self):
        history = signal_history(self.candles, "BTCUSDT")
        directions = [history["first_decision"]["direction"]] + [e["direction"] for e in history["events"]]
        self.assertTrue(all(a != b for a, b in zip(directions, directions[1:])))
        self.assertTrue(history["events"])
        self.assertEqual(history["current"]["direction"], directions[-1])
        self.assertEqual(history["events"][-1]["closes_previous"], directions[-2])
        self.assertFalse(history["live_trading_authorized"])
        self.assertLessEqual(Decimal(history["current"]["leverage"]), 1)

    def test_execution_uses_next_open_and_pending_when_not_yet_open(self):
        history = signal_history(self.candles, "BTCUSDT")
        by_day = {str(datetime.fromtimestamp(c.open_time / 1000, timezone.utc).date()): c
                  for c in self.candles}
        for event in history["events"]:
            if event["execution_open"] is not None:
                self.assertEqual(Decimal(event["execution_open"]), by_day[event["execute_on"]].open)
        # A flip decided at the last close has no execution price yet.
        self.assertEqual(history["as_of_close"], str(max(by_day)))

    def test_insufficient_history_fails_closed(self):
        with self.assertRaises(VisionDataError):
            signal_history(self.candles[:150], "BTCUSDT")

    def test_report_has_no_profit_figures(self):
        history = signal_history(self.candles, "BTCUSDT")
        text = str(history).lower()
        for word in ("pnl", "profit", "return", "equity"):
            self.assertNotIn(word, text)


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_sol_is_rejected(self):
        self.assertEqual(self.client.get("/api/trend-signals", params={"symbol": "SOLUSDT"}).status_code, 400)

    def test_upstream_failure_is_503(self):
        from services.binance_vision_data import VisionDataError as AppVisionDataError  # app import mode
        with patch("backend.main.fetch_perp_daily_candles", side_effect=AppVisionDataError("down")):
            response = self.client.get("/api/trend-signals", params={"symbol": "BTCUSDT"})
        self.assertEqual(response.status_code, 503)

    def test_success(self):
        candles = parse_perp_klines(rows(up_then_down(320, 200)), START + 600 * DAY)
        with patch("backend.main.fetch_perp_daily_candles", return_value=candles):
            response = self.client.get("/api/trend-signals", params={"symbol": "ETHUSDT"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["symbol"], "ETHUSDT")


if __name__ == "__main__":
    unittest.main()
