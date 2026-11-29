import copy
from datetime import date, timedelta, datetime, timezone
from decimal import Decimal, localcontext
import math
import unittest
from unittest.mock import patch

from backend.services import trend_long_short as tls
from backend.services.binance_vision_data import DailyCandle, FundingEvent

DAY = 86_400_000
START = date(2021, 1, 1)


def ms(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def make_candles(closes, start=START, spread=Decimal("0.01")):
    candles = []
    previous = Decimal(str(closes[0]))
    for offset, value in enumerate(closes):
        close = Decimal(str(value))
        open_ = previous
        high = max(open_, close) * (1 + spread)
        low = min(open_, close) * (1 - spread)
        candles.append(DailyCandle(ms(start + timedelta(days=offset)), open_, high, low, close))
        previous = close
    return candles


def make_funding(candles, rate="0.0001"):
    return [FundingEvent(c.open_time + hour * 3_600_000, Decimal(rate))
            for c in candles for hour in (0, 8, 16)]


def up_then_down(up=320, down=200):
    values = [100 * (1.004 ** i) * (1 + 0.01 * math.sin(i)) for i in range(up)]
    peak = values[-1]
    values += [peak * (0.995 ** i) * (1 + 0.01 * math.sin(i)) for i in range(1, down + 1)]
    return [round(v, 6) for v in values]


def day_of(candles, index):
    return datetime.fromtimestamp(candles[index].open_time / 1000, timezone.utc).date()


class SignalTests(unittest.TestCase):
    def test_votes_follow_trend(self):
        rising = [Decimal(100 + i) for i in range(260)]
        falling = [Decimal(400 - i) for i in range(260)]
        self.assertEqual(tls.trend_signal(rising, 259).votes, (1, 1, 1))
        self.assertEqual(tls.trend_signal(rising, 259).direction, 1)
        self.assertEqual(tls.trend_signal(falling, 259).direction, -1)

    def test_volatility_matches_independent_float_calculation(self):
        closes = [Decimal(str(round(100 * (1 + 0.02 * math.sin(i)), 6))) for i in range(260)]
        signal = tls.trend_signal(closes, 259)
        returns = [math.log(float(closes[k]) / float(closes[k - 1])) for k in range(230, 260)]
        mean = sum(returns) / 30
        expected = math.sqrt(sum((r - mean) ** 2 for r in returns) / 29) * math.sqrt(365)
        self.assertAlmostEqual(float(signal.annual_vol), expected, places=12)
        with localcontext(tls._CONTEXT):
            self.assertEqual(signal.leverage, min(Decimal("1"), Decimal("0.20") / signal.annual_vol))

    def test_insufficient_warmup_fails_closed(self):
        with self.assertRaises(tls.TrendSimulationError):
            tls.trend_signal([Decimal(1)] * 150, 149)

    def test_signal_has_no_look_ahead(self):
        candles = make_candles(up_then_down())
        changed = copy.deepcopy(candles)
        for i in range(400, len(changed)):
            c = changed[i]
            changed[i] = DailyCandle(c.open_time, c.open * 3, c.high * 3, c.low * 3, c.close * 3)
        closes_a = [c.close for c in candles]
        closes_b = [c.close for c in changed]
        for index in range(210, 400):
            self.assertEqual(tls.trend_signal(closes_a, index), tls.trend_signal(closes_b, index))


class SleeveTests(unittest.TestCase):
    def setUp(self):
        self.candles = make_candles(up_then_down())
        self.funding = make_funding(self.candles)
        self.start, self.end = day_of(self.candles, 210), day_of(self.candles, len(self.candles) - 1)

    def run_sleeve(self, decider, funding=None, candles=None):
        candles = candles or self.candles
        return tls.simulate_sleeve(candles, self.funding if funding is None else funding,
                                   self.start, day_of(candles, len(candles) - 1),
                                   Decimal("5000"), decider)

    def test_long_short_flips_and_reconciles(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        quantities = [Decimal(row["quantity"]) for row in ledger["daily"]]
        self.assertTrue(any(q > 0 for q in quantities))
        self.assertTrue(any(q < 0 for q in quantities))
        self.assertGreaterEqual(ledger["direction_changes"], 1)
        self.assertEqual(tls.reconcile_sleeve_ledger(ledger, self.candles, self.funding)["status"],
                         "RECONCILED")

    def test_fills_use_next_open_with_adverse_slippage_and_fee(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        by_day = {str(day_of(self.candles, i)): c for i, c in enumerate(self.candles)}
        fills = [e for e in ledger["events"] if e["type"] == "fill"]
        self.assertTrue(fills)
        for event in fills:
            candle, delta = by_day[event["day"]], Decimal(event["quantity_delta"])
            factor = Decimal("1.0005") if delta > 0 else Decimal("0.9995")
            self.assertEqual(Decimal(event["price"]), candle.open * factor)
            with localcontext(tls._CONTEXT):
                expected_fee = abs(delta) * Decimal(event["price"]) * Decimal("0.001")
            self.assertEqual(Decimal(event["fee"]), expected_fee)
        first_signal = ledger["signals"][0]["decision_day"]
        self.assertEqual(first_signal, str(day_of(self.candles, 209)))
        self.assertEqual(fills[0]["day"], str(self.start))

    def test_leverage_never_exceeds_one_at_decision(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        closes = {row["day"]: Decimal(row["close"]) for row in ledger["daily"]}
        equity = {row["day"]: Decimal(row["equity"]) for row in ledger["daily"]}
        for signal in ledger["signals"][1:]:
            notional = abs(Decimal(signal["target_quantity"])) * closes[signal["decision_day"]]
            self.assertLessEqual(notional, equity[signal["decision_day"]] * Decimal("1.0000000001"))

    def test_positive_funding_is_paid_by_longs_and_received_by_shorts(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        for event in (e for e in ledger["events"] if e["type"] == "funding"):
            quantity, amount = Decimal(event["quantity"]), Decimal(event["amount"])
            if quantity > 0:
                self.assertGreater(amount, 0)
            elif quantity < 0:
                self.assertLess(amount, 0)

    def test_long_flat_variant_never_shorts(self):
        ledger = self.run_sleeve(tls.trend_decider(False))
        self.assertTrue(all(Decimal(row["quantity"]) >= 0 for row in ledger["daily"]))
        self.assertEqual(ledger["direction_changes"], 0)
        self.assertGreaterEqual(ledger["exposure_changes"], 1)

    def test_buy_and_hold_trades_once(self):
        ledger = self.run_sleeve(tls.buy_and_hold_decider())
        self.assertEqual(len([e for e in ledger["events"] if e["type"] == "fill"]), 1)

    def test_short_is_liquidated_when_price_doubles(self):
        # Slow, low-volatility decline -> SHORT at the 1.0x cap, then a day whose
        # high is more than double the entry price.
        values = [Decimal("400") * Decimal("0.999") ** i for i in range(240)]
        candles = make_candles(values, spread=Decimal("0.0005"))
        last = candles[-1]
        candles.append(DailyCandle(last.open_time + DAY, last.close, last.close * Decimal("2.2"),
                                   last.close, last.close * Decimal("1.5")))
        candles.append(DailyCandle(last.open_time + 2 * DAY, last.close * Decimal("1.5"),
                                   last.close * Decimal("1.6"), last.close * Decimal("1.4"),
                                   last.close * Decimal("1.5")))
        funding = make_funding(candles, "0")
        ledger = tls.simulate_sleeve(candles, funding, day_of(candles, 220), day_of(candles, len(candles) - 1),
                                     Decimal("5000"), tls.trend_decider(True))
        self.assertLess(Decimal(ledger["daily"][-4]["quantity"]), 0)
        self.assertTrue(ledger["liquidated"])
        self.assertEqual(Decimal(ledger["daily"][-1]["equity"]), 0)
        self.assertEqual(Decimal(ledger["daily"][-1]["quantity"]), 0)
        self.assertEqual(tls.reconcile_sleeve_ledger(ledger, candles, funding)["status"], "RECONCILED")
        tampered = copy.deepcopy(ledger)
        last_day = tampered["daily"][-1]["day"]
        open_price = candles[-1].open * Decimal("1.0005")
        tampered["events"].append({"day": last_day, "type": "fill", "quantity_delta": "0",
                                   "price": str(open_price), "fee": "0",
                                   "from_quantity": "0", "to_quantity": "0"})
        with self.assertRaisesRegex(tls.TrendSimulationError, "liquidación"):
            tls.reconcile_sleeve_ledger(tampered, candles, funding)

    def test_final_day_is_valued_at_net_liquidation(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        last = ledger["daily"][-1]
        quantity, close = Decimal(last["quantity"]), Decimal(last["close"])
        mark = Decimal(last["cash"]) + quantity * close
        self.assertLess(Decimal(last["equity"]), mark)

    def test_reconciliation_detects_tampering(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        mutations = []

        def fee(l):
            e = next(e for e in l["events"] if e["type"] == "fill"); e["fee"] = str(Decimal(e["fee"]) / 2)
        def funding_amount(l):
            e = next(e for e in l["events"] if e["type"] == "funding" and Decimal(e["amount"]) != 0)
            e["amount"] = "0"
        def equity(l):
            l["daily"][50]["equity"] = str(Decimal(l["daily"][50]["equity"]) + 1)
        def price(l):
            e = next(e for e in l["events"] if e["type"] == "fill"); e["price"] = str(Decimal(e["price"]) * Decimal("0.999"))
        def dropped(l):
            l["events"] = [e for e in l["events"] if e["type"] != "funding"]
        def fake_rate(l):
            e = next(e for e in l["events"] if e["type"] == "funding"); e["rate"] = "-0.0001"
        mutations = [fee, funding_amount, equity, price, dropped, fake_rate]
        for mutate in mutations:
            tampered = copy.deepcopy(ledger)
            mutate(tampered)
            with self.subTest(mutation=mutate.__name__), self.assertRaises(tls.TrendSimulationError):
                tls.reconcile_sleeve_ledger(tampered, self.candles, self.funding)

    def test_reconciliation_requires_every_funding_event_exactly_once(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        zero = [i for i, e in enumerate(ledger["events"])
                if e["type"] == "funding" and Decimal(e["amount"]) == 0]
        self.assertTrue(zero, "expected a zero-amount funding event while flat")
        omitted = copy.deepcopy(ledger)
        del omitted["events"][zero[0]]
        duplicated = copy.deepcopy(ledger)
        duplicated["events"].insert(zero[0], copy.deepcopy(ledger["events"][zero[0]]))
        for tampered in (omitted, duplicated):
            with self.assertRaisesRegex(tls.TrendSimulationError, "uno a uno"):
                tls.reconcile_sleeve_ledger(tampered, self.candles, self.funding)

    def test_reconciliation_rejects_reordered_events(self):
        ledger = self.run_sleeve(tls.trend_decider(True))
        day = ledger["events"][[e["type"] for e in ledger["events"]].index("fill")]["day"]
        tampered = copy.deepcopy(ledger)
        same_day = [e for e in tampered["events"] if e["day"] == day]
        others = [e for e in tampered["events"] if e["day"] != day]
        tampered["events"] = others + list(reversed(same_day))
        with self.assertRaises(tls.TrendSimulationError):
            tls.reconcile_sleeve_ledger(tampered, self.candles, self.funding)

    def test_flips_with_inexact_quantities_still_reconcile(self):
        # Regression for real-data run 46198900018: previous + (target - previous)
        # differed from target in the last digit, breaking the funding replay.
        with localcontext(tls._CONTEXT):  # 34-digit targets, like the real signal
            targets = [Decimal(1) / Decimal(3), -Decimal(20) / Decimal(7),
                       Decimal("0.000123") / Decimal(11), -Decimal(10) / Decimal(13)]
        calls = {"n": 0}

        def decide(closes, index, equity, quantity):
            calls["n"] += 1
            return targets[calls["n"] % len(targets)], None

        ledger = self.run_sleeve(decide, funding=make_funding(self.candles, "0.00012359"))
        self.assertGreater(len([e for e in ledger["events"] if e["type"] == "fill"]), 50)
        self.assertEqual(tls.reconcile_sleeve_ledger(
            ledger, self.candles, make_funding(self.candles, "0.00012359"))["status"], "RECONCILED")

    def test_missing_warmup_fails_closed(self):
        with self.assertRaisesRegex(tls.TrendSimulationError, "calentamiento"):
            tls.simulate_sleeve(self.candles, self.funding, day_of(self.candles, 100), self.end,
                                Decimal("5000"), tls.trend_decider(True))


class MetricsAndGatesTests(unittest.TestCase):
    def test_metrics_match_independent_calculation(self):
        curve = [Decimal(v) for v in ("5100", "5000", "5300", "5200")]
        sleeve = {"daily": [{"day": f"2024-01-0{i + 1}", "equity": str(v)} for i, v in enumerate(curve)]}
        zero = {"daily": [{"day": f"2024-01-0{i + 1}", "equity": "5000"} for i in range(4)]}
        metrics = tls.portfolio_metrics([sleeve, zero], Decimal("10000"))
        totals = [10000.0] + [float(v) + 5000 for v in curve]
        returns = [totals[i] / totals[i - 1] - 1 for i in range(1, 5)]
        mean = sum(returns) / 4
        std = math.sqrt(sum((r - mean) ** 2 for r in returns) / 3)
        self.assertAlmostEqual(float(metrics["sharpe"]), mean / std * math.sqrt(365), places=10)
        self.assertAlmostEqual(float(metrics["max_drawdown"]), (10100 - 10000) / 10100, places=12)
        self.assertAlmostEqual(float(metrics["net_return"]), 0.02, places=12)

    def _metrics(self, **overrides):
        base = {"net_return": "0.30", "sharpe": "0.9", "max_drawdown": "0.20",
                "yearly_returns": {"2024": "0.1", "2025": "0.2", "2026": "-0.05"}}
        base.update(overrides)
        return base

    def test_go_requires_every_gate(self):
        benchmark = {"net_return": "0.5", "sharpe": "0.8", "max_drawdown": "0.40", "yearly_returns": {}}
        self.assertEqual(tls.evaluate_gates(self._metrics(), benchmark, 12, True)["decision"], "GO")
        failing = [
            (self._metrics(net_return="-0.01"), 12, True),
            (self._metrics(sharpe="0.49"), 12, True),
            (self._metrics(sharpe="0.7"), 12, True),
            (self._metrics(max_drawdown="0.31"), 12, True),
            (self._metrics(), 9, True),
            (self._metrics(yearly_returns={"2024": "0.1", "2025": "-0.2", "2026": "-0.05"}), 12, True),
            (self._metrics(), 12, False),
            (self._metrics(sharpe=None), 12, True),
        ]
        for metrics, changes, reconciled in failing:
            with self.subTest(metrics=metrics, changes=changes, reconciled=reconciled):
                result = tls.evaluate_gates(metrics, benchmark, changes, reconciled)
                self.assertEqual(result["decision"], "NO_GO")
                self.assertFalse(result["live_trading_authorized"])


class SegmentTests(unittest.TestCase):
    def test_development_run_is_informational_and_reconciled(self):
        candles_btc = make_candles(up_then_down(), start=date(2020, 1, 1))
        candles_eth = make_candles([v * 0.05 for v in up_then_down()], start=date(2020, 1, 1))
        histories = {
            "BTCUSDT": {"candles": candles_btc, "funding": make_funding(candles_btc)},
            "ETHUSDT": {"candles": candles_eth, "funding": make_funding(candles_eth, "-0.0001")},
        }
        segment = (day_of(candles_btc, 210), day_of(candles_btc, len(candles_btc) - 1))
        with patch.dict(tls.SEGMENTS, {"development": segment}):
            report = tls.run_segment(histories, "development")
        self.assertTrue(report["decision"]["decision"].startswith("INFORMATIONAL_"))
        for result in report["results"].values():
            for item in result["reconciliation"].values():
                self.assertEqual(item["status"], "RECONCILED")
        self.assertEqual(report["config_id"], tls.CONFIG_ID)

    def test_universe_is_fixed(self):
        with self.assertRaisesRegex(tls.TrendSimulationError, "universo"):
            tls.run_segment({"BTCUSDT": {}}, "development")


if __name__ == "__main__":
    unittest.main()
