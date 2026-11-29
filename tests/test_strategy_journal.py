from decimal import Decimal, localcontext
import random
import unittest

from backend.services import trend_long_short as tls
from backend.services.binance_vision_data import DailyCandle
from backend.services.strategy_journal import (
    build_trade_journal, cost_breakdown, evaluate_degradation, journal_markdown, loss_breakdown,
    serialize_journal,
)
from tests.test_trend_long_short import DAY, day_of, make_candles, make_funding, up_then_down


def run(candles, funding, decider, start_index=210):
    return tls.simulate_sleeve(candles, funding, day_of(candles, start_index),
                               day_of(candles, len(candles) - 1), Decimal("5000"), decider)


class TradeJournalTests(unittest.TestCase):
    def setUp(self):
        self.candles = make_candles(up_then_down(400, 300))
        self.funding = make_funding(self.candles)

    def test_segments_account_for_all_pnl_and_costs(self):
        ledger = run(self.candles, self.funding, tls.trend_decider(True))
        journal = build_trade_journal(ledger, self.candles, "BTCUSDT")
        self.assertGreaterEqual(len(journal), 2)
        with localcontext(tls._CONTEXT):
            total = Decimal(ledger["daily"][-1]["equity"]) - Decimal("5000")
            self.assertLess(abs(sum(s["net_pnl"] for s in journal) - total), Decimal("1e-20"))
            for segment in journal:
                self.assertEqual(segment["gross_pnl"],
                                 segment["net_pnl"] + segment["fees"] + segment["slippage"] + segment["funding"])
        directions = [s["direction"] for s in journal]
        self.assertTrue(all(a != b for a, b in zip(directions, directions[1:])))
        self.assertEqual(journal[-1]["exit_reason"], "end_of_period")
        self.assertTrue(all(s["exit_reason"] == "flip" for s in journal[:-1]))

    def test_end_of_period_exit_costs_are_attributed(self):
        # Review finding on #150: net-liquidation exit costs were hidden in gross P&L.
        ledger = run(self.candles, self.funding, tls.trend_decider(True))
        journal = build_trade_journal(ledger, self.candles, "BTCUSDT")
        last_row, last = ledger["daily"][-1], journal[-1]
        quantity, close = Decimal(last_row["quantity"]), Decimal(last_row["close"])
        self.assertNotEqual(quantity, 0)
        with localcontext(tls._CONTEXT):
            mark_equity = Decimal(last_row["cash"]) + quantity * close
            exit_cost = mark_equity - Decimal(last_row["equity"])
            exit_price = close * (1 - tls.SLIPPAGE_RATE if quantity > 0 else 1 + tls.SLIPPAGE_RATE)
            fee = abs(quantity) * exit_price * tls.FEE_RATE
            slippage = abs(quantity) * abs(exit_price - close)
            self.assertLess(abs(exit_cost - (fee + slippage)), Decimal("1e-20"))
            self.assertEqual(last["terminal_exit_fee"], fee)
            fill_fees = sum(Decimal(e["fee"]) for e in ledger["events"] if e["type"] == "fill")
            fill_slippage = sum(abs(Decimal(e["quantity_delta"])) * abs(Decimal(e["price"]) - (
                Decimal(e["price"]) / (1 + tls.SLIPPAGE_RATE) if Decimal(e["quantity_delta"]) > 0
                else Decimal(e["price"]) / (1 - tls.SLIPPAGE_RATE)))
                for e in ledger["events"] if e["type"] == "fill")
            self.assertLess(abs(sum(t["fees"] for t in journal) - (fill_fees + fee)), Decimal("1e-20"))
            self.assertLess(abs(sum(t["slippage"] for t in journal) - (fill_slippage + slippage)),
                            Decimal("1e-18"))
            total_gross = sum(t["gross_pnl"] for t in journal)
            # Gross = sleeve mark-to-market change before any cost.
            self.assertLess(abs(total_gross - (mark_equity - Decimal("5000") + fill_fees + fill_slippage
                                               + sum(t["funding"] for t in journal))), Decimal("1e-18"))
            self.assertGreaterEqual(last["fees"], fee)

    def test_flip_fill_cost_is_split_between_old_and_new_trade(self):
        ledger = run(self.candles, self.funding, tls.trend_decider(True))
        journal = build_trade_journal(ledger, self.candles, "BTCUSDT")
        flip = next(e for e in ledger["events"] if e["type"] == "fill"
                    and Decimal(e["from_quantity"]) * Decimal(e["to_quantity"]) < 0)
        old = next(s for s in journal if s["end_day"] == flip["day"])
        new = next(s for s in journal if s["start_day"] == flip["day"])
        price, fee = Decimal(flip["price"]), Decimal(flip["fee"])
        with localcontext(tls._CONTEXT):
            closing_fee = abs(Decimal(flip["from_quantity"])) * price * tls.FEE_RATE
            self.assertGreater(closing_fee, 0)
            self.assertLess(closing_fee, fee)
        self.assertGreater(new["fees"], 0)
        self.assertEqual(old["end_equity"], new["start_equity"])

    def test_long_flat_trades_exit_flat(self):
        ledger = run(self.candles, self.funding, tls.trend_decider(False))
        journal = build_trade_journal(ledger, self.candles, "ETHUSDT")
        self.assertTrue(journal)
        self.assertTrue(all(s["direction"] == "LONG" for s in journal))
        self.assertIn("flat", {s["exit_reason"] for s in journal})

    def test_liquidated_trade_is_recorded(self):
        values = [Decimal("400") * Decimal("0.999") ** i for i in range(240)]
        candles = make_candles(values, spread=Decimal("0.0005"))
        last = candles[-1]
        candles.append(DailyCandle(last.open_time + DAY, last.close, last.close * Decimal("2.2"),
                                   last.close, last.close * Decimal("1.5")))
        ledger = run(candles, make_funding(candles, "0"), tls.trend_decider(True), start_index=220)
        journal = build_trade_journal(ledger, candles, "BTCUSDT")
        self.assertEqual(journal[-1]["exit_reason"], "liquidation")
        self.assertEqual(journal[-1]["end_equity"], 0)
        self.assertEqual(journal[-1]["direction"], "SHORT")

    def test_breakdown_groups_cover_every_trade(self):
        ledger = run(self.candles, self.funding, tls.trend_decider(True))
        journal = build_trade_journal(ledger, self.candles, "BTCUSDT")
        breakdown = loss_breakdown(journal)
        for group in ("direction", "volatility_regime", "exit_reason", "symbol"):
            self.assertEqual(sum(row["trades"] for row in breakdown[group].values()), len(journal))
        costs = cost_breakdown(journal)
        self.assertEqual(set(costs), {"gross_pnl", "fees", "slippage", "funding", "net_pnl"})
        text = journal_markdown({"BTCUSDT": journal}, breakdown, costs, "Test")
        self.assertIn("## By direction", text)
        self.assertIn("Five worst trades", text)
        self.assertEqual(len(serialize_journal(journal)), len(journal))


class DegradationMonitorTests(unittest.TestCase):
    def setUp(self):
        generator = random.Random(7)
        self.reference = [str(generator.gauss(0.001, 0.02)) for _ in range(800)]

    def test_matching_performance_is_ok(self):
        result = evaluate_degradation(self.reference, self.reference[:90])
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["recommended_exposure"], "1.0")

    def test_severe_underperformance_halts(self):
        live = ["-0.02"] * 60
        result = evaluate_degradation(self.reference, live)
        self.assertEqual(result["status"], "HALT")
        self.assertEqual(result["recommended_exposure"], "0")

    def test_moderate_underperformance_warns_or_reduces(self):
        live = [str(float(r) - 0.004) for r in self.reference[:60]]
        result = evaluate_degradation(self.reference, live)
        self.assertEqual(result["status"], "REDUCE")
        self.assertEqual(result["recommended_exposure"], "0.5")
        self.assertIsNotNone(result["z_score"])

    def test_short_live_window_uses_drawdown_only(self):
        result = evaluate_degradation(self.reference, ["-0.001"] * 5)
        self.assertIsNone(result["z_score"])
        self.assertEqual(result["status"], "OK")

    def test_insufficient_reference_fails_closed(self):
        with self.assertRaises(tls.TrendSimulationError):
            evaluate_degradation(["0.01"], ["0.01"])


if __name__ == "__main__":
    unittest.main()
