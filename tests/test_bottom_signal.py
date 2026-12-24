"""Bottom signal of "Mi plan": divergence, confirmation, entry, replay and verdict (no network)."""
import random
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from backend.api import alert_routes, myplan_routes
from backend.services import bottom_signal as bs
from backend.services import my_plan as mp
from backend.services.price_alerts import AlertStore
from backend.services.stock_market_service import StockCandle

HOOK = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68


def series(closes):
    out, previous = [], closes[0]
    for i, close in enumerate(closes):
        high, low = max(previous, close) + 0.2, min(previous, close) - 0.2
        out.append(StockCandle(date(2026, 1, 1) + timedelta(days=i), previous, high, low, close))
        previous = close
    return out


def ramp(start, end, n):
    return [start + (end - start) * (i + 1) / n for i in range(n)]


def random_walk(seed, days, steps=8, sigma=0.03):
    """Daily candles built from intraday random steps: no pattern in them can truly predict anything."""
    rng, price, out = random.Random(seed), 100.0, []
    for i in range(days):
        path = [price]
        for _ in range(steps):
            path.append(path[-1] * (1 + rng.gauss(0, sigma / steps ** 0.5)))
        out.append(StockCandle(date(2015, 1, 1) + timedelta(days=i), path[0], max(path), min(path), path[-1]))
        price = path[-1]
    return out


# Fast fall to 80, bounce to 95, slow fall to a lower low (79), then a strong rise that leaves a gap.
BASE = [120.0] * 20 + ramp(120, 80, 8) + ramp(80, 95, 6) + ramp(95, 79, 20)
RISE = BASE + [79.5, 80.0, 84.0, 85.0]
BACK = RISE + [84.0, 82.0]


class SignalTests(unittest.TestCase):
    def test_divergence_alone_only_watches(self):
        signal = bs.current_signal(series(BASE + [79.3, 79.5, 79.7, 79.9]))
        self.assertEqual(signal["state"], "vigilar")
        self.assertGreater(signal["divergence"]["second_rsi"], signal["divergence"]["first_rsi"])
        self.assertLess(signal["divergence"]["second_price"], signal["divergence"]["first_price"])
        self.assertNotIn("entry", signal)

    def test_confirmation_waits_and_return_enters(self):
        waiting = bs.current_signal(series(RISE))
        self.assertEqual(waiting["state"], "orden")
        self.assertLess(waiting["stop"], waiting["floor"])
        self.assertLess(waiting["floor"], waiting["entry"])
        self.assertLess(waiting["entry"], waiting["target"])
        self.assertGreaterEqual(waiting["reward"], 1)
        self.assertEqual(bs.current_signal(series(BACK))["state"], "entrada")

    def test_old_entry_is_late_and_a_new_low_cancels(self):
        self.assertEqual(bs.current_signal(series(BACK + [83, 85, 86, 87]))["state"], "tarde")
        broken = bs.current_signal(series(RISE[:-2] + [78.0, 77.0, 76.0]))
        self.assertNotIn(broken["state"], ("orden", "entrada"))

    def test_win_and_loss_include_costs(self):
        candles = series(BACK + [88, 92, 97])
        won = bs.follow(candles, bs.find_divergences(candles)[-1])
        self.assertEqual(won["state"], "cerrada")
        self.assertLess(won["result_r"], won["reward"])
        self.assertGreater(won["result_r"], 0)
        candles = series(BACK + [80, 77, 75])
        lost = [bs.follow(candles, d) for d in bs.find_divergences(candles)]
        self.assertTrue(any(t["state"] == "cerrada" and t["result_r"] < -1 for t in lost))

    def test_gap_next_to_the_stop_cannot_inflate_the_result(self):
        candles = series(RISE)
        waiting = bs.follow(candles, bs.find_divergences(candles)[-1])
        entry, stop = waiting["entry"], waiting["stop"]
        day = candles[-1].day + timedelta(days=1)
        candles.append(StockCandle(day, stop + 0.01, stop + 0.5, stop - 1, stop))
        trade = bs.follow(candles, bs.find_divergences(candles)[-1])
        self.assertEqual(trade["state"], "cerrada")
        self.assertAlmostEqual(trade["result_r"], (-0.01 - 0.002 * (stop + 0.01)) / (entry - stop))

    def test_no_order_after_the_target_was_reached(self):
        candles = series(RISE)
        last = candles[-1]
        candles[-1] = StockCandle(last.day, last.open, 200.0, last.low, last.close)
        self.assertEqual(bs.follow(candles, bs.find_divergences(candles)[-1])["state"], "se_fue")

    def test_no_look_ahead(self):
        """A live signal seen on any past day must be the same trade the replay finds later."""
        candles = random_walk(4, 1500)
        full = {d["second"]: bs.follow(candles, d) for d in bs.find_divergences(candles)}
        seen = 0
        for end in range(60, len(candles), 5):
            part = candles[:end]
            for d in bs.find_divergences(part):
                trade = bs.follow(part, d)
                self.assertIn(d["second"], full)
                if "fill" in trade:
                    seen += 1
                    later = full[d["second"]]
                    self.assertEqual((trade["fill"], trade["entry"], trade["stop"], trade["target"]),
                                     (later["fill"], later["entry"], later["stop"], later["target"]))
        self.assertGreater(seen, 0)

    def test_record_says_when_there_are_too_few_cases(self):
        record = bs.track_record(series(BACK + [88, 92, 97]))
        self.assertEqual((record["verdict"], record["cases"], record["wins"]), ("pocos", 1, 1))
        pooled = bs.pooled_record([record] * 5)
        self.assertEqual((pooled["verdict"], pooled["cases"]), ("favor", 5))
        self.assertIn("tu lista", pooled["text"])

    def test_random_prices_do_not_make_money(self):
        results = [r for seed in range(40) for r in bs.track_record(random_walk(seed, 2500))["results"]]
        self.assertGreater(len(results), 50)
        self.assertLess(sum(results) / len(results), 0.15)


SIGNAL = {"state": "entrada", "low_date": "2026-12-20", "floor": 79.0, "entry": 83.0, "stop": 78.0, "target": 95.0,
          "reward": 2.4, "risk_pct": 6.0}
RECORDS = {v: {"verdict": v, "text": v, "cases": 9, "results": [], "since": None, "open": 0} for v in ("pocos", "favor", "contra")}


def estimate(**changes):
    return {"last": 83.0, "inside": False, "zone": {"low": 77.0, "high": 80.0}, "signs_ok": 1, "status": "normal",
            "status_label": "🟡 Normal", "signs": [{"name": "x", "ok": True}], **changes}


class DecisionTests(unittest.TestCase):
    def test_verdicts(self):
        decide = lambda state="entrada", record="favor", wind="neutral", **e: bs.decide(
            estimate(**e), {**SIGNAL, "state": state}, RECORDS[record], wind)["verdict"]
        self.assertEqual(decide(), "entrar")
        self.assertEqual(decide("orden"), "orden")
        self.assertEqual(decide("tarde"), "esperar")
        self.assertEqual(decide(record="contra"), "vigilar")
        self.assertEqual(decide(status="cara"), "vigilar")
        far = {"low": 50.0, "high": 55.0}
        self.assertEqual(decide(zone=far), "vigilar")
        self.assertEqual(decide(zone=far, signs_ok=2), "entrar")
        self.assertEqual(decide(zone=far, from_year_high_pct=-30.0), "entrar")
        self.assertEqual(decide(zone=far, signs_ok=2, wind="en contra"), "vigilar")
        self.assertTrue(bs.decide(estimate(), SIGNAL, RECORDS["pocos"])["unproven"])
        self.assertEqual(bs.decide(estimate(), {"state": "nada"}, RECORDS["pocos"])["verdict"], "esperar")

    def test_order_text_matches_the_price(self):
        order = {**SIGNAL, "state": "orden"}
        self.assertIn("falta que el precio vuelva", bs.decide(estimate(last=90.0), order, RECORDS["favor"])["text"])
        self.assertIn("ya volvió", bs.decide(estimate(last=82.0), order, RECORDS["favor"])["text"])

    def test_month_uses_the_entry(self):
        item = {"symbol": "A", "label": "A", "estimate": estimate()}
        self.assertEqual(mp.pick_for_month([item], 100)["order"], {"type": "límite", "price": 80.0})
        item["entry"] = bs.decide(estimate(), SIGNAL, RECORDS["favor"])
        self.assertEqual(mp.pick_for_month([item], 100)["order"]["type"], "mercado")
        cheaper = {"symbol": "B", "label": "B", "estimate": estimate(inside=True, signs_ok=4, status="barata")}
        self.assertEqual(mp.pick_for_month([cheaper, item], 100)["symbol"], "A")     # same answer as the entries section
        item["entry"] = bs.decide(estimate(), {**SIGNAL, "state": "orden"}, RECORDS["favor"])
        self.assertEqual(mp.pick_for_month([item], 100)["order"], {"type": "límite", "price": 83.0})

    def test_month_never_contradicts_the_entry_card(self):
        def pick(state, record="favor", wind="neutral", **changes):
            e = estimate(**changes)
            entry = bs.decide(e, {**SIGNAL, "state": state}, RECORDS[record], wind)
            return mp.pick_for_month([{"symbol": "A", "label": "A", "estimate": e, "entry": entry}], 100, wind)
        self.assertEqual(pick("tarde", last=90.0, signs_ok=3)["order"]["type"], "límite")
        self.assertEqual(pick("orden", last=79.5, inside=True)["order"], {"type": "límite", "price": 83.0})
        self.assertIn("no una entrada de suelo", pick("entrada", "contra", inside=True)["how"])
        against = pick("entrada", wind="en contra")["how"]
        self.assertIn("respeta el stop", against)
        self.assertNotIn("no tener prisa", against)

    def test_backup_history_is_not_cached(self):
        short = {"candles": series(BACK), "source": "Stooq"}
        with mock.patch.dict(myplan_routes._record_cache, {}, clear=True), \
                mock.patch.object(myplan_routes, "fetch_daily_stock_candles", return_value=short):
            myplan_routes.signal_record("COIN", False, series(BACK))
            self.assertEqual(myplan_routes._record_cache, {})

    def test_discord_once_per_setup(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(myplan_routes, "store", mp.PlanStore(Path(tmp))), \
                mock.patch.object(alert_routes, "store", AlertStore(Path(tmp))), \
                mock.patch.dict("os.environ", {"DISCORD_WEBHOOK_URL": ""}), \
                mock.patch.object(myplan_routes, "fed_wind", return_value={"wind": None}), \
                mock.patch.object(myplan_routes, "market", side_effect=lambda s: {
                    "symbol": s, "label": s, "estimate": estimate(), "signal": SIGNAL, "record": RECORDS["pocos"]}):
            myplan_routes.store.save_settings(items=["COIN"])
            post = mock.Mock(return_value=mock.Mock(status_code=204))
            self.assertEqual(myplan_routes.watch_entries(force=True, http_post=post), [])
            alert_routes.store.save_webhook(HOOK)
            self.assertEqual(len(myplan_routes.watch_entries(force=True, http_post=post)), 1)
            self.assertIn("Entrada cerca de 83,00", post.call_args[1]["json"]["content"])
            self.assertEqual(myplan_routes.watch_entries(force=True, http_post=post), [])


if __name__ == "__main__":
    unittest.main()
