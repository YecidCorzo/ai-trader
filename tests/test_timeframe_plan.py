"""Timeframes from 5 minutes to 1 week, SOL, and crypto SHORT tickets (no network)."""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import stock_routes
from backend.main import app
from backend.services import timeframe_plan as tp
from backend.services.stock_market_service import StockCandle, StockDataError
from backend.services.stock_plan import build_stock_plan

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def wave_closes(n=300, up=True):
    step = 0.2 if up else -0.2
    return [200 + step * i + (1.5 if i % 2 else -1.5) for i in range(n)]


def candles(closes, start=datetime(2026, 11, 1), minutes=15):
    return [StockCandle(start + timedelta(minutes=minutes * i), c, c + 1, c - 1, c) for i, c in enumerate(closes)]


def kline_rows(closes, start_ms=1_764_000_000_000, step_ms=900_000):
    return [[start_ms + i * step_ms, str(c), str(c + 1), str(c - 1), str(c), "10", start_ms + (i + 1) * step_ms - 1]
            for i, c in enumerate(closes)]


class Response:
    def __init__(self, status_code, payload=None):
        self.status_code, self._payload = status_code, payload

    def json(self):
        return self._payload


def intraday_payload(stamps, closes, granularity="15m", offset=-18000):
    return {"chart": {"result": [{
        "meta": {"currency": "USD", "gmtoffset": offset, "dataGranularity": granularity,
                 "currentTradingPeriod": {"regular": {"start": 0, "end": 0}}},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": closes, "high": [c + 1 for c in closes],
                                  "low": [c - 1 for c in closes], "close": closes}]},
    }]}}


class TimeframeTests(unittest.TestCase):
    def test_timeframes_and_trading_styles(self):
        self.assertEqual(tp.get_timeframe("15M").binance, "15m")
        self.assertIn("Scalping", tp.get_timeframe("5m").style)
        self.assertEqual(tp.get_timeframe("1w").label, "1S")
        with self.assertRaises(StockDataError) as ctx:
            tp.get_timeframe("2h")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_binance_candles_drop_the_forming_one_and_allow_sol_only_from_the_list(self):
        rows = kline_rows([100, 101, 102])
        now_ms = rows[1][6] + 1          # the third candle is still forming
        got = tp.binance_candles("SOLUSDT", tp.get_timeframe("15m"), klines=lambda *a: rows, now_ms=now_ms)
        self.assertEqual([c.close for c in got], [100.0, 101.0])
        self.assertIsInstance(got[0].day, datetime)
        with self.assertRaises(StockDataError):
            tp.binance_candles("DOGEUSDT", tp.get_timeframe("15m"), klines=lambda *a: rows)

    def test_intraday_parsing_checks_the_interval_and_drops_the_forming_candle(self):
        base = int(datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc).timestamp())
        stamps = [base + 900 * i for i in range(3)]
        now = datetime.fromtimestamp(stamps[2] + 300, timezone.utc)
        got = tp.parse_intraday(intraday_payload(stamps, [1.0, 2.0, 3.0]), "15m", 15, now)
        self.assertEqual([c.close for c in got], [1.0, 2.0])
        self.assertEqual(got[0].day, datetime(2026, 12, 4, 10, 0))  # exchange local time (UTC-5)
        with self.assertRaises(StockDataError):
            tp.parse_intraday(intraday_payload(stamps, [1.0, 2.0, 3.0], granularity="1d"), "15m", 15, now)

    def test_four_hour_and_weekly_candles_are_merged(self):
        hourly = [StockCandle(datetime(2026, 12, 4, 9 + i), 10 + i, 11 + i, 9 + i, 10.5 + i) for i in range(7)]
        merged = tp.merge_candles(hourly, key=lambda c: (c.day.date(), c.day.hour // 4))
        self.assertEqual(len(merged), 2)          # 9-11 h and 12-15 h
        self.assertEqual(merged[1].open, 13)
        self.assertEqual(merged[1].high, 17)
        self.assertEqual(merged[1].close, 16.5)

        days = [date(2026, 11, 2) + timedelta(days=i) for i in range(14)]

        def http_get(url, params=None, **kwargs):
            self.assertEqual(params["interval"], "1d")
            stamps = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d in days]
            return Response(200, intraday_payload(stamps, [float(i) for i in range(14)], granularity="1d", offset=0))

        weekly = tp.yahoo_candles("AAPL", tp.get_timeframe("1w"), http_get=http_get, now=NOW)
        self.assertEqual(len(weekly), 2)
        self.assertEqual((weekly[0].open, weekly[0].close), (0.0, 6.0))


class FormingAndCurrencyTests(unittest.TestCase):
    def test_london_intraday_prices_are_converted_to_pounds(self):
        base = int(datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc).timestamp())
        payload = intraday_payload([base, base + 900], [2500.0, 2510.0], offset=0)
        payload["chart"]["result"][0]["meta"]["currency"] = "GBp"
        got = tp.parse_intraday(payload, "15m", 15, NOW)
        self.assertEqual([c.close for c in got], [25.0, 25.1])

    def test_todays_4h_block_and_the_current_week_are_dropped(self):
        # 60m bars of yesterday and today (Friday 2026-12-04 UTC, market open).
        now = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
        stamps = [int(datetime(2026, 12, 3, 9 + i, tzinfo=timezone.utc).timestamp()) for i in range(7)] + \
                 [int(datetime(2026, 12, 4, 9 + i, tzinfo=timezone.utc).timestamp()) for i in range(5)]

        def hourly(url, params=None, **kwargs):
            return Response(200, intraday_payload(stamps, [float(i) for i in range(12)], granularity="60m", offset=0))

        four = tp.yahoo_candles("AAPL", tp.get_timeframe("4h"), http_get=hourly, now=now)
        # Today's 12-15 h block is still forming and is dropped; finished blocks are kept.
        self.assertFalse(any(c.day == datetime(2026, 12, 4, 12) for c in four))
        self.assertEqual(four[-1].day, datetime(2026, 12, 4, 9))

        days = [date(2026, 11, 23) + timedelta(days=i) for i in range(12)]   # ends Friday 2026-12-04

        def daily(url, params=None, **kwargs):
            st = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d in days]
            return Response(200, intraday_payload(st, [float(i) for i in range(12)], granularity="1d", offset=0))

        weekly = tp.yahoo_candles("AAPL", tp.get_timeframe("1w"), http_get=daily, now=now)
        self.assertEqual(len(weekly), 1)          # only the finished week of 23-29 November


class CryptoShortTests(unittest.TestCase):
    def test_downtrend_crypto_is_a_short_with_stop_above_and_fractional_units(self):
        result = build_stock_plan(candles(wave_closes(up=False)), capital=1000, allow_short=True, fractional=True,
                                  unit_names=("moneda", "monedas"), bar_label="velas de 15 minutos")
        self.assertEqual(result["decision"], "SHORT")
        plan = result["plan"]
        self.assertEqual(plan["direction"], "SHORT")
        self.assertGreater(plan["stop"], plan["entry"])
        self.assertLess(plan["target"], plan["entry"])
        self.assertLessEqual(plan["max_loss"], 10.01)
        self.assertIn("velas de 15 minutos", result["reasons"][0])
        self.assertEqual(result["contrarian_plan"]["direction"], "LONG")   # "Yo compraría igual"

    def test_uptrend_crypto_is_long_and_stocks_never_short(self):
        up = build_stock_plan(candles(wave_closes()), capital=1000, allow_short=True, fractional=True)
        self.assertEqual(up["decision"], "LONG")
        self.assertIsNone(up["contrarian_plan"])
        stock = build_stock_plan(candles(wave_closes(up=False)), capital=10000)
        self.assertEqual(stock["decision"], "NO COMPRAR")


class ValidatedDirectionTests(unittest.TestCase):
    def test_forced_short_gets_a_two_atr_stop_and_three_targets(self):
        # Uptrend candles, but the validated strategy says SHORT: the direction is kept, the stop is near.
        result = build_stock_plan(candles(wave_closes()), capital=1000, allow_short=True, fractional=True,
                                  force_direction="SHORT")
        plan = result["plan"]
        self.assertEqual(result["decision"], "SHORT")
        self.assertEqual(plan["direction"], "SHORT")
        self.assertLess(plan["stop"] - plan["entry"], 0.1 * plan["entry"])   # a real stop, not 50% away
        self.assertGreater(plan["target"], 0)
        self.assertIn("validada", result["headline"])
        with self.assertRaises(Exception):
            build_stock_plan(candles(wave_closes()), capital=1000, force_direction="SHORT")   # stocks: never

    def test_route_accepts_direction_only_for_btc_eth_daily(self):
        client = TestClient(app)
        stock_routes._tf_cache.clear()
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=1440)):
            ok = client.get("/api/plan", params={"symbol": "BTCUSDT", "tf": "1d", "direction": "SHORT"})
            bad_tf = client.get("/api/plan", params={"symbol": "BTCUSDT", "tf": "1h", "direction": "SHORT"})
            bad_symbol = client.get("/api/plan", params={"symbol": "SOLUSDT", "tf": "1d", "direction": "LONG"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["decision"], "SHORT")
        self.assertIn("validada", ok.json()["validation_text"])
        self.assertEqual(bad_tf.status_code, 400)
        self.assertEqual(bad_symbol.status_code, 400)


class PlanRouteTests(unittest.TestCase):
    def setUp(self):
        stock_routes._tf_cache.clear()
        stock_routes._cache.clear()
        self.client = TestClient(app)

    def test_crypto_timeframe_ticket(self):
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(up=False))) as fetch:
            body = self.client.get("/api/plan", params={"symbol": "solusdt", "tf": "15m", "capital": 1000}).json()
            self.client.get("/api/plan", params={"symbol": "SOLUSDT", "tf": "15m"})
        self.assertEqual(fetch.call_count, 1)                       # cached per symbol and timeframe
        self.assertEqual(body["ticker"], "SOLUSDT")
        self.assertEqual(body["decision"], "SHORT")
        self.assertEqual(body["tf_label"], "15m")
        self.assertIn("Day trading", body["tf_style"])
        self.assertEqual(len(body["structure"]["candles"]), 126)
        self.assertIn("en prueba", body["validation_text"].lower())
        self.assertFalse(body["live_trading_authorized"])

    def test_stock_timeframe_uses_resolved_ticker(self):
        daily = {"ticker": "COIN", "name": "Coinbase", "region": "US", "exchange": "EE. UU.", "exchange_name": "Nasdaq",
                 "currency": "USD", "market_open": False, "candles": candles(wave_closes(), minutes=1440),
                 "source": "Yahoo Finance", "searched_for": "Coinbase"}
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name", return_value=daily), \
                mock.patch.object(stock_routes, "yahoo_candles", return_value=candles(wave_closes())) as intraday:
            body = self.client.get("/api/plan", params={"symbol": "Coinbase", "tf": "1h", "capital": 20000}).json()
        self.assertEqual(intraday.call_args[0][0], "COIN")
        self.assertEqual(body["decision"], "COMPRAR")
        self.assertTrue(any("Coinbase" in n for n in body["notes"]))

    def test_bad_timeframe_is_rejected(self):
        self.assertEqual(self.client.get("/api/plan", params={"symbol": "BTCUSDT", "tf": "2h"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
