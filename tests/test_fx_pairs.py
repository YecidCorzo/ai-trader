"""EUR/SEK and SEK/EUR currency tickets: parsing, sizing and the route (no network)."""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import stock_routes
from backend.main import app
from backend.services.stock_market_service import (
    StockCandle, StockDataError, fetch_by_ticker_or_name, fetch_daily_stock_candles, fx_pair, normalize_ticker,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


class Response:
    def __init__(self, status_code, payload=None):
        self.status_code, self._payload = status_code, payload

    def json(self):
        return self._payload


def fx_payload(currency="SEK", n=5, base=11.0):
    days = [date(2026, 12, 14) + timedelta(days=i) for i in range(n)]
    stamps = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d in days]
    closes = [base + 0.01 * i for i in range(n)]
    return {"chart": {"result": [{
        "meta": {"currency": currency, "symbol": "EURSEK=X", "shortName": "EUR/SEK", "gmtoffset": 0,
                 "fullExchangeName": "CCY", "currentTradingPeriod": {"regular": {"start": 0, "end": 0}}},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": closes, "high": [c + 0.02 for c in closes],
                                  "low": [c - 0.02 for c in closes], "close": closes}]},
    }]}}


def wave(n=300, start=11.0, step=0.002):
    return [StockCandle(date(2025, 1, 1) + timedelta(days=i), *(4 * [start + step * i + (0.01 if i % 2 else -0.01)]))
            for i in range(n)]


class FxInputTests(unittest.TestCase):
    def test_both_directions_are_recognised_in_many_spellings(self):
        # Pair notation (price of the first currency in the second) and conversions ("SEK to EUR" buys euros).
        for raw in ("EURSEK", "eur/sek", "EUR-SEK", "EUR SEK", "sek to eur", "SEK a EUR", "SEK → EUR", "EURSEK=X"):
            self.assertEqual(fx_pair(raw), "EURSEK=X", raw)
        for raw in ("SEKEUR", "sek/eur", "EUR to SEK", "eur a sek", "SEKEUR=X"):
            self.assertEqual(fx_pair(raw), "SEKEUR=X", raw)
        self.assertEqual(normalize_ticker("SEK/EUR"), ("SEKEUR=X", "FX", "Divisas (Yahoo Finance)"))

    def test_other_pairs_and_stocks_are_not_currency_pairs(self):
        for raw in ("EURUSD", "USDSEK=X", "AAPL", "VOLV-B.ST", "", None):
            self.assertIsNone(fx_pair(raw))
        with self.assertRaises(StockDataError):
            normalize_ticker("EURUSD=X")
        self.assertEqual(normalize_ticker("AAPL")[1], "US")


class FxFetchTests(unittest.TestCase):
    def test_fetch_uses_the_yahoo_fx_ticker_and_a_friendly_name(self):
        http_get = mock.Mock(return_value=Response(200, fx_payload()))
        data = fetch_by_ticker_or_name("sek to eur", http_get=http_get, now=NOW)
        self.assertIn("EURSEK=X", http_get.call_args[0][0])
        self.assertEqual(data["ticker"], "EURSEK=X")
        self.assertEqual(data["region"], "FX")
        self.assertEqual(data["currency"], "SEK")
        self.assertIn("Comprar euros", data["name"])

    def test_unexpected_quote_currency_fails_closed(self):
        http_get = mock.Mock(return_value=Response(200, fx_payload(currency="USD")))
        with self.assertRaises(StockDataError):
            fetch_daily_stock_candles("SEKEUR=X", http_get=http_get, now=NOW)

    def test_yahoo_failure_does_not_fall_back_to_stooq(self):
        http_get = mock.Mock(return_value=Response(500))
        with self.assertRaises(StockDataError):
            fetch_daily_stock_candles("EURSEK", http_get=http_get, now=NOW)
        self.assertEqual(http_get.call_count, 1)


class FxRouteTests(unittest.TestCase):
    def setUp(self):
        stock_routes._tf_cache.clear()
        stock_routes._cache.clear()
        self.client = TestClient(app)

    def _daily(self, ticker, currency):
        return {"ticker": ticker, "name": "par", "region": "FX", "exchange": "Divisas (Yahoo Finance)",
                "exchange_name": "CCY", "currency": currency, "market_open": True, "candles": wave(),
                "source": "Yahoo Finance", "searched_for": None}

    def test_eur_to_sek_ticket_is_long_only_and_sized_in_whole_euros(self):
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name", return_value=self._daily("EURSEK=X", "SEK")):
            response = self.client.get("/api/plan", params={"symbol": "EUR/SEK", "tf": "1d", "capital": 10000})
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body["market"], "fx")
        self.assertEqual(body["currency"], "SEK")
        self.assertIn(body["decision"], ("COMPRAR", "ESPERAR", "NO COMPRAR"))
        self.assertIn("divisas", body["validation_text"])
        self.assertTrue(any("comprar euros (EUR) pagando con SEK" in n for n in body["notes"]))
        if body.get("plan"):
            self.assertIn("euros", body["plan"]["explanation"])
        self.assertFalse(body["live_trading_authorized"])

    def test_sek_to_eur_never_shorts(self):
        falling = [StockCandle(c.day, *(4 * [0.12 - (c.close - 11.0) / 100])) for c in wave()]
        daily = dict(self._daily("SEKEUR=X", "EUR"), candles=falling)
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name", return_value=daily):
            body = self.client.get("/api/plan", params={"symbol": "SEKEUR=X", "tf": "1d", "capital": 1000}).json()
        self.assertNotEqual(body["decision"], "SHORT")
        self.assertTrue(any("coronas (SEK) pagando con EUR" in n for n in body["notes"]))

    def test_sek_to_eur_prices_keep_enough_decimals(self):
        # SEK/EUR is about 0,087: two decimals would make entry, stop and target all "0,09".
        small = [StockCandle(c.day, *(4 * [c.close / 130])) for c in wave()]
        daily = dict(self._daily("SEKEUR=X", "EUR"), candles=small)
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name", return_value=daily):
            body = self.client.get("/api/plan", params={"symbol": "SEKEUR=X", "tf": "1d", "capital": 1000}).json()
        plan, ind = body["plan"] or body["contrarian_plan"], body["indicators"]
        self.assertGreater(ind["atr14"], 0)
        self.assertLess(plan["stop"], plan["entry"])
        self.assertGreater(plan["target"], plan["entry"])
        self.assertAlmostEqual(ind["last_close"], small[-1].close, places=6)
        self.assertNotIn("0,09. Si baja a 0,09", plan["explanation"])

    def test_eur_to_sek_prices_have_four_decimals(self):
        with mock.patch.object(stock_routes, "fetch_by_ticker_or_name", return_value=self._daily("EURSEK=X", "SEK")):
            body = self.client.get("/api/plan", params={"symbol": "EURSEK=X", "tf": "1d", "capital": 10000}).json()
        self.assertAlmostEqual(body["indicators"]["last_close"], wave()[-1].close, places=4)

    def test_validated_direction_is_still_only_for_btc_and_eth(self):
        response = self.client.get("/api/plan", params={"symbol": "EURSEK=X", "tf": "1d", "direction": "LONG"})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
