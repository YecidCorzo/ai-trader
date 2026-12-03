from datetime import datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.services.binance_vision_data import VisionDataError
from backend.services.trend_long_short import trend_signal
from backend.services.trend_signal_history import (
    KLINES_URL, exit_level, fetch_perp_daily_candles, parse_perp_klines, signal_history,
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
        # These synthetic dates (2023-2025) fall before the v1 hold-out end, so
        # history tests run as if the hold-out had been evaluated.
        patcher = patch("backend.services.trend_signal_history.HOLDOUT_EVALUATED", True)
        patcher.start()
        self.addCleanup(patcher.stop)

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


class HoldoutHidingTests(unittest.TestCase):
    def test_holdout_is_marked_evaluated_after_the_single_run(self):
        from backend.services import trend_signal_history
        self.assertTrue(trend_signal_history.HOLDOUT_EVALUATED)

    def test_holdout_events_are_hidden_but_forward_events_shown(self):
        # 520 synthetic days ending after the hold-out (2026-11-27).
        start = (1_798_416_000_000 // DAY - 470) * DAY  # ~2026-12-28 minus 470 days
        candles = parse_perp_klines(rows(up_then_down(320, 200), start=start), start + 600 * DAY)
        with patch("backend.services.trend_signal_history.HOLDOUT_EVALUATED", True):
            full = signal_history(candles, "BTCUSDT")
        with patch("backend.services.trend_signal_history.HOLDOUT_EVALUATED", False):
            hidden = signal_history(candles, "BTCUSDT")
        self.assertFalse(hidden["holdout_evaluated"])
        self.assertIsNone(hidden["first_decision"])
        self.assertTrue(all(e["execute_on"] > "2026-11-27" for e in hidden["events"]))
        self.assertEqual(hidden["hidden_holdout_events"],
                         len(full["events"]) - len(hidden["events"]))
        self.assertGreater(hidden["hidden_holdout_events"], 0)
        self.assertEqual(hidden["current"]["direction"], full["current"]["direction"])
        if full["current"]["since_execute_on"] <= "2026-11-27":
            self.assertIn("oculto", hidden["current"]["since_execute_on"])


class NewEntryFlagTests(unittest.TestCase):
    def test_flag_is_true_only_when_the_last_close_changed_direction(self):
        candles = parse_perp_klines(rows(up_then_down(320, 200)), START + 600 * DAY)
        with patch("backend.services.trend_signal_history.HOLDOUT_EVALUATED", True):
            full = signal_history(candles, "BTCUSDT")
            self.assertFalse(full["current"]["new_entry_today"])
            last_flip = full["events"][-1]["decided_at_close_of"]
            cut = next(i for i, c in enumerate(candles)
                       if str(datetime.fromtimestamp(c.open_time / 1000, timezone.utc).date()) == last_flip)
            on_flip_day = signal_history(candles[:cut + 1], "BTCUSDT")
        self.assertTrue(on_flip_day["current"]["new_entry_today"])
        self.assertEqual(on_flip_day["events"][-1]["execution_open"], None)


class ChartIndicatorTests(unittest.TestCase):
    def test_smas_match_the_rule_and_align_with_candles(self):
        candles = parse_perp_klines(rows(up_then_down(320, 200)), START + 600 * DAY)
        with patch("backend.services.trend_signal_history.HOLDOUT_EVALUATED", True):
            history = signal_history(candles, "BTCUSDT")
        indicators = history["indicators"]
        times = [c["time"] for c in history["candles"]]
        closes = [float(c.close) for c in candles]
        for lookback in (50, 100, 200):
            line = indicators[f"sma{lookback}"]
            self.assertEqual([p["time"] for p in line["points"]], times)
            expected = round(sum(closes[-lookback:]) / lookback, 2)
            self.assertAlmostEqual(line["points"][-1]["value"], expected, places=2)
            self.assertEqual(line["vote"], "LONG" if closes[-1] > line["points"][-1]["value"] else "SHORT")
        votes = [indicators[f"sma{l}"]["vote"] for l in (50, 100, 200)]
        majority = "LONG" if votes.count("LONG") >= 2 else "SHORT"
        self.assertEqual(majority, history["current"]["direction"])
        rsi = indicators["rsi14"]["points"]
        self.assertEqual(rsi[-1]["time"], times[-1])
        self.assertTrue(all(0 <= p["value"] <= 100 for p in rsi))


class ExitLevelTests(unittest.TestCase):
    def test_exit_level_is_the_exact_flip_point_for_the_next_close(self):
        for closes_float in (up_then_down(320, 100), up_then_down(320, 200)):
            closes = [Decimal(str(c)) for c in closes_float]
            direction = trend_signal(closes, len(closes) - 1).direction
            level = exit_level(closes, direction)
            step = level * Decimal("0.000001")
            beyond = level - step if direction > 0 else level + step
            inside = level + step if direction > 0 else level - step
            self.assertEqual(trend_signal(closes + [beyond], len(closes)).direction, -direction)
            self.assertEqual(trend_signal(closes + [inside], len(closes)).direction, direction)

    def test_history_reports_entry_and_exit(self):
        candles = parse_perp_klines(rows(up_then_down(320, 200)), START + 600 * DAY)
        with patch("backend.services.trend_signal_history.HOLDOUT_EVALUATED", True):
            history = signal_history(candles, "BTCUSDT")
        self.assertEqual(history["current"]["entry_price"], history["events"][-1]["execution_open"])
        self.assertIn(f"{Decimal(history['current']['exit_level']):.2f}", history["current"]["exit_rule"])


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
        with patch("backend.main.fetch_perp_daily_candles", return_value=candles), \
                patch("backend.main.fetch_funding_rate", return_value=None):
            response = self.client.get("/api/trend-signals", params={"symbol": "ETHUSDT"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["symbol"], "ETHUSDT")


if __name__ == "__main__":
    unittest.main()
