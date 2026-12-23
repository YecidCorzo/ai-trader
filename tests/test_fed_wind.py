"""Fed wind: official FRED CSVs and Fed press releases turned into one line (no network)."""
import unittest
from datetime import date, timedelta

from backend.services import fed_wind as fw
from backend.services import my_plan as mp


class Response:
    def __init__(self, status_code, text=""):
        self.status_code, self.text = status_code, text


def csv_series(name, start, values, step_days):
    lines = ["observation_date," + name]
    for i, v in enumerate(values):
        lines.append(f"{(start + timedelta(days=step_days * i)).isoformat()},{v}")
    return "\n".join(lines)


RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Federal Reserve issues FOMC statement</title><link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm</link><pubDate>Wed, 09 Dec 2026 19:00:00 GMT</pubDate></item>
<item><title>Bad link</title><link>https://evil.example/x</link></item>
</channel></rss>"""


class FedWindTests(unittest.TestCase):
    def test_parsing(self):
        rows = fw.parse_fred_csv("DATE,WALCL\n2026-12-09,6743.1\n2026-12-16,.\n2026-12-23,6749.7\n")
        self.assertEqual(rows[-1], (date(2026, 12, 23), 6749.7))
        self.assertEqual(len(rows), 2)
        with self.assertRaises(fw.FedDataError):
            fw.parse_fred_csv("nothing")
        press = fw.parse_press_rss(RSS)
        self.assertEqual([p["title"] for p in press], ["Federal Reserve issues FOMC statement"])
        with self.assertRaises(fw.FedDataError):
            fw.parse_press_rss('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>')

    def test_hike_and_flat_balance_is_against(self):
        start = date(2026, 6, 1)
        rate = [(start + timedelta(days=i), 4.0 if i < 190 else 4.25) for i in range(200)]
        balance = [(start + timedelta(weeks=i), 6_740_000 + 500 * i) for i in range(30)]
        wind = fw.wind_from(balance, rate)
        self.assertEqual(wind["wind"], "en contra")
        self.assertEqual(wind["last_rate_move"]["change"], 0.25)
        self.assertIn("subió los tipos", wind["text"])
        self.assertIn("casi plano", wind["text"])

    def test_cuts_and_injection_are_in_favour_and_missing_data_says_so(self):
        start = date(2020, 1, 1)
        rate = [(start + timedelta(days=i), 1.75 if i < 70 else 0.25) for i in range(120)]
        balance = [(start + timedelta(weeks=i), 4_100_000 * (1.05 ** i)) for i in range(20)]
        self.assertEqual(fw.wind_from(balance, rate)["wind"], "a favor")
        self.assertIsNone(fw.wind_from(None, None)["wind"])

    def test_fetch_uses_official_sources_and_does_not_cache_failures(self):
        fw._cache.clear()
        start = date(2026, 6, 1)
        calls = []

        def http_get(url, **kwargs):
            calls.append(url)
            if "WALCL" in url:
                return Response(200, csv_series("WALCL", start, [6_700_000 + 100 * i for i in range(30)], 7))
            if "DFEDTARU" in url:
                return Response(200, csv_series("DFEDTARU", start, [4.0] * 150 + [4.25] * 50, 1))
            return Response(200, RSS)
        result = fw.fed_wind(http_get=http_get)
        self.assertEqual(result["wind"], "en contra")
        self.assertTrue(all(u.startswith(("https://fred.stlouisfed.org/", "https://www.federalreserve.gov/")) for u in calls))
        fw._cache.clear()
        self.assertIsNone(fw.fed_wind(http_get=lambda url, **k: Response(500))["wind"])
        self.assertEqual(fw._cache, {})


class WindInPlanTests(unittest.TestCase):
    def test_wind_changes_how_bold_the_monthly_buy_is(self):
        estimate = {"last": 98.0, "zone": {"low": 80.0, "high": 90.0}, "signs_ok": 2, "status": "normal",
                    "status_label": "🟡 Normal", "inside": False}
        items = [{"symbol": "COIN", "label": "COIN", "estimate": estimate}]
        self.assertEqual(mp.pick_for_month(items, 100, "a favor")["order"]["type"], "mercado")
        self.assertEqual(mp.pick_for_month(items, 100, None)["order"]["type"], "límite")
        against = mp.pick_for_month(items, 100, "en contra")
        self.assertEqual(against["order"]["type"], "límite")
        self.assertIn("Fed en contra", against["how"])


if __name__ == "__main__":
    unittest.main()
