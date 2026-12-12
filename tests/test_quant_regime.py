import math
import random
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api import quant_routes
from backend.main import app
from backend.services import quant_regime as qr
from backend.services.market_services import MarketDataError

DAY = 86_400_000
T0 = 1_500_000_000_000 // DAY * DAY


def synthetic_rows(days=1400, seed=3):
    """Persistent up / flat / down phases with different volatility."""
    rng = random.Random(seed)
    phases = [(0.004, 0.02), (0.0, 0.012), (-0.004, 0.04)]
    price, state, rows = 1000.0, 0, []
    for i in range(days):
        if i % 120 == 0:
            state = (state + 1) % 3
        mu, sigma = phases[state]
        price *= math.exp(rng.gauss(mu, sigma))
        rows.append([T0 + i * DAY, "0", "0", "0", repr(price), "0", T0 + (i + 1) * DAY - 1])
    return rows


class ParsingTests(unittest.TestCase):
    def test_sorts_and_deduplicates_days(self):
        rows = [[T0 + DAY, 0, 0, 0, "11", 0], [T0, 0, 0, 0, "10", 0], [T0 + DAY, 0, 0, 0, "12", 0]]
        series = qr.parse_daily_candles(rows)
        self.assertEqual([c for _, c in series], [10.0, 12.0])

    def test_rejects_bad_prices(self):
        with self.assertRaises(qr.RegimeError):
            qr.parse_daily_candles([[T0, 0, 0, 0, "-1", 0]])
        with self.assertRaises(qr.RegimeError):
            qr.parse_daily_candles([["x"]])

    def test_features_start_after_the_window(self):
        closes = [100 + i for i in range(qr.WINDOW + 5)]
        self.assertEqual(len(qr.build_features(closes)), 5)
        with self.assertRaises(qr.RegimeError):
            qr.build_features(closes[:qr.WINDOW])


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        series = qr.parse_daily_candles(synthetic_rows())
        cls.closes = [c for _, c in series]
        cls.feats = qr.build_features(cls.closes)
        cls.model = qr.train_regime_model(cls.feats)

    def test_states_are_named_by_trend(self):
        means = {label: self.model["means"][j][0] for j, label in self.model["labels"].items()}
        self.assertEqual(set(means), set(qr.STATES))
        self.assertGreater(means["alcista"], means["lateral"])
        self.assertGreater(means["lateral"], means["bajista"])

    def test_fit_is_deterministic(self):
        again = qr.train_regime_model(self.feats)
        self.assertEqual(again["means"], self.model["means"])

    def test_filtered_regimes_never_use_future_days(self):
        early = qr.regimes_for(self.feats[:700], self.model)
        full = qr.regimes_for(self.feats, self.model)
        self.assertEqual(early, full[:700])

    def test_probabilities_sum_to_one(self):
        for _, probs in qr.regimes_for(self.feats[-50:], self.model):
            self.assertAlmostEqual(sum(probs.values()), 1.0, places=9)

    def test_detects_the_up_and_down_phases(self):
        regimes = [r for r, _ in qr.regimes_for(self.feats, self.model)]
        # Days 0..119 are flat, 120..239 down, 240..359 up (then it repeats).
        down = regimes[160 - qr.WINDOW:230 - qr.WINDOW]
        up = regimes[280 - qr.WINDOW:350 - qr.WINDOW]
        self.assertGreater(up.count("alcista"), len(up) * 0.6)
        self.assertGreater(down.count("bajista"), len(down) * 0.6)


class MetricsTests(unittest.TestCase):
    def test_costs_are_charged_on_every_position_change(self):
        result = qr.strategy_metrics([0.0, 0.0, 0.0], [1, -1, 0])
        # 1 + 2 + 1 sides at 0.1 %
        self.assertAlmostEqual(result["total_return_pct"], round(((1 - .001) * (1 - .002) * (1 - .001) - 1) * 100, 2))
        self.assertEqual(result["changes"], 3)

    def test_short_earns_when_price_falls(self):
        result = qr.strategy_metrics([-0.1], [-1])
        self.assertGreater(result["total_return_pct"], 9)


class ReportTests(unittest.TestCase):
    def test_report_shape_and_paper_mode(self):
        report = qr.build_regime_report("BTCUSDT", "BTC/USDT", synthetic_rows())
        self.assertEqual(report["mode"], "paper")
        self.assertTrue(report["experimental"])
        self.assertIn(report["today"]["action"], ("LONG", "SHORT", "NO OPERAR"))
        self.assertEqual(len(report["timeline"]), 1400 - qr.WINDOW)
        self.assertEqual([r["key"] for r in report["regimes"]], list(qr.STATES) + ["incierto"])
        keys = [s["key"] for s in report["holdout"]["strategies"]]
        self.assertEqual(keys, ["comprar_y_mantener", "filtro_regimen", "inverso"])
        self.assertEqual(report["holdout"]["days"], qr.HOLDOUT_DAYS - 1)

    def test_holdout_model_never_sees_the_test_year(self):
        rows = synthetic_rows()
        seen = []
        real = qr.train_regime_model

        def spy(feats):
            seen.append(len(feats))
            return real(feats)

        with patch.object(qr, "train_regime_model", side_effect=spy):
            qr.build_regime_report("BTCUSDT", "BTC/USDT", rows)
        total = 1400 - qr.WINDOW
        self.assertIn(total, seen)                       # model for "today"
        self.assertIn(total - qr.HOLDOUT_DAYS, seen)     # hold-out model

    def test_short_history_skips_the_holdout(self):
        report = qr.build_regime_report("SOLUSDT", "SOL/USDT", synthetic_rows(days=600))
        self.assertIsNone(report["holdout"])

    def test_uncertain_regime_means_stay_out(self):
        report = qr.build_regime_report("BTCUSDT", "BTC/USDT", synthetic_rows())
        with patch.object(qr, "MIN_CONFIDENCE", 1.01):
            unsure = qr.build_regime_report("BTCUSDT", "BTC/USDT", synthetic_rows())
        self.assertEqual(unsure["today"]["regime"], "incierto")
        self.assertEqual(unsure["today"]["action"], "NO OPERAR")
        self.assertNotEqual(report["today"]["regime"], "")


class RouteTests(unittest.TestCase):
    def setUp(self):
        quant_routes._cache.clear()
        self.client = TestClient(app)

    def test_rejects_unknown_symbols(self):
        self.assertEqual(self.client.get("/api/quant/regime?symbol=DOGEUSDT").status_code, 400)

    def test_returns_and_caches_the_report(self):
        with patch.object(quant_routes, "_daily_rows", return_value=synthetic_rows()) as rows:
            first = self.client.get("/api/quant/regime?symbol=btcusdt")
            second = self.client.get("/api/quant/regime?symbol=BTCUSDT")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["symbol"], "BTCUSDT")
        self.assertEqual(second.json(), first.json())
        self.assertEqual(rows.call_count, 1)

    def test_market_data_failure_is_a_503(self):
        with patch.object(quant_routes, "_daily_rows", side_effect=MarketDataError("down", status_code=503)):
            response = self.client.get("/api/quant/regime?symbol=ETHUSDT")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "Proveedor de datos de mercado no disponible")

    def test_not_enough_data_is_a_422(self):
        with patch.object(quant_routes, "_daily_rows", return_value=synthetic_rows(days=100)):
            response = self.client.get("/api/quant/regime?symbol=SOLUSDT")
        self.assertEqual(response.status_code, 422)
