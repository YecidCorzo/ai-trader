"""Long-term research: trend, similar crises, SEC figures, verdict, plan and the self-checking journal."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.api import longterm_routes
from backend.main import app
from backend.services import company_fundamentals as cf
from backend.services import long_term_research as lt
from tests.test_market_history import NOW, CompareHistoryTests, Response


def weekly(values, start=date(2018, 1, 1)):
    return [(start + timedelta(weeks=i), float(v)) for i, v in enumerate(values)]


def sec_facts():
    def flow(values, unit="USD"):
        rows = []
        for i, v in enumerate(values):
            year = 2022 + i
            rows.append({"start": f"{year}-01-01", "end": f"{year}-12-31", "val": v, "form": "10-K",
                         "fp": "FY", "filed": f"{year + 1}-02-15"})
            rows.append({"start": f"{year}-10-01", "end": f"{year}-12-31", "val": v / 4, "form": "10-K",
                         "fp": "FY", "filed": f"{year + 1}-02-15"})   # a quarter inside the 10-K is ignored
        return {"units": {unit: rows}}

    return {"facts": {
        "us-gaap": {
            "Revenues": {"units": {"USD": [{"start": "2015-01-01", "end": "2015-12-31", "val": 1, "filed": "2016-02-01"}]}},
            "RevenueFromContractWithCustomerExcludingAssessedTax": flow([3.0e9, 3.1e9, 6.0e9, 7.2e9]),
            "NetIncomeLoss": flow([-2.6e9, 0.1e9, 2.6e9, 1.2e9]),
            "OperatingIncomeLoss": flow([-2.7e9, -0.1e9, 2.0e9, 1.0e9]),
            "NetCashProvidedByUsedInOperatingActivities": flow([-1.0e9, 0.9e9, 2.5e9, 2.0e9]),
            "PaymentsToAcquirePropertyPlantAndEquipment": flow([0.1e9, 0.1e9, 0.1e9, 0.2e9]),
            "EarningsPerShareDiluted": {"units": {"USD/shares": flow([-12.0, 0.4, 9.0, 4.5])["units"]["USD"]}},
            "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [
                {"end": "2024-12-31", "val": 8.5e9, "filed": "2025-02-15", "form": "10-K"},
                {"end": "2025-12-31", "val": 9.0e9, "filed": "2026-02-15", "form": "10-K"}]}},
            "LongTermDebtNoncurrent": {"units": {"USD": [
                {"end": "2025-12-31", "val": 4.2e9, "filed": "2026-02-15", "form": "10-K"}]}},
            "StockholdersEquity": {"units": {"USD": [
                {"end": "2025-12-31", "val": 10.0e9, "filed": "2026-02-15", "form": "10-K"}]}},
        },
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2026-10-28", "val": 250_000_000, "filed": "2026-10-30", "form": "10-Q"}]}}},
    }}


def sec_get(url, **kwargs):
    if url.endswith("company_tickers.json"):
        return Response(200, {"0": {"cik_str": 1679788, "ticker": "COIN", "title": "Coinbase Global, Inc."}})
    if "CIK0001679788" in url:
        return Response(200, sec_facts())
    return Response(404)


class PureRuleTests(unittest.TestCase):
    def test_trend_up_and_down(self):
        up = lt.trend_view(weekly([50 + i for i in range(260)]))
        self.assertEqual(up["score"], 2)
        self.assertIsNotNone(up["cagr_3y"])
        down = lt.trend_view(weekly([400 - i for i in range(260)]))
        self.assertLess(down["score"], 0)
        self.assertIsNone(lt.trend_view(weekly(range(1, 30)))["score"])

    def test_most_similar_crisis_is_the_closest_path_and_says_what_came_next(self):
        current = {"drawdown_pct": -30.0, "weeks_since_peak": 10, "peak": 100.0,
                   "path": [{"w": w, "pct": -3.0 * w} for w in range(11)]}
        fast = {"id": "a", "name": "Rápida", "measure": "X", "max_drawdown_pct": -60.0, "weeks_to_bottom": 30,
                "weeks_to_recover": 120, "path": [{"w": w, "pct": -2.9 * w} for w in range(40)]}
        slow = {"id": "b", "name": "Lenta", "measure": "X", "max_drawdown_pct": -20.0, "weeks_to_bottom": 8,
                "weeks_to_recover": 20, "path": [{"w": w, "pct": -1.0 * min(w, 20)} for w in range(40)]}
        result = lt.crisis_similarity(current, [slow, fast])
        self.assertEqual(result["ranking"][0]["id"], "a")
        self.assertEqual(result["score"], -1)                    # in that crisis much of the fall was still to come
        self.assertIn("Rápida", result["text"])
        self.assertAlmostEqual(result["ranking"][0]["fall_left_pct"], -31.0, delta=0.5)
        small = lt.crisis_similarity({"drawdown_pct": -5, "weeks_since_peak": 2, "path": []}, [fast])
        self.assertEqual(small["ranking"], [])

    def test_verdict_uses_only_the_parts_with_data(self):
        good = lt.verdict_for({"tendencia": 2, "ciclo": 2, "crisis": None, "historia": 1, "empresa": 2, "noticias": None})
        self.assertEqual(good["verdict"], "ACUMULAR POCO A POCO")
        self.assertEqual(good["components_used"], 4)
        bad = lt.verdict_for({"tendencia": -2, "ciclo": -2, "crisis": -1, "historia": 0, "empresa": None, "noticias": 0})
        self.assertEqual(bad["verdict"], "ESPERAR")

    def test_buying_monthly_is_cheaper_than_all_at_once_when_the_price_keeps_falling(self):
        plan = lt.dca_plan(100.0, 1200.0, 12)
        self.assertEqual(plan["monthly"], 100.0)
        by = {s["change_pct"]: s for s in plan["scenarios"]}
        self.assertAlmostEqual(by[0]["result_pct"], 0.0, places=6)
        self.assertGreater(by[-50]["result_pct"], -50)
        self.assertLess(by[30]["result_pct"], 30)

    def test_news_tone_by_keywords(self):
        news = [{"title": "Coinbase shares surge after record quarter"}, {"title": "Analysts upgrade Coinbase"},
                {"title": "Coinbase faces lawsuit"}]
        view = lt.news_view(news)
        self.assertEqual((view["positive"], view["negative"]), (2, 1))
        self.assertEqual(view["score"], 0)
        self.assertIsNone(lt.news_view([])["score"])


class SecFiguresTests(unittest.TestCase):
    def setUp(self):
        cf._cache.clear()

    def test_annual_figures_use_the_newest_concept_and_only_full_years(self):
        figures = cf.company_figures("coin", price=100.0, http_get=sec_get)
        revenue = figures["annual"]["revenue"]
        self.assertEqual([r["value"] for r in revenue], [3.0e9, 3.1e9, 6.0e9, 7.2e9])
        self.assertEqual(revenue[-1]["concept"], "RevenueFromContractWithCustomerExcludingAssessedTax")
        r = figures["ratios"]
        self.assertEqual(r["revenue_growth_pct"], 20.0)
        self.assertEqual(r["net_margin_pct"], 16.7)
        self.assertEqual(r["free_cash_flow"], 1.8e9)
        self.assertEqual(r["cash_minus_debt"], 9.0e9 - 4.2e9)
        self.assertEqual(r["market_cap"], 25e9)
        self.assertEqual(r["price_to_earnings"], round(25e9 / 1.2e9, 1))
        scored = cf.score_company(figures)
        self.assertEqual(scored["score"], 2.0)

    def test_unknown_or_refused(self):
        with self.assertRaises(cf.FundamentalsError):
            cf.company_figures("ZZZZ", http_get=sec_get)
        cf._cache.clear()
        with self.assertRaises(cf.FundamentalsError) as ctx:
            cf.company_figures("COIN", http_get=lambda url, **k: Response(403))
        self.assertIn("SEC_USER_AGENT", str(ctx.exception))


class ResearchTests(unittest.TestCase):
    def test_full_research_of_a_us_stock(self):
        cf._cache.clear()
        http_get, _ = CompareHistoryTests().make_get()
        result = lt.research("COIN", capital=1200, months=12, http_get=http_get, now=NOW, sec_get=sec_get)
        ids = [c["id"] for c in result["components"]]
        self.assertEqual(ids, list(lt.WEIGHTS))
        self.assertIn(result["verdict"]["verdict"], [v[1] for v in lt.VERDICTS])
        self.assertTrue(result["crisis_ranking"])
        self.assertEqual(result["company"]["company"], "Coinbase Global, Inc.")
        self.assertEqual(result["entry"]["plan"]["monthly"], 100.0)
        early, strong = result["entry"]["early_trigger"], result["entry"]["trigger"]
        self.assertLess(early["price"], strong["price"])          # the first sign comes before the confirmation
        self.assertGreater(early["price"], result["entry"]["last"])
        bottom = result["entry"]["bottom"]
        prices = [e["price"] for e in bottom["entries"]]
        self.assertEqual(prices, sorted(prices, reverse=True))      # today, then two deeper levels
        self.assertLess(bottom["stop"]["price"], prices[-1])
        self.assertAlmostEqual(sum(e["amount"] for e in bottom["entries"]), 1200, delta=0.05)
        self.assertLess(bottom["average_if_all"], prices[0])
        self.assertLess(bottom["outcomes"][0]["result"], 0)           # at the stop you lose
        self.assertGreater(bottom["outcomes"][1]["result"], 0)        # back to today's price you gain
        self.assertFalse(result["live_trading_authorized"])

    def test_european_stock_says_there_is_no_company_data(self):
        http_get, _ = CompareHistoryTests().make_get()
        self.assertFalse(lt._is_us_stock("VOLV-B.ST", False))
        self.assertFalse(lt._is_us_stock("BTC-USD", True))
        self.assertTrue(lt._is_us_stock("COIN", False))


class JournalTests(unittest.TestCase):
    def test_saves_one_per_day_and_checks_results_later(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = lt.ResearchJournal(Path(tmp))
            result = {"symbol": "COIN", "label": "COIN", "currency": "USD", "entry": {"last": 100.0},
                      "verdict": {"score": 70, "verdict": "ACUMULAR POCO A POCO", "tone": "buy"},
                      "components": [{"id": "tendencia", "score": 2}, {"id": "noticias", "score": -1}]}
            journal.save(result, today=date(2026, 1, 5))
            journal.save(result, today=date(2026, 1, 5))           # same day: replaced, not duplicated
            journal.save({**result, "entry": {"last": 200.0}}, today=date(2026, 6, 1))
            records = journal.list()
            self.assertEqual(len(records), 2)
            series = weekly([100 + 2 * i for i in range(60)], start=date(2026, 1, 5))
            report = lt.evaluate(records, lambda s, d: series, today=date(2026, 12, 23))
            first = next(r for r in report["records"] if r["date"] == "2026-01-05")
            self.assertAlmostEqual(first["returns"]["1m"], 8.0, delta=2.1)
            self.assertIsNone(first["returns"]["12m"])
            buy = report["by_verdict"]["ACUMULAR POCO A POCO"]
            self.assertEqual(buy["count"], 2)
            trend = next(x for x in report["learning"] if x["id"] == "tendencia")
            self.assertGreaterEqual(trend["checked"], 1)
            self.assertIn("Aún aprendiendo", report["lesson"])
            self.assertTrue(journal.delete(records[0]["id"]))


class RouteTests(unittest.TestCase):
    def test_route_resolves_aliases_saves_and_lists(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(longterm_routes, "journal", lt.ResearchJournal(Path(tmp))), \
                mock.patch.object(longterm_routes, "research") as fake:
            longterm_routes._cache.clear()
            fake.return_value = {"symbol": "BTC-USD", "label": "Bitcoin", "currency": "USD", "entry": {"last": 45000.0},
                                 "verdict": {"score": 40, "verdict": "ESPERAR", "tone": "no"},
                                 "components": [{"id": "tendencia", "score": -1}]}
            client = TestClient(app)
            body = client.get("/api/longterm/research", params={"symbol": "btc", "capital": 500, "months": 6}).json()
            self.assertEqual(fake.call_args[0][0], "BTCUSDT")
            self.assertTrue(body["journal_id"])
            with mock.patch.object(longterm_routes, "_series_for", return_value=weekly([45000, 46000])):
                journal = client.get("/api/longterm/journal").json()
            self.assertEqual(len(journal["records"]), 1)
            self.assertEqual(client.delete("/api/longterm/journal/" + body["journal_id"]).status_code, 200)
            self.assertEqual(client.get("/api/longterm/research", params={"symbol": "x", "months": 99}).status_code, 422)


class IdeasTests(unittest.TestCase):
    def test_ideas_rank_by_score_skip_failures_and_cache(self):
        def fake_run(symbol, capital, months):
            if symbol == "KO":
                raise lt.StockDataError("No hay datos", 404)
            score = 80 if symbol == "MSFT" else 30
            tone, verdict = ("buy", "ACUMULAR POCO A POCO") if score > 60 else ("no", "ESPERAR")
            return {"symbol": symbol, "label": symbol, "name": symbol, "currency": "USD",
                    "entry": {"last": 10.0, "text": "x", "early_trigger": None, "trigger": None},
                    "verdict": {"score": score, "verdict": verdict, "tone": tone, "components_used": 6},
                    "current": {"drawdown_pct": -20.0}, "components": [{"id": "tendencia", "score": 1}]}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(longterm_routes, "journal", lt.ResearchJournal(Path(tmp))), \
                mock.patch.object(longterm_routes, "_run", side_effect=fake_run) as run:
            longterm_routes._ideas_cache.clear()
            client = TestClient(app)
            body = client.get("/api/longterm/ideas", params={"capital": 500}).json()
            self.assertEqual(body["items"][0]["symbol"], "MSFT")
            self.assertEqual([f["symbol"] for f in body["failed"]], ["KO"])
            self.assertIn("MSFT", body["headline"])
            self.assertEqual(len(body["items"]), len(longterm_routes.IDEAS) - 1)
            calls = run.call_count
            client.get("/api/longterm/ideas", params={"capital": 500})
            self.assertEqual(run.call_count, calls)           # cached
            self.assertEqual(len(longterm_routes.journal.list()), len(longterm_routes.IDEAS) - 1)
        self.assertEqual(longterm_routes._resolve("BTC-USD"), "BTCUSDT")


if __name__ == "__main__":
    unittest.main()
