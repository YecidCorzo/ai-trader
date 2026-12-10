"""Past crises, today's fall, cycle phase and headlines (no network)."""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import stock_routes
from backend.main import app
from backend.services import market_history as mh

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def series(values, start=date(2020, 1, 6), step_days=7):
    return [(start + timedelta(days=step_days * i), float(v)) for i, v in enumerate(values)]


def served(points, params):
    """What Yahoo would send for a daily request: each point held until the next one, every
    calendar day, limited to the requested period1/period2 window."""
    start = datetime.fromtimestamp(params["period1"], timezone.utc).date()
    end = datetime.fromtimestamp(params["period2"], timezone.utc).date()
    daily = []
    for (day, value), nxt in zip(points, points[1:] + [(points[-1][0] + timedelta(days=1), None)]):
        d = day
        while d < nxt[0]:
            if start <= d < end:
                daily.append((d, value))
            d += timedelta(days=1)
    return daily


def week_of(iso):
    return date.fromisoformat(iso).isocalendar()[:2]


def chart(points):
    stamps = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d, _ in points]
    closes = [v for _, v in points]
    return {"chart": {"result": [{
        "meta": {"currency": "USD", "symbol": "X", "longName": "Coinbase Global, Inc.", "gmtoffset": 0,
                 "currentTradingPeriod": {"regular": {"start": 0, "end": 0}}},
        "timestamp": stamps,
        "indicators": {"quote": [{"open": closes, "high": closes, "low": closes, "close": closes}]},
    }]}}


def crash_around(peak: date, depth=0.5, years_before=2, years_after=6):
    """Weekly series rising to ``peak``, falling by ``depth`` over 30 weeks, then recovering."""
    start = peak - timedelta(weeks=52 * years_before)
    points, day, i = [], start, 0
    while day <= peak + timedelta(weeks=52 * years_after):
        weeks = (day - peak).days / 7
        if weeks <= 0:
            value = 100 + weeks * 0.2
        elif weeks <= 30:
            value = 100 * (1 - depth * weeks / 30)
        else:
            value = min(100 * (1 - depth) + (weeks - 30) * 1.0, 130)
        points.append((day, value))
        day += timedelta(weeks=1)
        i += 1
    return points


class Response:
    def __init__(self, status_code, payload=None):
        self.status_code, self._payload = status_code, payload

    def json(self):
        return self._payload


class PureAnalysisTests(unittest.TestCase):
    def test_episode_stats(self):
        s = series([100, 80, 50, 60, 100, 110])
        stats = mh.episode_stats(s, 0)
        self.assertEqual(stats["max_drawdown_pct"], -50.0)
        self.assertEqual(stats["weeks_to_bottom"], 2)
        self.assertEqual(stats["weeks_to_recover"], 4)
        self.assertIsNone(stats["rebound_26w_pct"])
        self.assertEqual([p["pct"] for p in stats["path"]], [0.0, -20.0, -50.0, -40.0, 0.0, 10.0])

    def test_rebound_after_bottom(self):
        s = series([100, 50] + [50 + i * 0.5 for i in range(1, 60)])
        stats = mh.episode_stats(s, 0)
        self.assertEqual(stats["rebound_26w_pct"], 26.0)   # 63 / 50
        self.assertIsNone(stats["weeks_to_recover"])

    def test_find_peak_near_uses_the_real_peak(self):
        s = series([10, 20, 30, 25, 5], start=date(2007, 9, 3))
        self.assertEqual(mh.find_peak_near(s, date(2007, 9, 10)), 2)
        self.assertIsNone(mh.find_peak_near(s, date(1990, 1, 1)))

    def test_current_and_earlier_falls(self):
        s = series([100, 40, 30, 120, 150, 90, 60])
        current = mh.current_fall(s)
        self.assertEqual(current["drawdown_pct"], -60.0)
        self.assertEqual(current["weeks_since_peak"], 2)
        self.assertEqual(mh.worst_earlier_fall(s, current["peak_index"]), 0)
        self.assertIsNone(mh.worst_earlier_fall(series([100, 90, 95, 120, 60]), 3))

    def test_cycle_phases(self):
        down = [300 - i for i in range(260)]
        self.assertEqual(mh.cycle_phase(down)["phase"], "Caída")
        base = down + [down[-1] + (i % 2) for i in range(30)]
        floor = mh.cycle_phase(base)
        self.assertEqual(floor["phase"], "Posible suelo")
        self.assertIn("media de 50 días", floor["next_step"])
        recovering = base + [base[-1] + i for i in range(1, 25)]
        self.assertEqual(mh.cycle_phase(recovering)["phase"], "Recuperación")
        self.assertEqual(mh.cycle_phase([100 + i for i in range(260)])["phase"], "Alcista")
        with self.assertRaises(ValueError):
            mh.cycle_phase([1.0] * 100)


class OwnFallWindowTests(unittest.TestCase):
    def test_earlier_fall_stops_at_todays_peak(self):
        # Earlier fall 100 -> 65, recovery to 150 (today's peak), now 50: the earlier bottom must stay 65.
        values = [100, 80, 65, 90, 120, 150, 100, 50]
        http_points = series(values, start=date(2024, 1, 1))
        responses = {"OLD": http_points}

        def http_get(url, params=None, **kwargs):
            if url.endswith("/search"):
                return Response(200, {"news": []})
            symbol = url.rsplit("/", 1)[1]
            if symbol == "OLD":
                return Response(200, chart(served(responses["OLD"], params)))
            return Response(404)

        result = mh.compare_history("OLD", http_get=http_get, now=NOW)
        own = next(e for e in result["episodes"] if e["id"] == "propia")
        self.assertEqual(own["max_drawdown_pct"], -35.0)
        self.assertEqual(week_of(own["bottom_date"]), http_points[2][0].isocalendar()[:2])
        self.assertEqual(own["weeks_to_recover"], 4)


class GranularityTests(unittest.TestCase):
    def test_quarterly_answers_are_refused_instead_of_drawn(self):
        quarterly = [(date(2007, 1, 1) + timedelta(days=91 * i), 100.0 - i) for i in range(30)]
        self.assertFalse(mh.is_daily(quarterly))
        self.assertFalse(mh.is_daily(quarterly[:3], "3mo"))
        self.assertTrue(mh.is_daily([(date(2026, 1, 5) + timedelta(days=i), 1.0) for i in range(10)], "1d"))

        def http_get(url, params=None, **kwargs):
            return Response(200, chart(quarterly))

        with self.assertRaises(mh.StockDataError):
            mh.fetch_weekly_closes("^GSPC", http_get=http_get, now=NOW, start=date(2007, 1, 1))

    def test_each_crisis_is_requested_with_its_own_daily_window(self):
        http_get, calls = CompareHistoryTests().make_get()
        mh.compare_history("COIN", http_get=http_get, now=NOW)
        windows = [p for url, p in calls if url.endswith("/%5EGSPC") or url.endswith("/^GSPC")]
        self.assertEqual(len(windows), 3)                     # 2008, Covid and 2022, one window each
        self.assertTrue(all(p["interval"] == "1d" and "range" not in p for p in windows))
        start_2008 = datetime.fromtimestamp(min(p["period1"] for p in windows), timezone.utc).date()
        self.assertEqual(start_2008, date(2007, 10, 9) - timedelta(weeks=26))


class WeeklyResampleTests(unittest.TestCase):
    def test_daily_prices_sent_for_a_weekly_request_are_resampled(self):
        # Yahoo answered with daily prices: peak on 2026-05-11, today 2026-12-04 (about 29 weeks).
        days = [date(2026, 5, 4) + timedelta(days=i) for i in range(215) if (date(2026, 5, 4) + timedelta(days=i)).weekday() < 5]
        closes = [100.0 + i if day <= date(2026, 5, 11) else 131.76 - (day - date(2026, 5, 11)).days * 0.4
                  for i, day in enumerate(days)]

        def http_get(url, params=None, **kwargs):
            if url.endswith("/search"):
                return Response(200, {"news": []})
            if url.rsplit("/", 1)[1] == "CRCL":
                return Response(200, chart([p for p in zip(days, closes)
                                            if served([p], params)]))
            return Response(404)

        result = mh.compare_history("CRCL", http_get=http_get, now=NOW)
        peak_day = date.fromisoformat(result["current"]["peak_date"])
        self.assertEqual(peak_day.isocalendar()[:2], date(2026, 5, 11).isocalendar()[:2])  # weekly close of that week
        self.assertIn(result["current"]["weeks_since_peak"], (29, 30))
        dates = [p["date"] for p in result["price_history"]]
        self.assertEqual(len(dates), len({date.fromisoformat(d).isocalendar()[:2] for d in dates}))
        self.assertEqual(dates[-1], days[-1].isoformat())


class CompareHistoryTests(unittest.TestCase):
    def make_get(self, fail=()):
        data = {
            "^IXIC": crash_around(date(2000, 3, 10), 0.75),
            "^GSPC": crash_around(date(2007, 10, 9)) + crash_around(date(2020, 2, 19), 0.3, 0, 1)[1:]
                     + crash_around(date(2022, 1, 3), 0.25, 0, 4)[1:],
            "BTC-USD": crash_around(date(2017, 12, 17), 0.8, 1, 3) + crash_around(date(2021, 11, 8), 0.75, 0, 4)[1:],
        }
        coin = series([100, 300, 30, 200, 250, 280, 320] + [320 - 3 * i for i in range(1, 70)], start=date(2021, 4, 12), step_days=14)
        daily = series([200 - 0.3 * i for i in range(300)], start=date(2025, 1, 1), step_days=1)
        calls = []

        def http_get(url, params=None, **kwargs):
            calls.append((url, params))
            if url.endswith("/search"):
                return Response(200, {"news": [
                    {"title": "Coinbase cae con el bitcoin", "publisher": "Ejemplo", "link": "https://example.com/a",
                     "providerPublishTime": 1764950400},
                    {"title": "Enlace inseguro", "link": "javascript:alert(1)"},
                ]})
            symbol = url.rsplit("/", 1)[1]
            if symbol in fail:
                return Response(500)
            two_years_ago = int((NOW - timedelta(days=3 * 365)).timestamp())
            if symbol in ("COIN", "BTC-USD") and params["period1"] > two_years_ago:
                return Response(200, chart(daily))
            points = coin if symbol == "COIN" else data[symbol]
            return Response(200, chart(served(points, params)))
        return http_get, calls

    def test_stock_gets_own_fall_crises_phase_and_safe_news(self):
        http_get, _ = self.make_get()
        result = mh.compare_history("coin", http_get=http_get, now=NOW)
        self.assertEqual(result["symbol"], "COIN")
        self.assertLess(result["current"]["drawdown_pct"], -50)
        ids = [e["id"] for e in result["episodes"]]
        self.assertEqual(ids[0], "propia")
        self.assertEqual(set(ids[1:]), {e["id"] for e in mh.EPISODES})
        crisis = next(e for e in result["episodes"] if e["id"] == "crisis2008")
        self.assertAlmostEqual(crisis["max_drawdown_pct"], -50.0, delta=1)
        self.assertEqual(week_of(crisis["peak_date"]), date(2007, 10, 9).isocalendar()[:2])
        self.assertEqual(result["phase"]["phase"], "Caída")
        self.assertEqual([n["title"] for n in result["news"]], ["Coinbase cae con el bitcoin"])
        self.assertEqual(result["mode"], "paper")

    def test_failed_reference_is_skipped_with_a_note_and_not_cached(self):
        http_get, _ = self.make_get(fail=("^IXIC",))
        cache = {}
        result = mh.compare_history("COIN", http_get=http_get, now=NOW, reference_cache=cache)
        self.assertNotIn("puntocom", [e["id"] for e in result["episodes"]])
        self.assertTrue(any("puntocom" in n.lower() for n in result["notes"]))
        self.assertNotIn("puntocom", cache)
        self.assertIn("crisis2008", cache)

    def test_crypto_maps_to_yahoo_and_skips_duplicate_own_fall(self):
        http_get, _ = self.make_get()
        result = mh.compare_history("BTCUSDT", http_get=http_get, now=NOW)
        self.assertEqual(result["symbol"], "BTC-USD")
        self.assertTrue(result["is_crypto"])
        self.assertNotIn("propia", [e["id"] for e in result["episodes"]])

    def test_bad_symbols_are_rejected(self):
        http_get, _ = self.make_get()
        for bad in ("^GSPC", "7203.T", "../x"):
            with self.assertRaises(mh.StockDataError):
                mh.compare_history(bad, http_get=http_get, now=NOW)


class HistoryRouteTests(unittest.TestCase):
    def setUp(self):
        stock_routes._history_cache.clear()
        self.client = TestClient(app)

    def test_route_caches_and_maps_errors(self):
        payload = {"symbol": "COIN", "episodes": [], "mode": "paper"}
        with mock.patch.object(stock_routes, "compare_history", return_value=payload) as compare:
            first = self.client.get("/api/history/compare", params={"symbol": "coin"})
            self.client.get("/api/history/compare", params={"symbol": "COIN"})
        self.assertEqual(first.json()["symbol"], "COIN")
        self.assertEqual(compare.call_count, 1)
        with mock.patch.object(stock_routes, "compare_history",
                               side_effect=mh.StockDataError("Solo EE. UU. y Europa", 400)):
            self.assertEqual(self.client.get("/api/history/compare", params={"symbol": "7203.T"}).status_code, 400)

    def test_company_names_are_looked_up_when_not_a_ticker(self):
        payload = {"symbol": "COIN", "episodes": [], "mode": "paper"}
        calls = []

        def compare(symbol, **_):
            calls.append(symbol)
            if symbol == "COINBASE":
                raise mh.StockDataError("No se encontró ese ticker", 404)
            return payload
        with mock.patch.object(stock_routes, "compare_history", side_effect=compare), \
                mock.patch.object(stock_routes, "search_ticker", return_value={"ticker": "COIN", "name": "Coinbase"}) as search:
            res = self.client.get("/api/history/compare", params={"symbol": "Coinbase"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(calls, ["COINBASE", "COIN"])
        search.assert_called_once()
        stock_routes._history_cache.clear()
        calls.clear()
        with mock.patch.object(stock_routes, "compare_history", side_effect=compare), \
                mock.patch.object(stock_routes, "search_ticker", return_value={"ticker": "BAC", "name": "Bank of America"}):
            res = self.client.get("/api/history/compare", params={"symbol": "Bank of America"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(calls, ["BAC"])
        with mock.patch.object(stock_routes, "compare_history", side_effect=mh.StockDataError("No se encontró ese ticker", 404)), \
                mock.patch.object(stock_routes, "search_ticker") as search:
            self.assertEqual(self.client.get("/api/history/compare", params={"symbol": "SOLUSDT"}).status_code, 404)
        search.assert_not_called()



def wave(turns, steps=8, tail=7):
    """Daily candles moving linearly between turning points (high = close + 0.5, low = close - 0.5)."""
    from backend.services.stock_market_service import StockCandle
    closes = []
    for a, b in zip(turns, turns[1:]):
        closes += [a + (b - a) * k / steps for k in range(steps)]
    closes.append(turns[-1])
    direction = 1 if turns[-1] > turns[-2] else -1
    closes += [turns[-1] + direction * 0.3 * (k + 1) for k in range(tail)]
    start = date(2026, 1, 1)
    return [StockCandle(start + timedelta(days=i), c, c + 0.5, c - 0.5, c) for i, c in enumerate(closes)]


class StructureTests(unittest.TestCase):
    def test_labels_and_downtrend(self):
        result = mh.market_structure(wave([110, 100, 85, 90, 75, 80, 65, 68]))
        labels = [(p["kind"], p["label"]) for p in result["points"]]
        self.assertIn(("high", "LH"), labels)
        self.assertIn(("low", "LL"), labels)
        self.assertEqual(result["verdict"], "Bajista")
        self.assertIn("rompe la estructura bajista", result["key_text"])
        self.assertEqual(result["upper"], 80.5)

    def test_uptrend(self):
        result = mh.market_structure(wave([50, 60, 55, 70, 62, 80, 72, 76]))
        self.assertEqual(result["verdict"], "Alcista")
        self.assertEqual(result["lower"], 71.5)

    def test_first_higher_low_after_a_fall_is_flagged(self):
        result = mh.market_structure(wave([110, 100, 85, 90, 75, 80, 65, 78, 70, 74]))
        self.assertEqual(result["verdict"], "Comprimiéndose")
        self.assertIn("primera señal de suelo", result["text"])
        self.assertEqual(result["last_low_label"], "HL")

    def test_expanding_range_and_too_little_data(self):
        self.assertEqual(mh.market_structure(wave([70, 80, 65, 90, 55, 60]))["verdict"], "Sin dirección")
        short = mh.market_structure(wave([10, 12])[:8])
        self.assertIsNone(short["verdict"])
        self.assertEqual(len(short["candles"]), 8)

    def test_compare_history_includes_structure(self):
        http_get, _ = CompareHistoryTests().make_get()
        result = mh.compare_history("COIN", http_get=http_get, now=NOW)
        self.assertIn("structure", result)
        self.assertEqual(len(result["structure"]["candles"]), 126)

    def test_structure_is_kept_when_history_is_too_short_for_the_phase(self):
        http_get, _ = CompareHistoryTests().make_get()
        with mock.patch.object(mh, "cycle_phase", side_effect=ValueError("corta")):
            result = mh.compare_history("COIN", http_get=http_get, now=NOW)
        self.assertIsNone(result["phase"])
        self.assertIsNotNone(result["structure"])


class ZoneTests(unittest.TestCase):
    def test_repeated_highs_and_lows_become_resistance_and_support_zones(self):
        # Price bounces between ~80 and ~100 three times, then sits at 90.
        candles = wave([90, 100, 80, 100.5, 80.5, 99.8, 79.6, 90])
        result = mh.market_structure(candles)
        kinds = {z["kind"]: z for z in result["zones"]}
        self.assertIn("resistencia", kinds)
        self.assertIn("soporte", kinds)
        res, sup = result["nearest_resistance"], result["nearest_support"]
        self.assertGreaterEqual(res["touches"], 2)
        self.assertGreaterEqual(sup["touches"], 2)
        self.assertTrue(99 <= res["low"] <= 101)
        self.assertTrue(79 <= sup["high"] <= 81.5)
        self.assertGreater(res["distance_pct"], 0)
        self.assertLess(sup["distance_pct"], 0)

    def test_single_touches_are_not_zones(self):
        result = mh.market_structure(wave([110, 100, 85, 90, 75, 80, 65, 68]))
        self.assertTrue(all(z["touches"] >= 2 for z in result["zones"]))
        self.assertIsNone(mh.support_resistance_zones(wave([10, 12])[:8], [])["nearest_support"])


def path_candles(turns, steps):
    """Daily candles moving linearly between turning points; high/low 0.3 around the close."""
    from backend.services.stock_market_service import StockCandle
    closes = []
    for a, b in zip(turns, turns[1:]):
        closes += [a + (b - a) * k / steps for k in range(steps)]
    closes.append(turns[-1])
    start = date(2026, 1, 1)
    return [StockCandle(start + timedelta(days=i), c, c + 0.3, c - 0.3, c) for i, c in enumerate(closes)]


class ConsolidationTests(unittest.TestCase):
    def big_moves(self):
        return [100, 140, 100, 140, 100, 140, 100, 140, 100, 140, 100]

    def test_rising_lows_under_a_flat_top_is_a_bullish_consolidation(self):
        turns = self.big_moves() + [92, 100, 94, 100, 96, 100, 97.5]
        candles = path_candles(turns[:11], 8)[:-1] + path_candles(turns[10:], 6)
        result = mh.market_structure(candles)["consolidation"]
        self.assertTrue(result["active"])
        self.assertEqual(result["kind"], "alcista")
        self.assertIn("triángulo ascendente", result["pattern"])
        self.assertAlmostEqual(result["range_high"], 100.3, places=1)
        self.assertGreater(result["target_up"], result["range_high"])
        self.assertIn("posible ruptura alcista", result["text"])

    def test_falling_highs_on_a_flat_floor_is_bearish(self):
        turns = self.big_moves() + [108, 100, 106, 100, 104, 100, 102.5]
        candles = path_candles(turns[:11], 8)[:-1] + path_candles(turns[10:], 6)
        result = mh.market_structure(candles)["consolidation"]
        self.assertTrue(result["active"])
        self.assertEqual(result["kind"], "bajista")

    def test_strong_moves_are_not_a_consolidation(self):
        result = mh.market_structure(path_candles(self.big_moves() * 2, 8))["consolidation"]
        self.assertFalse(result["active"])
        self.assertIn("No está consolidando", result["text"])


if __name__ == "__main__":
    unittest.main()
