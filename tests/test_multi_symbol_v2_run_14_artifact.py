import copy
import hashlib
import json
from decimal import Decimal
from pathlib import Path
import unittest

from backend.services.backtest_reconciliation import (
    BacktestReconciliationError,
    reconcile_pooled_multi_symbol_ledger,
)

ARTIFACT = (
    Path(__file__).resolve().parents[1]
    / "docs" / "research" / "advanced-strategy-acceptance-multi-symbol-v2-run-14.json"
)


def load_report():
    return json.loads(ARTIFACT.read_text(encoding="utf-8"), parse_float=Decimal)


class MultiSymbolRun14ArtifactTests(unittest.TestCase):
    def test_artifact_bytes_are_pinned(self):
        self.assertEqual(
            hashlib.sha256(ARTIFACT.read_bytes()).hexdigest(),
            "35e5770c07251add70793016ed1a2a65c60c0facaf0ec5827b72fb3a80838b82",
        )

    def test_published_decision_is_no_go_and_paper_only(self):
        report = load_report()
        self.assertEqual(report["github_run_id"], "43756080071")
        self.assertEqual(report["acceptance_config"]["config_id"],
                         "ADV-MULTI-9USDT-1H-10000-5000-1000-1000-1000-v2")
        self.assertEqual(report["decision"]["decision"], "NO_GO")
        self.assertEqual(report["decision"]["criteria_passed"], 4)
        self.assertFalse(report["safety"]["exchange_orders_submitted"])
        self.assertFalse(report["safety"]["live_trading_authorized"])

    def test_pooled_ledger_reconciles(self):
        summary = reconcile_pooled_multi_symbol_ledger(load_report()["walk_forward"])
        self.assertEqual(summary["status"], "RECONCILED")
        self.assertEqual(summary["trade_count"], 399)
        self.assertEqual(summary["symbol_count"], 9)
        self.assertEqual(summary["fold_count"], 4)
        self.assertEqual(Decimal(summary["recomputed_net_pnl"]), Decimal("-5636.90366852"))
        self.assertEqual(Decimal(summary["recomputed_total_fees"]), Decimal("2989.79209246"))

    def test_tampering_fails_closed(self):
        base = load_report()["walk_forward"]
        cases = []
        walk = copy.deepcopy(base); walk["trades"][10]["net_pnl"] += Decimal("0.01"); cases.append(walk)
        walk = copy.deepcopy(base)
        walk["trades"][10]["exit_fee"] -= Decimal("1"); walk["trades"][10]["net_pnl"] += Decimal("1")
        cases.append(walk)
        walk = copy.deepcopy(base); walk["symbol_summaries"]["ETHUSDT"]["net_pnl"] += Decimal("1"); cases.append(walk)
        walk = copy.deepcopy(base); walk["folds"][2]["net_pnl"] += Decimal("1"); cases.append(walk)
        walk = copy.deepcopy(base); walk["trades"].pop(); cases.append(walk)
        walk = copy.deepcopy(base); walk["total_fees"] -= Decimal("0.01"); cases.append(walk)
        walk = copy.deepcopy(base); walk["trades"][0]["symbol"] = "SOLUSDT"; cases.append(walk)
        walk = copy.deepcopy(base); walk["trades"][0]["fold"] = 9; cases.append(walk)
        for index, walk in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(BacktestReconciliationError):
                reconcile_pooled_multi_symbol_ledger(walk)


if __name__ == "__main__":
    unittest.main()
