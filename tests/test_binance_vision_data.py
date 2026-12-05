from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import io
import unittest
import zipfile

from backend.services.binance_vision_data import (
    VisionDataError,
    funding_url,
    kline_url,
    load_symbol_history,
    parse_funding_csv,
    parse_kline_csv,
    verify_checksum,
)

DAY = 86_400_000


def ms(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def zipped(name, text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr(name, text)
    return buffer.getvalue()


def kline_text(start, days, header=True):
    lines = ["open_time,open,high,low,close,volume,close_time,quote_volume,count,"
             "taker_buy_volume,taker_buy_quote_volume,ignore"] if header else []
    for offset in range(days):
        t = ms(start) + offset * DAY
        lines.append(f"{t},100,110,90,105,1,{t + DAY - 1},1,1,1,1,0")
    return "\n".join(lines) + "\n"


def funding_text(start, days):
    lines = ["calc_time,funding_interval_hours,last_funding_rate"]
    for offset in range(days):
        for hour in (0, 8, 16):
            lines.append(f"{ms(start) + offset * DAY + hour * 3_600_000},8,0.0001")
    return "\n".join(lines) + "\n"


class FakeVision:
    def __init__(self, symbol, months):
        self.files = {}
        for year, month, days in months:
            start = date(year, month, 1)
            for url, text in ((kline_url(symbol, year, month), kline_text(start, days)),
                              (funding_url(symbol, year, month), funding_text(start, days))):
                name = url.rsplit("/", 1)[-1]
                archive = zipped(name.replace(".zip", ".csv"), text)
                self.files[url] = archive
                self.files[url + ".CHECKSUM"] = (
                    f"{hashlib.sha256(archive).hexdigest()}  {name}\n".encode()
                )

    def __call__(self, url):
        if url not in self.files:
            raise VisionDataError(f"Descarga fallida (404): {url}")
        return self.files[url]


class VisionDataTests(unittest.TestCase):
    def test_loads_verified_contiguous_history_with_provenance(self):
        fetch = FakeVision("BTCUSDT", [(2024, 1, 31), (2024, 2, 29)])
        data = load_symbol_history("BTCUSDT", date(2024, 1, 1), date(2024, 2, 29), fetch)
        self.assertEqual(len(data["candles"]), 60)
        self.assertEqual(len(data["funding"]), 180)
        self.assertEqual(data["candles"][0].close, Decimal("105"))
        self.assertIsInstance(data["funding"][0].rate, Decimal)
        self.assertEqual(len(data["provenance"]), 4)
        self.assertTrue(all(len(item["sha256"]) == 64 for item in data["provenance"]))

    def test_only_requested_months_are_downloaded(self):
        fetch = FakeVision("ETHUSDT", [(2024, 1, 31), (2024, 2, 29)])
        requested = []

        def tracking(url):
            requested.append(url)
            return fetch(url)

        load_symbol_history("ETHUSDT", date(2024, 1, 1), date(2024, 1, 31), tracking)
        self.assertTrue(all("2024-01" in url for url in requested))

    def test_checksum_mismatch_fails_closed(self):
        fetch = FakeVision("BTCUSDT", [(2024, 1, 31)])
        url = kline_url("BTCUSDT", 2024, 1)
        fetch.files[url] = zipped("x.csv", kline_text(date(2024, 1, 1), 31))
        with self.assertRaisesRegex(VisionDataError, "Checksum"):
            load_symbol_history("BTCUSDT", date(2024, 1, 1), date(2024, 1, 31), fetch)

    def test_checksum_for_another_file_is_rejected(self):
        url = kline_url("BTCUSDT", 2024, 1)
        archive = b"data"
        text = f"{hashlib.sha256(archive).hexdigest()}  ETHUSDT-1d-2024-01.zip"
        with self.assertRaisesRegex(VisionDataError, "formato"):
            verify_checksum(archive, text, url)

    def test_missing_month_fails_closed(self):
        fetch = FakeVision("BTCUSDT", [(2024, 1, 31)])
        with self.assertRaisesRegex(VisionDataError, "404"):
            load_symbol_history("BTCUSDT", date(2024, 1, 1), date(2024, 2, 29), fetch)

    def test_gap_in_daily_candles_fails_closed(self):
        fetch = FakeVision("BTCUSDT", [(2024, 1, 30)])
        with self.assertRaisesRegex(VisionDataError, "no llega"):
            load_symbol_history("BTCUSDT", date(2024, 1, 1), date(2024, 1, 31), fetch)

    def test_day_without_funding_fails_closed(self):
        fetch = FakeVision("BTCUSDT", [(2024, 1, 31)])
        url = funding_url("BTCUSDT", 2024, 1)
        name = url.rsplit("/", 1)[-1]
        archive = zipped("f.csv", funding_text(date(2024, 1, 1), 30))
        fetch.files[url] = archive
        fetch.files[url + ".CHECKSUM"] = f"{hashlib.sha256(archive).hexdigest()}  {name}".encode()
        with self.assertRaisesRegex(VisionDataError, "sin funding"):
            load_symbol_history("BTCUSDT", date(2024, 1, 1), date(2024, 1, 31), fetch)

    def test_kline_parser_accepts_headerless_and_microseconds(self):
        t = ms(date(2025, 3, 1))
        candles = parse_kline_csv(f"{t * 1000},1,2,0.5,1.5,1,0,0,0,0,0,0\n", "u")
        self.assertEqual(candles[0].open_time, t)
        self.assertEqual(len(parse_kline_csv(kline_text(date(2024, 1, 1), 2, header=False), "u")), 2)

    def test_kline_parser_rejects_bad_values(self):
        t = ms(date(2024, 1, 1))
        for row in (f"{t},100,90,95,99,1", f"{t},nan,110,90,100,1",
                    f"{t},0,110,90,100,1", f"{t + 5},100,110,90,100,1", f"{t},100,110"):
            with self.subTest(row=row), self.assertRaises(VisionDataError):
                parse_kline_csv(row + "\n", "u")

    def test_funding_parser_rejects_unknown_header_and_implausible_rate(self):
        with self.assertRaisesRegex(VisionDataError, "Cabecera"):
            parse_funding_csv("time,rate,extra\n1,0.1,2\n", "u")
        with self.assertRaisesRegex(VisionDataError, "rango"):
            parse_funding_csv("calc_time,funding_interval_hours,last_funding_rate\n1704067200000,8,0.5\n", "u")

    def test_unregistered_symbol_is_rejected(self):
        with self.assertRaises(VisionDataError):
            kline_url("DOGEUSDT", 2024, 1)


if __name__ == "__main__":
    unittest.main()
