from datetime import date
from decimal import Decimal
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from services.binance_vision_data import VisionDataError
from services.strategy_health import DailyCache, LEVELS, health_from_report
from services.trend_forward_record import reference_daily_stats


def report(status="OK", days=10, z=None, live_dd="0.05", ref_dd="0.30", net="0.01"):
    return {
        "config_id": "TREND-v1", "status": "COMPLETED", "data_through_close_of": "2026-12-10",
        "forward_start": "2026-12-01",
        "forward": {"days": days, "net_return": net, "max_drawdown": live_dd, "trades": 2},
        "degradation": {"status": status, "reasons": [], "live_days": days, "z_score": z,
                        "live_max_drawdown": live_dd, "reference_max_drawdown": ref_dd,
                        "recommended_exposure": {"OK": "1.0", "WARN": "1.0", "REDUCE": "0.5", "HALT": "0"}[status]},
        "reference_daily": {"days": 2000, "mean": "0.0004", "std": "0.02"},
    }


class HealthFromReportTests(unittest.TestCase):
    def test_ok_before_30_days_is_shown_as_early(self):
        health = health_from_report(report(days=10))
        self.assertEqual(health["level"], "EARLY")
        self.assertEqual(health["light"], "grey")
        self.assertEqual(health["days_until_z"], 20)
        self.assertIsNone(health["z_score"])

    def test_drawdown_alarm_is_not_hidden_before_30_days(self):
        health = health_from_report(report(status="REDUCE", days=12, live_dd="0.31"))
        self.assertEqual(health["level"], "REDUCE")
        self.assertEqual(health["light"], "orange")
        self.assertEqual(health["recommended_exposure"], "0.5")

    def test_every_monitor_status_maps_to_a_light(self):
        for status, light in (("OK", "green"), ("WARN", "yellow"), ("REDUCE", "orange"), ("HALT", "red")):
            health = health_from_report(report(status=status, days=40, z="-0.5"))
            self.assertEqual(health["level"], status)
            self.assertEqual(health["light"], light)
            self.assertEqual(health["headline"], LEVELS[status]["headline"])

    def test_band_and_drawdown_thresholds_follow_the_reference(self):
        health = health_from_report(report(days=100))
        band = health["band"]
        self.assertEqual(Decimal(band["expected"]), Decimal("0.04"))
        self.assertEqual(Decimal(band["high"]) - Decimal(band["expected"]), Decimal("0.4"))
        self.assertEqual(Decimal(band["expected"]) - Decimal(band["low"]), Decimal("0.4"))
        self.assertEqual(Decimal(health["forward"]["reduce_drawdown"]), Decimal("0.30"))
        self.assertEqual(Decimal(health["forward"]["halt_drawdown"]), Decimal("0.450"))

    def test_milestones_are_the_pre_registered_periods(self):
        health = health_from_report(report(days=12))
        self.assertEqual([m["days"] for m in health["milestones"]], [90, 180])
        self.assertEqual(health_from_report({"status": "COMPLETED"})["milestones"], health["milestones"])

    def test_report_without_forward_days(self):
        health = health_from_report({"config_id": "x", "status": "COMPLETED", "signals": {}})
        self.assertEqual(health["level"], "EARLY")
        self.assertIsNone(health["forward"])
        self.assertTrue(health["learn"])

    def test_reference_stats_match_sample_formula(self):
        stats = reference_daily_stats(["0.01", "-0.01", "0.03"])
        self.assertEqual(stats["days"], 3)
        self.assertEqual(Decimal(stats["mean"]), Decimal("0.01"))
        self.assertAlmostEqual(float(stats["std"]), 0.02, places=12)


class DailyCacheTests(unittest.TestCase):
    def test_builds_once_per_day_and_retries_blocked(self):
        calls, today = [], [date(2026, 12, 5)]

        def builder(day):
            calls.append(day)
            return {"status": "BLOCKED" if len(calls) == 1 else "COMPLETED"}

        cache = DailyCache(builder, clock=lambda: today[0], keep=lambda r: r["status"] == "COMPLETED")
        self.assertEqual(cache.get()["status"], "BLOCKED")
        self.assertEqual(cache.get()["status"], "COMPLETED")
        cache.get()
        self.assertEqual(len(calls), 2)
        today[0] = date(2026, 12, 6)
        cache.get()
        self.assertEqual(len(calls), 3)


class StrategyHealthRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_route_returns_health(self):
        with patch.object(main._forward_report_cache, "get", return_value=report(status="WARN", days=40, z="-1.2")):
            response = self.client.get("/api/strategy-health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["light"], "yellow")

    def test_route_maps_data_errors_and_blocked_to_503(self):
        with patch.object(main._forward_report_cache, "get", side_effect=VisionDataError("sin datos")):
            self.assertEqual(self.client.get("/api/strategy-health").status_code, 503)
        with patch.object(main._forward_report_cache, "get", return_value={"status": "BLOCKED"}):
            self.assertEqual(self.client.get("/api/strategy-health").status_code, 503)


class StrategyHealthFrontendTests(unittest.TestCase):
    def test_panel_and_loader_are_wired(self):
        markup = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        for element_id in ("health-section", "health-banner", "health-facts", "health-learn-items",
                           "health-progress", "health-milestones"):
            self.assertIn(f'id="{element_id}"', markup)
        self.assertEqual(len(re.findall(r"async\s+function\s+loadHealth\s*\(", markup)), 1)
        self.assertIn('fetch("/api/strategy-health")', markup)
        self.assertIn("loadHealth();", markup)
        self.assertIn("renderMilestones(data);", markup)


if __name__ == "__main__":
    unittest.main()
