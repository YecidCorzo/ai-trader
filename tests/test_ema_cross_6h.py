"""Tests for the pre-registered EMA cross 6h v1 experiment (PAPER research)."""

import calendar
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import run_ema_cross_6h_v1 as runner
from services.binance_vision_data import FundingEvent, VisionDataError, funding_url
from services.binance_vision_intraday import (
    BAR_MS, Bar, kline_6h_url, load_symbol_history_6h, parse_6h_kline_csv, validate_bar_series,
)
from services.ema_cross_6h import (
    CAPITAL, FEE_RATE, SEGMENTS, SLIPPAGE_RATE, WARMUP_BARS, EmaCrossSimulationError,
    buy_and_hold_decider, ema_cross_decider, ema_series, evaluate_gates, extract_trades,
    indicators, reconcile_sleeve_ledger, run_segment, simulate_sleeve,
)
from indicators.ema import calculate_ema_series

DAY = 86_400_000
HOUR = 3_600_000


def ms(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def wave(t_ms):
    """Deterministic 6h price path with swings large enough to produce crosses."""
    k = t_ms / BAR_MS
    return 100 * (1 + 0.25 * math.sin(k / 37.0) + 0.08 * math.sin(k / 5.3) + 0.0001 * k / 4)


def bars_from(start, days, price=wave):
    bars = []
    for i in range(days * 4):
        t = ms(start) + i * BAR_MS
        o, c = Decimal(f"{price(t):.4f}"), Decimal(f"{price(t + BAR_MS):.4f}")
        hi, lo = max(o, c) * Decimal("1.002"), min(o, c) * Decimal("0.998")
        bars.append(Bar(t, o, hi, lo, c))
    return bars


def funding_from(start, days, rate="0.0001"):
    return [FundingEvent(ms(start) + d * DAY + h * HOUR, Decimal(rate)) for d in range(days) for h in (0, 8, 16)]


def flat_bars(start, closes):
    """Bars whose open equals the previous close; used to steer the rules exactly."""
    bars, previous = [], Decimal(str(closes[0]))
    for i, close in enumerate(closes):
        c = Decimal(str(close))
        bars.append(Bar(ms(start) + i * BAR_MS, previous, max(previous, c), min(previous, c), c))
        previous = c
    return bars


def zipped(name, text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr(name, text)
    return buffer.getvalue()


def fake_fetch(last_year=2023, last_month=12, drop=None):
    files = {}
    for symbol in ("BTCUSDT", "ETHUSDT"):
        year, month = 2020, 1
        while (year, month) <= (last_year, last_month):
            days = calendar.monthrange(year, month)[1]
            start = date(year, month, 1)
            klines = ["open_time,open,high,low,close,volume,close_time,quote_volume,count,"
                      "taker_buy_volume,taker_buy_quote_volume,ignore"]
            for bar in bars_from(start, days):
                klines.append(f"{bar.open_time},{bar.open},{bar.high},{bar.low},{bar.close},1,"
                              f"{bar.open_time + BAR_MS - 1},1,1,1,1,0")
            funding = ["calc_time,funding_interval_hours,last_funding_rate"] + [
                f"{event.time},8,{event.rate}" for event in funding_from(start, days)]
            for url, lines in ((kline_6h_url(symbol, year, month), klines),
                               (funding_url(symbol, year, month), funding)):
                if (symbol, year, month) == drop and "klines" in url:
                    continue
                name = url.rsplit("/", 1)[-1]
                archive = zipped(name.replace(".zip", ".csv"), "\n".join(lines) + "\n")
                files[url] = archive
                files[url + ".CHECKSUM"] = f"{hashlib.sha256(archive).hexdigest()}  {name}\n".encode()
            month += 1
            if month == 13:
                year, month = year + 1, 1
    requested = []

    def fetch(url):
        requested.append(url)
        if url not in files:
            raise VisionDataError(f"Descarga fallida (404): {url}")
        return files[url]
    fetch.requested = requested
    return fetch


class LoaderTests(unittest.TestCase):
    def test_url_uses_the_6h_monthly_archive(self):
        self.assertTrue(kline_6h_url("BTCUSDT", 2024, 3).endswith(
            "/futures/um/monthly/klines/BTCUSDT/6h/BTCUSDT-6h-2024-03.zip"))
        with self.assertRaises(VisionDataError):
            kline_6h_url("DOGEUSDT", 2024, 3)

    def test_rejects_misaligned_candles_and_gaps(self):
        with self.assertRaises(VisionDataError):
            parse_6h_kline_csv(f"{ms(date(2024, 1, 1)) + HOUR},1,1,1,1,1\n", "u")
        bars = bars_from(date(2024, 1, 1), 2)
        with self.assertRaises(VisionDataError):
            validate_bar_series(bars[:3] + bars[4:], date(2024, 1, 1), date(2024, 1, 2), "X")
        with self.assertRaises(VisionDataError):
            validate_bar_series(bars[:-1], date(2024, 1, 1), date(2024, 1, 2), "X")
        validate_bar_series(bars, date(2024, 1, 1), date(2024, 1, 2), "X")

    def test_loads_verified_history_and_fails_closed_on_a_missing_month(self):
        data = load_symbol_history_6h("BTCUSDT", date(2020, 1, 1), date(2020, 2, 29), fetch_one := fake_fetch(2020, 2))
        self.assertEqual(len(data["candles"]), (31 + 29) * 4)
        self.assertEqual(len(data["funding"]), (31 + 29) * 3)
        self.assertEqual(len(data["provenance"]), 4)
        self.assertTrue(all(len(p["sha256"]) == 64 for p in data["provenance"]))
        self.assertTrue(fetch_one.requested)
        with self.assertRaises(VisionDataError):
            load_symbol_history_6h("BTCUSDT", date(2020, 1, 1), date(2020, 2, 29),
                                   fake_fetch(2020, 2, drop=("BTCUSDT", 2020, 2)))


class RuleTests(unittest.TestCase):
    def test_ema_matches_project_formula(self):
        closes = [Decimal(str(100 + (i % 7))) for i in range(300)]
        for period in (5, 13, 21, 55):
            expected = calculate_ema_series([float(c) for c in closes], period)
            self.assertAlmostEqual(float(ema_series(closes, period)[-1]), expected[-1], places=9)

    def steer(self, closes):
        """Rule decisions over a hand-made close series (flat at every step)."""
        closes = [Decimal(str(c)) for c in closes]
        return indicators(closes), closes

    def test_long_entry_needs_cross_up_below_ema55_and_short_mirrors_it(self):
        decide_ls, decide_lo = ema_cross_decider(True), ema_cross_decider(False)
        # Long drop then rebound: the 5/21 cross up happens below the EMA 55.
        ind, closes = self.steer([200] * 200 + [150] * 30 + [160] * 10)
        hits = [i for i in range(1, len(closes)) if decide_ls(ind, closes, i, CAPITAL, Decimal("0"))[0]]
        self.assertTrue(hits)
        target, info = decide_ls(ind, closes, hits[0], CAPITAL, Decimal("0"))
        self.assertGreater(target, 0)
        self.assertEqual(info["direction"], "LONG")
        self.assertEqual(target, CAPITAL / closes[hits[0]])
        # Rally then pullback: the cross down above the EMA 55 is SHORT, ignored by long-only.
        ind, closes = self.steer([100] * 200 + [150] * 30 + [140] * 10)
        hits = [i for i in range(1, len(closes)) if decide_ls(ind, closes, i, CAPITAL, Decimal("0"))[0]]
        self.assertLess(decide_ls(ind, closes, hits[0], CAPITAL, Decimal("0"))[0], 0)
        self.assertIsNone(decide_lo(ind, closes, hits[0], CAPITAL, Decimal("0"))[0])

    def test_cross_up_above_ema55_is_not_an_entry(self):
        decide = ema_cross_decider(True)
        ind, closes = self.steer([100] * 200 + [90] * 3 + [130] * 10)
        for i in range(1, len(closes)):
            target, info = decide(ind, closes, i, CAPITAL, Decimal("0"))
            if target is not None:
                self.assertEqual(info["direction"], "SHORT")

    def test_exit_order_target_then_stop_then_opposite_cross(self):
        decide = ema_cross_decider(True)
        e = {5: [Decimal("10")], 13: [Decimal("12")], 21: [Decimal("11")], 55: [Decimal("20")]}
        long_q = Decimal("1")
        # close >= EMA55 wins even though close < EMA13 is impossible here; check target.
        self.assertEqual(decide(e, [Decimal("21")], 0, CAPITAL, long_q)[1]["reason"], "target")
        self.assertEqual(decide(e, [Decimal("11.5")], 0, CAPITAL, long_q)[1]["reason"], "stop")
        e_cross = {5: [Decimal("10")], 13: [Decimal("11")], 21: [Decimal("10.5")], 55: [Decimal("20")]}
        self.assertEqual(decide(e_cross, [Decimal("12")], 0, CAPITAL, long_q)[1]["reason"], "opposite_cross")
        e_hold = {5: [Decimal("11")], 13: [Decimal("11")], 21: [Decimal("10.5")], 55: [Decimal("20")]}
        self.assertIsNone(decide(e_hold, [Decimal("12")], 0, CAPITAL, long_q)[0])
        short_q = Decimal("-1")
        e_s = {5: [Decimal("30")], 13: [Decimal("28")], 21: [Decimal("29")], 55: [Decimal("20")]}
        self.assertEqual(decide(e_s, [Decimal("19")], 0, CAPITAL, short_q)[1]["reason"], "target")
        self.assertEqual(decide(e_s, [Decimal("28.5")], 0, CAPITAL, short_q)[1]["reason"], "stop")


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.start, self.end = date(2020, 7, 1), date(2020, 9, 30)
        self.candles = bars_from(date(2020, 1, 1), 274)
        self.funding = funding_from(date(2020, 1, 1), 274)

    def run_ls(self):
        return simulate_sleeve(self.candles, self.funding, self.start, self.end,
                               Decimal("5000"), ema_cross_decider(True))

    def test_ledger_reconciles_and_trades_follow_the_rules(self):
        ledger = self.run_ls()
        self.assertEqual(reconcile_sleeve_ledger(ledger, self.candles, self.funding)["status"], "RECONCILED")
        self.assertEqual(len(ledger["bars"]), 92 * 4)
        self.assertEqual(len(ledger["daily"]), 92)
        self.assertGreaterEqual(len(ledger["trades"]), 2)
        fills = [e for e in ledger["events"] if e["type"] == "fill"]
        for fill in fills:
            self.assertTrue(Decimal(fill["from_quantity"]) == 0 or Decimal(fill["to_quantity"]) == 0)
        # Every fill happens at the open of the candle after its decision.
        decided = {d["decision_time"] for d in ledger["decisions"]}
        for fill in fills:
            t = datetime.strptime(fill["bar"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
            prev = datetime.fromtimestamp(t.timestamp() - BAR_MS / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
            self.assertIn(prev, decided)
        self.assertEqual({t["exit_reason"] for t in ledger["trades"]} -
                         {"target", "stop", "opposite_cross", "end_of_period", "liquidation"}, set())

    def test_trade_pnl_adds_up_to_the_equity_change(self):
        ledger = self.run_ls()
        total = sum(Decimal(t["net_pnl"]) for t in ledger["trades"])
        idle_funding = Decimal("0")  # flat sleeves pay zero funding
        final = Decimal(ledger["bars"][-1]["equity"])
        self.assertAlmostEqual(float(final - Decimal("5000")), float(total - idle_funding), places=6)

    def test_funding_at_bar_open_is_charged_before_the_fill(self):
        ledger = self.run_ls()
        events = ledger["events"]
        for i, event in enumerate(events):
            if event["type"] == "fill" and Decimal(event["from_quantity"]) == 0:
                same_bar_funding = [e for e in events if e["bar"] == event["bar"] and e["type"] == "funding"]
                for f in same_bar_funding:
                    t = datetime.strptime(event["bar"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
                    at_open = f["time"] == int(t.timestamp() * 1000)
                    self.assertEqual(Decimal(f["quantity"]) == 0, at_open)

    def test_reconciliation_detects_tampering(self):
        ledger = self.run_ls()
        fill = next(e for e in ledger["events"] if e["type"] == "fill")
        fill["fee"] = str(Decimal(fill["fee"]) / 2)
        with self.assertRaises(EmaCrossSimulationError):
            reconcile_sleeve_ledger(ledger, self.candles, self.funding)
        ledger = self.run_ls()
        ledger["events"] = [e for e in ledger["events"] if e["type"] != "funding" or e is not
                            next(x for x in ledger["events"] if x["type"] == "funding")]
        with self.assertRaises(EmaCrossSimulationError):
            reconcile_sleeve_ledger(ledger, self.candles, self.funding)

    def test_reversal_fill_is_rejected_by_reconciliation(self):
        ledger = self.run_ls()
        fill = next(e for e in ledger["events"] if e["type"] == "fill" and Decimal(e["from_quantity"]) != 0)
        fill["from_quantity"] = str(Decimal(fill["from_quantity"]) * 2)
        with self.assertRaises(EmaCrossSimulationError):
            reconcile_sleeve_ledger(ledger, self.candles, self.funding)

    def test_short_is_liquidated_when_price_doubles(self):
        # Rally, mild pullback (cross down above the EMA 55 -> SHORT), then the price more than doubles.
        closes = [100] * 200 + [150] * 30 + [140] * 3 + [300] * 7
        candles = flat_bars(date(2020, 1, 1), closes)
        days = len(closes) // 4
        start_day = date.fromordinal(date(2020, 1, 1).toordinal() + 50)
        end_day = date.fromordinal(date(2020, 1, 1).toordinal() + days - 1)
        funding = funding_from(date(2020, 1, 1), days, rate="0")
        ledger = simulate_sleeve(candles, funding, start_day, end_day, Decimal("5000"), ema_cross_decider(True))
        self.assertEqual(ledger["trades"][-1]["direction"], "SHORT")
        self.assertTrue(ledger["liquidated"])
        self.assertEqual(Decimal(ledger["bars"][-1]["equity"]), 0)
        self.assertEqual(ledger["trades"][-1]["exit_reason"], "liquidation")
        self.assertEqual(reconcile_sleeve_ledger(ledger, candles, funding)["status"], "RECONCILED")

    def test_requires_warm_up_and_full_coverage(self):
        with self.assertRaises(EmaCrossSimulationError):
            simulate_sleeve(self.candles, self.funding, date(2020, 1, 20), self.end,
                            Decimal("5000"), ema_cross_decider(True))
        with self.assertRaises(EmaCrossSimulationError):
            simulate_sleeve(self.candles[:-1], self.funding, self.start, self.end,
                            Decimal("5000"), ema_cross_decider(True))
        self.assertLess(WARMUP_BARS, 4 * 182)

    def test_buy_and_hold_enters_once(self):
        ledger = simulate_sleeve(self.candles, self.funding, self.start, self.end,
                                 Decimal("5000"), buy_and_hold_decider())
        self.assertEqual(len([e for e in ledger["events"] if e["type"] == "fill"]), 1)
        self.assertEqual(ledger["trades"][0]["exit_reason"], "end_of_period")


class GateTests(unittest.TestCase):
    def metrics(self, net, sharpe, dd, years):
        return {"net_return": net, "sharpe": sharpe, "max_drawdown": dd, "yearly_returns": years}

    def test_all_seven_gates_and_fail_closed(self):
        good = self.metrics("0.2", "0.8", "0.2", {"2024": "0.1", "2025": "-0.05", "2026": "0.1"})
        bh = self.metrics("-0.2", "0.1", "0.6", {"2024": "0.6", "2025": "-0.1", "2026": "-0.4"})
        self.assertEqual(evaluate_gates(good, bh, 30, True)["decision"], "GO")
        self.assertEqual(evaluate_gates(good, bh, 29, True)["decision"], "NO_GO")
        self.assertEqual(evaluate_gates(good, bh, 30, False)["decision"], "NO_GO")
        no_sharpe = dict(good, sharpe=None)
        self.assertEqual(evaluate_gates(no_sharpe, bh, 30, True)["decision"], "NO_GO")
        deep = dict(good, max_drawdown="0.46")  # > 0.75 x 0.6
        self.assertEqual(evaluate_gates(deep, bh, 30, True)["decision"], "NO_GO")
        one_year = dict(good, yearly_returns={"2024": "0.3", "2025": "-0.1", "2026": "-0.1"})
        self.assertEqual(evaluate_gates(one_year, bh, 30, True)["decision"], "NO_GO")
        self.assertFalse(evaluate_gates(good, bh, 30, True)["live_trading_authorized"])
        self.assertEqual(evaluate_gates(good, bh, 30, True)["criteria_total"], 7)


class SegmentAndRunnerTests(unittest.TestCase):
    def test_segments_match_the_pre_registration(self):
        self.assertEqual(SEGMENTS["development"], (date(2020, 7, 1), date(2023, 12, 31)))
        self.assertEqual(SEGMENTS["holdout"], (date(2024, 1, 1), date(2026, 11, 30)))
        self.assertEqual((FEE_RATE, SLIPPAGE_RATE, CAPITAL), (Decimal("0.001"), Decimal("0.0005"), Decimal("10000")))

    def test_run_segment_rejects_another_universe(self):
        with self.assertRaises(EmaCrossSimulationError):
            run_segment({"BTCUSDT": {}}, "development")

    def run_main(self, argv, fetch, env=None):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            with patch("builtins.print"), patch.dict(os.environ, env or {}, clear=False):
                code = runner.main(argv + ["--output", str(output)], fetch=fetch)
            report = json.loads(output.read_text())
            trades = output.with_suffix(".trades.md")
            return code, report, trades.read_text() if trades.exists() else None

    def test_development_run_completes_without_touching_holdout_data(self):
        fetch = fake_fetch(2023, 12)
        code, report, trades = self.run_main(["--segment", "development"], fetch)
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "COMPLETED")
        self.assertTrue(report["decision"]["decision"].startswith("INFORMATIONAL_"))
        self.assertFalse(any("2024-" in url for url in fetch.requested))
        for result in report["results"].values():
            self.assertTrue(all(r["status"] == "RECONCILED" for r in result["reconciliation"].values()))
        self.assertIn("| BTCUSDT |", trades)
        self.assertFalse(report["safety"]["exchange_orders_submitted"])

    def test_missing_data_blocks_the_run(self):
        code, report, _ = self.run_main(["--segment", "development"],
                                        fake_fetch(2023, 12, drop=("ETHUSDT", 2022, 5)))
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["decision"]["decision"], "NO_GO")

    def test_holdout_requires_both_confirmations(self):
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            runner.main(["--segment", "holdout", "--output", "/tmp/x.json"], fetch=fake_fetch())
        with patch("sys.stderr"), patch.dict(os.environ, {"AI_TRADER_HOLDOUT_CONFIRMED": "NO"}), \
                self.assertRaises(SystemExit):
            runner.main(["--segment", "holdout", "--confirm-single-holdout-evaluation",
                         "--output", "/tmp/x.json"], fetch=fake_fetch())


if __name__ == "__main__":
    unittest.main()
