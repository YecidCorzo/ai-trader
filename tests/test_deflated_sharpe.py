import random
import unittest

from services.deflated_sharpe import deflated_sharpe, expected_max_sharpe, moments, probabilistic_sharpe

SAMPLE = [0.01, -0.02, 0.015, 0.03, -0.01, 0.005, 0.02, -0.005, 0.012, 0.008]


class DeflatedSharpeTests(unittest.TestCase):
    def test_matches_independent_implementation(self):
        # Values from TradingCalc workflow.run_dsr 2.17.0 with trial_sharpes [0, 0.2], null_mean true.
        m = moments(SAMPLE)
        self.assertAlmostEqual(m["sharpe"], 0.44040393227742297, places=12)
        self.assertAlmostEqual(m["skew"], -0.3045846085151734, places=10)
        self.assertAlmostEqual(m["kurtosis"], 2.4176949613317484, places=10)
        sr0 = expected_max_sharpe(2, 0.2 ** 2 / 2)
        self.assertAlmostEqual(sr0, 0.07350450567170665, places=9)
        self.assertAlmostEqual(probabilistic_sharpe(m["sharpe"], sr0, m["skew"], m["kurtosis"], m["n"]),
                               0.8422120379945551, places=8)

    def test_one_trial_is_plain_psr_and_more_trials_deflate(self):
        random.seed(1)
        returns = [random.gauss(0.0005, 0.02) for _ in range(1000)]
        result = deflated_sharpe(returns, (1, 5, 10, 50))
        dsr = [row["dsr"] for row in result["trials"]]
        self.assertAlmostEqual(dsr[0], result["psr_vs_zero"])
        self.assertEqual(dsr, sorted(dsr, reverse=True))
        self.assertAlmostEqual(result["kurtosis"], 3, delta=0.3)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            moments([0.25, 0.25, 0.25])
        with self.assertRaises(ValueError):
            moments([0.1])
        with self.assertRaises(ValueError):
            expected_max_sharpe(0, 1)


if __name__ == "__main__":
    unittest.main()
