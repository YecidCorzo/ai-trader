import calendar
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_trend_ls_v1_sol_exam as exam
from services.binance_vision_data import NotPublishedError, funding_url, kline_url
from tests.test_binance_vision_data import funding_text, ms, zipped

DAY = 86_400_000


def wave_klines(first: date, days: int, start_index: int) -> str:
    lines = ["open_time,open,high,low,close,volume,close_time,quote_volume,count,"
             "taker_buy_volume,taker_buy_quote_volume,ignore"]
    for offset in range(days):
        i = start_index + offset
        close = 30 * (1 + 0.5 * math.sin(i / 45)) + 0.4 * math.sin(i * 1.7)
        open_ = 30 * (1 + 0.5 * math.sin((i - 1) / 45)) + 0.4 * math.sin((i - 1) * 1.7)
        t = ms(first) + offset * DAY
        lines.append(f"{t},{open_:.4f},{max(open_, close) * 1.02:.4f},{min(open_, close) * 0.98:.4f},"
                     f"{close:.4f},1,{t + DAY - 1},1,1,1,1,0")
    return "\n".join(lines) + "\n"


class SolSource:
    """Fake data.binance.vision: SOLUSDT listed on 2020-09-14, archives through 2026-11."""

    def __init__(self, drop=None):
        self.files = {}
        index = 0
        year, month = 2020, 9
        while (year, month) <= (2026, 11):
            days = calendar.monthrange(year, month)[1]
            first = date(year, month, 14 if (year, month) == (2020, 9) else 1)
            count = days - first.day + 1
            for url, text in ((kline_url("SOLUSDT", year, month), wave_klines(first, count, index)),
                              (funding_url("SOLUSDT", year, month), funding_text(first, count))):
                if url == drop:
                    continue
                name = url.rsplit("/", 1)[-1]
                archive = zipped(name.replace(".zip", ".csv"), text)
                self.files[url] = archive
                self.files[url + ".CHECKSUM"] = f"{hashlib.sha256(archive).hexdigest()}  {name}\n".encode()
            index += count
            month += 1
            if month == 13:
                year, month = year + 1, 1

    def __call__(self, url):
        if url not in self.files:
            raise NotPublishedError(f"Descarga fallida (404): {url}")
        return self.files[url]


class SolExamTests(unittest.TestCase):
    def run_main(self, source, confirmed=True):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sol.json"
            env = {"AI_TRADER_SOL_EXAM_CONFIRMED": "YES"} if confirmed else {}
            with patch.dict(os.environ, env, clear=False), patch("builtins.print"):
                os.environ.pop("GITHUB_STEP_SUMMARY", None)
                code = exam.main(["--output", str(output), "--confirm-single-evaluation"], fetch=source)
            return code, json.loads(output.read_text())

    def test_period_is_listing_plus_warm_up_and_ledgers_reconcile(self):
        code, report = self.run_main(SolSource())
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "COMPLETED")
        self.assertEqual(report["data_start"], "2020-09-14")
        self.assertEqual(report["exam_period"], ["2021-04-02", "2026-11-27"])  # 2020-09-14 + 200 days
        self.assertIn(report["decision"]["decision"], ("GO", "NO_GO"))
        self.assertEqual(report["decision"]["criteria_total"], 7)
        self.assertFalse(report["decision"]["live_trading_authorized"])
        for result in report["results"].values():
            self.assertEqual(result["reconciliation"]["status"], "RECONCILED")
            self.assertEqual(result["metrics"]["days"], (date(2026, 11, 27) - date(2021, 4, 2)).days + 1)
        self.assertGreater(report["results"]["long_short"]["direction_changes"], 0)
        self.assertEqual(set(report["informational_2024_2026"]), {"long_short", "buy_and_hold"})
        self.assertFalse(report["safety"]["exchange_orders_submitted"])
        # Every archive used is listed with its verified SHA-256.
        self.assertTrue(all(len(item["sha256"]) == 64 for item in report["provenance"]))

    def test_missing_listing_month_is_blocked_not_searched(self):
        code, report = self.run_main(SolSource(drop=kline_url("SOLUSDT", 2020, 9)))
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertNotIn("decision", report)

    def test_missing_funding_month_in_exam_is_blocked(self):
        code, report = self.run_main(SolSource(drop=funding_url("SOLUSDT", 2023, 5)))
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "BLOCKED")

    def test_funding_before_the_exam_is_not_needed(self):
        code, report = self.run_main(SolSource(drop=funding_url("SOLUSDT", 2020, 10)))
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "COMPLETED")

    def test_requires_explicit_single_evaluation_confirmation(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True), \
                patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                exam.main(["--output", str(Path(directory) / "x.json"), "--confirm-single-evaluation"],
                          fetch=SolSource())

    def test_markdown_reports_decision_and_gates(self):
        _, report = self.run_main(SolSource())
        text = exam.markdown(report)
        self.assertIn(exam.EXAM_ID, text)
        self.assertIn("## Decision: **", text)
        self.assertIn("| ledger_reconciled |", text)
        self.assertIn("Informational only", text)


if __name__ == "__main__":
    unittest.main()


class SolArchiveGapTests(unittest.TestCase):
    def source_with_truncated_february(self, daily=True):
        source = SolSource()
        # Rebuild 2022-02 monthly klines with only 25 rows (as Binance published it).
        url = kline_url("SOLUSDT", 2022, 2)
        index = (date(2022, 2, 1) - date(2020, 9, 14)).days
        name = url.rsplit("/", 1)[-1]
        archive = zipped(name.replace(".zip", ".csv"), wave_klines(date(2022, 2, 1), 25, index))
        source.files[url] = archive
        source.files[url + ".CHECKSUM"] = f"{hashlib.sha256(archive).hexdigest()}  {name}\n".encode()
        if daily:
            from services.binance_vision_data import daily_kline_url
            for offset, day in enumerate((date(2022, 2, 26), date(2022, 2, 27), date(2022, 2, 28))):
                durl = daily_kline_url("SOLUSDT", day)
                dname = durl.rsplit("/", 1)[-1]
                darchive = zipped(dname.replace(".zip", ".csv"), wave_klines(day, 1, index + 25 + offset))
                source.files[durl] = darchive
                source.files[durl + ".CHECKSUM"] = f"{hashlib.sha256(darchive).hexdigest()}  {dname}\n".encode()
        return source

    def test_missing_monthly_days_come_from_verified_daily_archives(self):
        code, report = SolExamTests.run_main(self, self.source_with_truncated_february())
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "COMPLETED")
        self.assertEqual(report["daily_archive_days"], ["2022-02-26", "2022-02-27", "2022-02-28"])
        self.assertTrue(any("/daily/klines/SOLUSDT/1d/SOLUSDT-1d-2022-02-27.zip" in p["url"]
                            for p in report["provenance"]))
        self.assertIn("2022-02-26, 2022-02-27, 2022-02-28", exam.markdown(report))
        # Same result as with a complete monthly archive: nothing was interpolated.
        _, complete = SolExamTests.run_main(self, SolSource())
        self.assertEqual(report["results"]["long_short"]["metrics"]["final_equity"],
                         complete["results"]["long_short"]["metrics"]["final_equity"])

    def test_day_missing_from_both_archives_is_blocked(self):
        code, report = SolExamTests.run_main(self, self.source_with_truncated_february(daily=False))
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "BLOCKED")

    def test_complete_archives_use_no_daily_files(self):
        _, report = SolExamTests.run_main(self, SolSource())
        self.assertEqual(report["daily_archive_days"], [])
