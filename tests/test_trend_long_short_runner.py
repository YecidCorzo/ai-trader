import calendar
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_trend_long_short_v1 as runner
from tests.test_binance_vision_data import FakeVision


def fake_fetch(last_year=2023, last_month=12, drop=None):
    files = {}
    for symbol in ("BTCUSDT", "ETHUSDT"):
        months = []
        year, month = 2020, 1
        while (year, month) <= (last_year, last_month):
            if (symbol, year, month) != drop:
                months.append((year, month, calendar.monthrange(year, month)[1]))
            month += 1
            if month == 13:
                year, month = year + 1, 1
        files.update(FakeVision(symbol, months).files)
    requested = []

    def fetch(url):
        requested.append(url)
        if url not in files:
            raise runner.VisionDataError(f"Descarga fallida (404): {url}")
        return files[url]
    fetch.requested = requested
    return fetch


class RunnerTests(unittest.TestCase):
    def run_main(self, argv, fetch):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            with patch("builtins.print"):
                code = runner.main(argv + ["--output", str(output)], fetch=fetch)
            return code, json.loads(output.read_text(encoding="utf-8"))

    def test_development_run_completes_and_never_downloads_holdout_data(self):
        fetch = fake_fetch()
        code, report = self.run_main(["--segment", "development"], fetch)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "COMPLETED")
        self.assertTrue(report["decision"]["decision"].startswith("INFORMATIONAL_"))
        self.assertFalse(any("2024-" in url for url in fetch.requested))
        self.assertEqual(len(report["provenance"]["BTCUSDT"]), 48 * 2)
        self.assertFalse(report["safety"]["live_trading_authorized"])
        self.assertIn("costs", report["learning"])
        self.assertIn("## By direction", report["learning"]["journal_markdown"])

    def test_missing_month_blocks_run_and_still_writes_report(self):
        code, report = self.run_main(["--segment", "development"],
                                     fake_fetch(drop=("ETHUSDT", 2022, 5)))
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["decision"]["decision"], "NO_GO")
        self.assertIn("404", report["error"])

    def test_holdout_requires_flag_and_environment_confirmation(self):
        for argv, env in ((["--segment", "holdout"], {"AI_TRADER_HOLDOUT_CONFIRMED": "YES"}),
                          (["--segment", "holdout", "--confirm-single-holdout-evaluation"], {})):
            with self.subTest(argv=argv, env=env), patch.dict(os.environ, env, clear=False):
                os.environ.pop("AI_TRADER_HOLDOUT_CONFIRMED", None) if not env else None
                with self.assertRaises(SystemExit), patch("sys.stderr"):
                    runner.main(argv + ["--output", "unused.json"], fetch=fake_fetch())


if __name__ == "__main__":
    unittest.main()
