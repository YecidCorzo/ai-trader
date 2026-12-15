import unittest

from nexus.errors import DataQualityError
import json

from nexus.ingestion.base import ReadOnlyView, to_serializable
from nexus.ingestion.binance_spot import BinanceSpotCandleAdapter
from nexus.normalization.candles import (
    candles_sha256, from_binance_kline, quality_report, require_quality,
)

HOUR = 3_600_000
START = 1_700_000_000_000 - (1_700_000_000_000 % HOUR)


def kline(i, close=100.0, *, open_time=None, high=None, low=None):
    t = START + i * HOUR if open_time is None else open_time
    high = close + 1 if high is None else high
    low = close - 1 if low is None else low
    return [t, str(close), str(high), str(low), str(close), "10", t + HOUR - 1, "1000", 5, "4", "400", "0"]


def candles(rows):
    return [from_binance_kline(r, venue="binance", instrument_type="spot", symbol="BTCUSDT", interval="1h")
            for r in rows]


NOW = START + 1000 * HOUR


class QualityReportTests(unittest.TestCase):
    def test_clean_series(self):
        report = quality_report(candles([kline(i) for i in range(5)]), interval="1h", now_ms=NOW)
        self.assertTrue(report["ok"])
        self.assertEqual((report["rows"], report["coverage"], report["repaired"]), (5, 1.0, False))
        require_quality(report)

    def test_detects_duplicates_gaps_order_forming_and_bad_values(self):
        rows = [kline(0), kline(1), kline(1), kline(4), kline(3),
                kline(5, high=90.0), kline(6, close=float("nan"))]
        rows.append(kline(7, open_time=NOW - 10))
        report = quality_report(candles(rows), interval="1h", now_ms=NOW)
        self.assertFalse(report["ok"])
        self.assertEqual(report["duplicates"], 1)
        self.assertGreaterEqual(report["gaps"], 1)
        self.assertEqual(report["missing_candles"] >= 2, True)
        self.assertEqual(report["out_of_order"], 1)
        self.assertEqual(report["forming"], 1)
        self.assertGreaterEqual(report["invalid_values"], 2)
        self.assertEqual(report["misaligned"], 1)
        with self.assertRaises(DataQualityError):
            require_quality(report)

    def test_mixed_intervals_are_never_valid(self):
        series = candles([kline(i) for i in range(4)])
        odd = from_binance_kline(kline(4), venue="binance", instrument_type="spot", symbol="BTCUSDT",
                                 interval="4h")
        report = quality_report(series + [odd], interval="1h", now_ms=NOW)
        self.assertFalse(report["ok"])
        self.assertEqual(report["interval_mismatch"], 1)
        self.assertEqual(report["duplicates"] + report["gaps"] + report["invalid_values"], 0)
        self.assertTrue(any(i["issue"] == "intervalo distinto" and i["interval"] == "4h" for i in report["issues"]))
        with self.assertRaisesRegex(DataQualityError, "otro intervalo"):
            require_quality(report)
        self.assertEqual(quality_report(series, interval="1h", now_ms=NOW)["interval_mismatch"], 0)

    def test_empty_series_is_not_ok(self):
        report = quality_report([], interval="1h", now_ms=NOW)
        self.assertFalse(report["ok"])
        self.assertTrue(report["empty"])
        self.assertEqual((report["rows"], report["coverage"]), (0, 0.0))
        self.assertTrue(any("sin datos" in issue["issue"] for issue in report["issues"]))
        with self.assertRaisesRegex(DataQualityError, "vacía"):
            require_quality(report)

    def test_adapter_reports_an_empty_response_as_not_ok(self):
        class EmptyService(FakeMarketService):
            def get_candles(self, interval="5m", limit=100, closed_only=False):
                return []
        adapter = BinanceSpotCandleAdapter(service_factory=EmptyService, clock=lambda: NOW / 1000)
        result = adapter.fetch_closed_candles("BTCUSDT", "1h", 10)
        self.assertFalse(result["quality"]["ok"])
        self.assertTrue(result["quality"]["empty"])

    def test_malformed_rows_are_rejected_not_repaired(self):
        with self.assertRaises(DataQualityError):
            from_binance_kline(["x"], venue="binance", instrument_type="spot", symbol="BTCUSDT", interval="1h")
        with self.assertRaises(DataQualityError):
            from_binance_kline(kline(0), venue="binance", instrument_type="futures", symbol="BTCUSDT",
                               interval="1h")

    def test_content_hash_is_deterministic(self):
        a = candles([kline(i) for i in range(3)])
        self.assertEqual(candles_sha256(a), candles_sha256(candles([kline(i) for i in range(3)])))
        self.assertNotEqual(candles_sha256(a), candles_sha256(candles([kline(i, 101) for i in range(3)])))


class FakeMarketService:
    """Stands in for MarketService; also has dangerous-looking methods that must stay unreachable."""

    instances = []

    def __init__(self, symbol):
        self.symbol = symbol
        self.calls = []
        FakeMarketService.instances.append(self)

    def get_candles(self, interval="5m", limit=100, closed_only=False):
        self.calls.append(("get_candles", interval, limit, closed_only))
        return [kline(i) for i in range(limit)]

    def place_order(self, *args):  # pragma: no cover - must never be called
        self.calls.append(("place_order",))
        raise AssertionError("NEXUS llamó a un método de órdenes")


class ReadOnlyAdapterTests(unittest.TestCase):
    def setUp(self):
        FakeMarketService.instances = []
        self.adapter = BinanceSpotCandleAdapter(service_factory=FakeMarketService, clock=lambda: NOW / 1000)

    def test_reads_closed_candles_only_through_the_allow_list(self):
        result = self.adapter.fetch_closed_candles("btcusdt", "1h", 24)
        service = FakeMarketService.instances[-1]
        self.assertEqual(service.calls, [("get_candles", "1h", 24, True)])
        self.assertEqual(len(result["candles"]), 24)
        self.assertTrue(result["quality"]["ok"])
        self.assertEqual(result["candles"][0].instrument_type, "spot")
        self.assertEqual(len(result["content_sha256"]), 64)

    def test_validates_inputs(self):
        for args in (("DOGEUSDT", "1h", 10), ("BTCUSDT", "7m", 10), ("BTCUSDT", "1h", 0),
                     ("BTCUSDT", "1h", 10_000)):
            with self.subTest(args=args), self.assertRaises((ValueError, DataQualityError)):
                self.adapter.fetch_closed_candles(*args)

    def test_read_only_view_blocks_everything_else(self):
        view = ReadOnlyView(FakeMarketService("BTCUSDT"), frozenset({"get_candles"}))
        for name in ("place_order", "symbol", "calls", "__dict__"):
            with self.subTest(name=name), self.assertRaises(PermissionError):
                getattr(view, name)
        with self.assertRaises(PermissionError):
            view.anything = 1

    def test_adapter_keeps_no_service_and_returns_only_data(self):
        result = self.adapter.fetch_closed_candles("BTCUSDT", "1h", 3)
        service = FakeMarketService.instances[-1]
        for value in vars(self.adapter).values():
            self.assertIsNot(value, service)
            self.assertNotIsInstance(value, (FakeMarketService, ReadOnlyView))
        plain = to_serializable(result)
        self.assertEqual(json.loads(json.dumps(plain)), plain)
        self.assertEqual(plain["candles"][0]["symbol"], "BTCUSDT")

    def test_serializer_refuses_non_data_objects(self):
        for value in (FakeMarketService("BTCUSDT"), {"svc": ReadOnlyView(object(), frozenset({"get_candles"}))},
                      [len], object()):
            with self.subTest(value=type(value).__name__), self.assertRaises(TypeError):
                to_serializable(value)

    def test_read_only_view_refuses_dangerous_allow_lists(self):
        for allowed in ({"place_order"}, {"get_account"}, {"cancel_all"}, {"get_open_orders"}, {"post_trade"}):
            with self.subTest(allowed=allowed), self.assertRaises(PermissionError):
                ReadOnlyView(object(), frozenset(allowed))


if __name__ == "__main__":
    unittest.main()
