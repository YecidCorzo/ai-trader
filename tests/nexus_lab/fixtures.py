"""Offline fixtures that mimic Binance spot API rows and data.binance.vision archives."""
from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import date, datetime, timedelta, timezone

DAY_MS = 86_400_000


def day_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def daily_rows(start: date, end: date, *, base: float = 40000.0, micro: bool = False) -> list:
    """Binance-shaped daily kline rows with decimal strings (12 columns)."""
    rows, day, i = [], start, 0
    while day <= end:
        t = day_ms(day)
        close = base + i * 10.5
        open_time, close_time = (t * 1000, (t + DAY_MS - 1) * 1000) if micro else (t, t + DAY_MS - 1)
        rows.append([open_time, f"{close - 5:.2f}", f"{close + 20:.2f}", f"{close - 30:.2f}", f"{close:.2f}",
                     f"{1000 + i}.125", close_time, f"{(1000 + i) * close:.4f}", 5000 + i, f"{500 + i}.5",
                     f"{(500 + i) * close:.4f}", "0"])
        day += timedelta(days=1)
        i += 1
    return rows


class FakeSpotService:
    """Stands in for MarketService: returns the most recent ``limit`` closed daily rows."""

    rows: list = []

    def __init__(self, symbol):
        self.symbol = symbol

    def get_candles(self, interval="5m", limit=100, closed_only=False):
        assert closed_only is True and interval == "1d"
        return [list(r) for r in FakeSpotService.rows[-limit:]]


def csv_text(rows, header=None) -> str:
    lines = [",".join(header)] if header else []
    lines += [",".join(str(cell) for cell in row) for row in rows]
    return "\n".join(lines) + "\n"


def zip_bytes(name: str, text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
        bundle.writestr(info, text)
    return buffer.getvalue()


class FakeVision:
    """URL → bytes, with published .CHECKSUM files, like data.binance.vision."""

    def __init__(self):
        self.files: dict = {}
        self.requests: list = []

    def publish(self, url: str, csv_name: str, text: str, *, corrupt_checksum: bool = False) -> None:
        archive = zip_bytes(csv_name, text)
        digest = hashlib.sha256(archive).hexdigest()
        if corrupt_checksum:
            digest = "0" * 64
        self.files[url] = archive
        self.files[url + ".CHECKSUM"] = f"{digest}  {url.rsplit('/', 1)[-1]}\n".encode()

    def __call__(self, url: str) -> bytes:
        self.requests.append(url)
        if url not in self.files:
            from services.binance_vision_data import NotPublishedError
            raise NotPublishedError(f"Descarga fallida (404): {url}")
        return self.files[url]


KLINE_HEADER = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume", "count",
                "taker_buy_volume", "taker_buy_quote_volume", "ignore"]


def publish_perp_month(vision: FakeVision, symbol: str, year: int, month: int, *, header: bool = True,
                       micro: bool = False, funding_every_hours: int = 8, corrupt_checksum: bool = False):
    from services.binance_vision_data import funding_url, kline_url
    first = date(year, month, 1)
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1))
    rows = daily_rows(first, last, base=40000.0 + month * 100, micro=micro)
    vision.publish(kline_url(symbol, year, month), f"{symbol}-1d-{year:04d}-{month:02d}.csv",
                   csv_text(rows, KLINE_HEADER if header else None), corrupt_checksum=corrupt_checksum)
    events, t = [], day_ms(first)
    while t < day_ms(last) + DAY_MS:
        events.append([t, funding_every_hours, f"{0.0001 + (t // 3_600_000 % 7) * 0.00001:.8f}"])
        t += funding_every_hours * 3_600_000
    vision.publish(funding_url(symbol, year, month), f"{symbol}-fundingRate-{year:04d}-{month:02d}.csv",
                   csv_text(events, ["calc_time", "funding_interval_hours", "last_funding_rate"]))


def manifest_fields(records: list, *, kind: str = "dataset", provenance: dict | None = None) -> dict:
    """Valid manifest fields for SnapshotStore.write in tests."""
    return {
        "kind": kind,
        "dataset": {"source": "test_source", "venue": "binance", "instrument_type": "spot", "symbol": "BTCUSDT",
                    "interval": "1d", "period_start": "2024-01-01", "period_end": "2024-01-31"},
        "provenance": provenance or {"endpoint": "test"},
        "quality": {"ok": kind == "dataset" and bool(records), "rows": len(records)},
        "nexus_version": "test", "code_commit": "test", "stored_at": "2026-12-12T00:00:00Z",
    }
