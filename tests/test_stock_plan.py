"""Stock data parsing, the beginner buy plan and its route (no network)."""
import math
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from backend.main import app
from backend.api import stock_routes
from backend.services import stock_market_service as sms
from backend.services.stock_market_service import (
    StockCandle, StockDataError, fetch_by_ticker_or_name, fetch_daily_stock_candles, normalize_ticker, parse_yahoo_chart,
)
from backend.services.stock_plan import StockPlanError, build_stock_plan

NOW = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)  # Friday, after US close


def candles_from(closes, spread=1.0):
    start = date(2025, 1, 1)
    return [StockCandle(start + timedelta(days=i), c, c + spread, c - spread, c)
            for i, c in enumerate(closes)]


def zigzag_trend(n=260, start=100.0, step=0.2):
    # Rising trend with alternating pullbacks so RSI stays moderate.
    return [start + step * i + (1.5 if i % 2 else -1.5) for i in range(n)]


def yahoo_payload(days, regular_start, regular_end, currency="SEK", offset=3600):
    stamps = [int(datetime(d.year, d.month, d.day, 8, 0, tzinfo=timezone.utc).timestamp()) for d in days]
    closes = [100.0 + i for i in range(len(days))]
    return {"chart": {"result": [{
        "meta": {"currency": currency, "symbol": "VOLV-B.ST", "longName": "AB Volvo",
                 "fullExchangeName": "Stockholm", "gmtoffset": offset,
                 "currentTradingPeriod": {"regular": {"start": regular_start, "end": regular_end}}},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": closes, "high": [c + 1 for c in closes],
                                  "low": [c - 1 for c in closes], "close": closes}]},
    }]}}


class Response:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code, self._payload, self.text = status_code, payload, text

    def json(self):
        return self._payload


class TickerTests(unittest.TestCase):
    def test_us_and_europe_are_accepted(self):
        self.assertEqual(normalize_ticker(" aapl ")[1], "US")
        self.assertEqual(normalize_ticker("VOLV-B.ST")[1:], ("EU", "Bolsa de Estocolmo"))
        self.assertEqual(normalize_ticker("SAP.DE")[1], "EU")

    def test_other_regions_and_bad_input_are_rejected(self):
        for raw in ("7203.T", "0700.HK", "", "AAPL;DROP", "../x", None):
            with self.assertRaises(StockDataError) as ctx:
                normalize_ticker(raw)
            self.assertEqual(ctx.exception.status_code, 400)


class YahooParsingTests(unittest.TestCase):
    def test_todays_candle_is_dropped_while_the_market_is_open(self):
        days = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]
        now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
        payload = yahoo_payload(days, int(now.timestamp()) - 3600, int(now.timestamp()) + 3600)
        data = parse_yahoo_chart(payload, now)
        self.assertTrue(data["market_open"])
        self.assertEqual(data["candles"][-1].day, date(2026, 12, 3))
        self.assertEqual(data["name"], "AB Volvo")

    def test_all_candles_kept_when_closed_and_gaps_skipped(self):
        days = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]
        payload = yahoo_payload(days, int(NOW.timestamp()) + 50000, int(NOW.timestamp()) + 80000)
        payload["chart"]["result"][0]["indicators"]["quote"][0]["close"][1] = None
        data = parse_yahoo_chart(payload, NOW)
        self.assertFalse(data["market_open"])
        self.assertEqual([c.day for c in data["candles"]], [date(2026, 12, 2), date(2026, 12, 4)])

    def test_london_pence_are_converted_to_pounds(self):
        days = [date(2026, 12, 2), date(2026, 12, 3)]
        payload = yahoo_payload(days, 0, 0, currency="GBp")
        data = parse_yahoo_chart(payload, NOW)
        self.assertEqual(data["currency"], "GBP")
        self.assertAlmostEqual(data["candles"][0].close, 1.0)
        self.assertAlmostEqual(data["candles"][1].high, 1.02)

    def test_non_us_europe_currency_is_rejected(self):
        payload = yahoo_payload([date(2026, 12, 2)], 0, 0, currency="JPY")
        with self.assertRaises(StockDataError):
            parse_yahoo_chart(payload, NOW)

    def test_us_falls_back_to_stooq_but_europe_fails_closed(self):
        csv_text = "Date,Open,High,Low,Close,Volume\n2026-12-03,10,11,9,10.5,100\n2026-12-04,10.5,12,10,11,100\n"

        def http_get(url, **kwargs):
            if "yahoo" in url:
                raise ConnectionError("down")
            self.assertEqual(kwargs["params"]["s"], "aapl.us")
            return Response(200, text=csv_text)

        data = fetch_daily_stock_candles("AAPL", http_get=http_get, now=NOW)
        self.assertEqual(data["source"], "Stooq")
        self.assertIsNone(data["market_open"])
        self.assertEqual(data["candles"][-1].close, 11.0)
        with self.assertRaises(StockDataError):
            fetch_daily_stock_candles("SAP.DE", http_get=http_get, now=NOW)

    def test_unknown_ticker_is_404_without_fallback(self):
        calls = []

        def http_get(url, **kwargs):
            calls.append(url)
            return Response(404)

        with self.assertRaises(StockDataError) as ctx:
            fetch_daily_stock_candles("ZZZZ", http_get=http_get, now=NOW)
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(len(calls), 1)


class NameSearchTests(unittest.TestCase):
    def make_get(self, quotes):
        calls = []
        chart = yahoo_payload([date(2026, 12, 3)], 0, 0, currency="USD")

        def http_get(url, **kwargs):
            calls.append((url, kwargs.get("params")))
            if url.endswith("/search"):
                return Response(200, {"quotes": quotes})
            if url.endswith("/COIN"):
                return Response(200, chart)
            return Response(404)
        return http_get, calls

    def test_company_name_is_resolved_to_its_ticker(self):
        http_get, calls = self.make_get([
            {"symbol": "COIN.MX", "quoteType": "EQUITY"},          # Mexico: not allowed, skipped
            {"symbol": "COINBASE-USD", "quoteType": "CRYPTOCURRENCY"},
            {"symbol": "COIN", "quoteType": "EQUITY", "longname": "Coinbase Global, Inc."},
        ])
        data = fetch_by_ticker_or_name("Coinbase", http_get=http_get, now=NOW)
        self.assertEqual(data["ticker"], "COIN")
        self.assertEqual(data["searched_for"], "Coinbase")
        self.assertTrue(calls[0][0].endswith("/COINBASE"))   # tried as a ticker first
        self.assertEqual(calls[1][1]["q"], "Coinbase")

    def test_names_with_spaces_skip_the_ticker_attempt(self):
        http_get, calls = self.make_get([{"symbol": "COIN", "quoteType": "EQUITY", "shortname": "Coinbase"}])
        data = fetch_by_ticker_or_name("Coinbase Global", http_get=http_get, now=NOW)
        self.assertEqual(data["ticker"], "COIN")
        self.assertTrue(calls[0][0].endswith("/search"))

    def test_real_ticker_does_not_search(self):
        http_get, calls = self.make_get([])
        data = fetch_by_ticker_or_name("coin", http_get=http_get, now=NOW)
        self.assertIsNone(data["searched_for"])
        self.assertEqual(len(calls), 1)

    def test_nothing_found_or_bad_text_fails_closed(self):
        http_get, _ = self.make_get([{"symbol": "7203.T", "quoteType": "EQUITY"}])
        with self.assertRaises(StockDataError) as ctx:
            fetch_by_ticker_or_name("Toyota", http_get=http_get, now=NOW)
        self.assertEqual(ctx.exception.status_code, 404)
        with self.assertRaises(StockDataError) as ctx:
            fetch_by_ticker_or_name("<script>", http_get=http_get, now=NOW)
        self.assertEqual(ctx.exception.status_code, 400)


class StockPlanTests(unittest.TestCase):
    def test_uptrend_with_normal_rsi_says_buy_with_a_sized_plan(self):
        result = build_stock_plan(candles_from(zigzag_trend()), capital=10000)
        self.assertEqual(result["decision"], "COMPRAR")
        self.assertEqual(result["indicators"]["votes"], 3)
        plan = result["plan"]
        self.assertLess(plan["stop"], plan["entry"])
        self.assertAlmostEqual(plan["target"] - plan["entry"], 2 * (plan["entry"] - plan["stop"]), delta=0.02)
        self.assertLessEqual(plan["max_loss"], 100.0 + 0.01)   # 1% of capital
        self.assertLessEqual(plan["cost"], 10000)
        self.assertGreater(plan["shares"], 0)
        self.assertEqual(result["validation"], "en_prueba")
        self.assertIsNone(result["contrarian_plan"])

    def test_downtrend_says_do_not_buy_and_has_no_plan(self):
        closes = list(reversed(zigzag_trend()))
        result = build_stock_plan(candles_from(closes), capital=10000)
        self.assertEqual(result["decision"], "NO COMPRAR")
        self.assertIsNone(result["plan"])
        self.assertIsNotNone(result["contrarian_plan"])

    def test_steep_rise_says_wait(self):
        closes = [100 + i * 0.1 for i in range(240)] + [124 + i * 2 for i in range(20)]
        result = build_stock_plan(candles_from(closes, spread=0.5), capital=10000)
        self.assertGreater(result["indicators"]["rsi14"], 75)
        self.assertEqual(result["decision"], "ESPERAR")
        self.assertIsNotNone(result["contrarian_plan"])   # "Yo compraría igual" is offered

    def test_small_capital_is_limited_by_cash(self):
        result = build_stock_plan(candles_from(zigzag_trend()), capital=200)
        plan = result["plan"]
        self.assertLessEqual(plan["cost"] * 1.001, 200 + 0.01)
        self.assertIn(plan["limited_by"], ("capital", "riesgo"))

    def test_too_little_capital_says_how_much_is_needed(self):
        result = build_stock_plan(candles_from(list(reversed(zigzag_trend()))), capital=10)
        plan = result["contrarian_plan"]
        self.assertEqual(plan["shares"], 0)
        self.assertIn("Necesitarías", plan["explanation"])
        bigger = build_stock_plan(candles_from(list(reversed(zigzag_trend()))), capital=plan["min_capital_one_share"])
        self.assertGreaterEqual(bigger["contrarian_plan"]["shares"], 1)

    def test_invalid_inputs_fail_closed(self):
        good = candles_from(zigzag_trend())
        with self.assertRaises(StockPlanError):
            build_stock_plan(good[:150], capital=1000)
        for kwargs in ({"capital": 0}, {"capital": math.nan}, {"capital": 1000, "risk": 0.05}):
            with self.assertRaises(StockPlanError):
                build_stock_plan(good, **kwargs)


class StockRouteTests(unittest.TestCase):
    def setUp(self):
        stock_routes._cache.clear()
        self.client = TestClient(app)

    def test_route_returns_a_paper_only_ticket(self):
        data = {"ticker": "AAPL", "name": "Apple Inc.", "region": "US", "exchange": "EE. UU.",
                "exchange_name": "NasdaqGS", "currency": "USD", "market_open": False,
                "candles": candles_from(zigzag_trend()), "source": "Yahoo Finance"}
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name", return_value=data) as fetch:
            body = self.client.get("/api/stocks/plan", params={"ticker": "aapl", "capital": 5000}).json()
            self.client.get("/api/stocks/plan", params={"ticker": "AAPL"})
        self.assertEqual(fetch.call_count, 1)  # cached
        self.assertEqual(body["decision"], "COMPRAR")
        self.assertEqual(body["mode"], "paper")
        self.assertFalse(body["live_trading_authorized"])
        self.assertEqual(body["currency"], "USD")

    def test_route_maps_errors(self):
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name",
                               side_effect=StockDataError("Solo EE. UU. y Europa", 400)):
            response = self.client.get("/api/stocks/plan", params={"ticker": "7203.T"})
        self.assertEqual(response.status_code, 400)
        response = self.client.get("/api/stocks/plan", params={"ticker": "AAPL", "risk_percent": 3})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
