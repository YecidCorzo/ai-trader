import calendar
from datetime import date
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_trend_ls_v1_forward as forward
from services.binance_vision_data import NotPublishedError, VisionDataError, daily_kline_url
from tests.test_binance_vision_data import FakeVision, funding_text, kline_text, zipped


class ForwardSource:
    """Monthly archives through 2026-10; 2026-11 monthly klines+funding; December only as daily klines."""

    def __init__(self, last_daily=date(2026, 12, 3), november_monthly=True, november_funding=True):
        self.files = {}
        for symbol in ("BTCUSDT", "ETHUSDT"):
            months = []
            year, month = 2020, 1
            while (year, month) <= (2026, 10):
                months.append((year, month, calendar.monthrange(year, month)[1]))
                month += 1
                if month == 13:
                    year, month = year + 1, 1
            self.files.update(FakeVision(symbol, months).files)
            if november_monthly or november_funding:
                november = FakeVision(symbol, [(2026, 11, 30)]).files
                for url, data in november.items():
                    is_funding = "fundingRate" in url
                    if (is_funding and november_funding) or (not is_funding and november_monthly):
                        self.files[url] = data
            if not november_monthly:
                self._daily(symbol, date(2026, 11, 1), date(2026, 11, 30))
            self._daily(symbol, date(2026, 12, 1), last_daily)

    def _daily(self, symbol, first, last):
        day = first
        while day <= last:
            url = daily_kline_url(symbol, day)
            name = url.rsplit("/", 1)[-1]
            archive = zipped(name.replace(".zip", ".csv"), kline_text(day, 1))
            self.files[url] = archive
            self.files[url + ".CHECKSUM"] = f"{hashlib.sha256(archive).hexdigest()}  {name}".encode()
            day = date.fromordinal(day.toordinal() + 1)

    def __call__(self, url):
        if url not in self.files:
            raise NotPublishedError(f"Descarga fallida (404): {url}")
        return self.files[url]


class ForwardRecordTests(unittest.TestCase):
    def run_main(self, source, today):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "forward.json"
            with patch("builtins.print"):
                code = forward.main(["--output", str(output)], fetch=source, today=today)
            return code, json.loads(output.read_text(encoding="utf-8"))

    def test_record_uses_daily_files_and_lists_missing_funding(self):
        code, report = self.run_main(ForwardSource(), date(2026, 12, 4))
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "COMPLETED")
        self.assertEqual(report["data_through_close_of"], "2026-12-03")
        self.assertEqual(report["forward"]["days"], 3)
        self.assertEqual(report["funding_missing_months"]["BTCUSDT"], ["2026-12"])
        self.assertEqual(set(report["forward"]["reconciliation"].values()), {"RECONCILED"})
        self.assertIn(report["degradation"]["status"], {"OK", "WARN", "REDUCE", "HALT"})
        for signal in report["signals"].values():
            self.assertIn(signal["direction"], {"LONG", "SHORT"})
        self.assertFalse(report["safety"]["live_trading_authorized"])

    def test_unpublished_monthly_klines_fall_back_to_daily_files(self):
        code, report = self.run_main(ForwardSource(november_monthly=False), date(2026, 12, 4))
        self.assertEqual(code, 0)
        self.assertEqual(report["forward"]["days"], 3)

    def test_yesterday_not_yet_published_uses_the_day_before(self):
        code, report = self.run_main(ForwardSource(last_daily=date(2026, 12, 2)), date(2026, 12, 4))
        self.assertEqual(code, 0)
        self.assertEqual(report["data_through_close_of"], "2026-12-02")

    def test_stale_data_blocks(self):
        code, report = self.run_main(ForwardSource(last_daily=date(2026, 12, 1)), date(2026, 12, 9))
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("últimos 3 días", report["error"])

    def test_old_missing_funding_blocks(self):
        source = ForwardSource()
        url = next(u for u in source.files if "fundingRate/BTCUSDT/BTCUSDT-fundingRate-2025-03.zip" in u
                   and not u.endswith("CHECKSUM"))
        del source.files[url]
        code, report = self.run_main(source, date(2026, 12, 4))
        self.assertEqual(code, 1)
        self.assertIn("antiguos", report["error"])


if __name__ == "__main__":
    unittest.main()
