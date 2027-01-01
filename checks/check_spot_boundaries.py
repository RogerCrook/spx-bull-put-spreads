"""Small tests of the spot strategy. Synthetic inputs only, no market files or backtest."""

import math
import sys
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, "Backtests/Alprime_Strategy/work/spot")
import run_spot as runner
import backtest_spot as strategy


class RuleTests(unittest.TestCase):
    def setUp(self):
        # patch.multiple changes these settings only for the duration of one test.
        settings = runner.base_settings("f025")
        settings.update(runner.NEWEST_RULES)
        settings["STRIKE_MODE"] = "exp_spot"
        changes = patch.multiple(strategy, **settings)
        changes.start()
        self.addCleanup(changes.stop)

    def test_equality_and_priority(self):
        # The choice of index level and capital makes the portfolio delta equal to the spread delta.
        position = {"n_spreads": 1, "capital_at_entry": 10000, "exit_days": 15.5}
        bought = {"delta": 0.0}
        for delta, days, expected in [(0.40, 15, "loss"), (0.20, 15, "profit"),
                                     (0.30, 15, "gamma"), (0.30, 16, None)]:
            sold = {"spot": 100, "delta": -delta, "dte": days}
            self.assertEqual(strategy.check_exit(position, sold, bought), expected)

    def test_volatility(self):
        frame = pd.DataFrame({"dte": [20, 40], "atm_iv": [0.2, 0.3]})
        self.assertAlmostEqual(strategy.thirty_day_vol(frame), math.sqrt((20 * 0.2**2 + 40 * 0.3**2) / 60))
        frame["dte"] = [30, 30]              # equal maturities from different roots
        self.assertAlmostEqual(strategy.thirty_day_vol(frame), 0.25)
        frame["dte"] = [51, 52]
        self.assertEqual(strategy.thirty_day_vol(frame), 0.2)
        frame["dte"] = [52, 53]
        self.assertTrue(math.isnan(strategy.thirty_day_vol(frame)))

    def test_stress_uses_previous_days(self):
        days = np.arange(253)                # sorted day labels from 0 through 252
        vols = days / 1000
        vols[-1] = 10                        # today's value must have no effect
        self.assertTrue(math.isnan(strategy.stress_threshold(251, days, vols)))
        self.assertAlmostEqual(strategy.stress_threshold(252, days, vols), 0.2008)

    def test_cost_and_deficit(self):
        quote = {"bid": 10, "ask": 11, "mid": 10.5}
        self.assertEqual(strategy.price_when_buying(quote), 10.625)
        self.assertEqual(strategy.price_when_selling(quote), 10.375)
        self.assertEqual(strategy.update_deficit(80, -20), 20)
        self.assertEqual(strategy.update_deficit(80, 20), 60)
        self.assertEqual(strategy.update_deficit(80, 100), 0)

    def test_missing_or_broken(self):
        previous = {"bid": 10, "ask": 11, "iv": 0.2}
        current = {"bid": 10, "ask": 14, "iv": 0.3}
        self.assertFalse(strategy.test_quote(current, None)[0])
        self.assertTrue(strategy.test_quote(current, previous)[0])
        current["ask"] = 13                  # exactly triple does not suffice
        self.assertFalse(strategy.test_quote(current, previous)[0])
        current.update(bid=15, ask=19)       # midpoint moves more than the spread widens
        self.assertFalse(strategy.test_quote(current, previous)[0])

    def test_calendar_and_settlement(self):
        sessions = {d: {"index_close": 75, "last_check": "16:15:00"}
                    for d in ["2010-12-02", "2010-12-03", "2010-12-09", "2010-12-10"]}
        last = strategy.last_trading_day
        self.assertEqual(last("SPXW", "2010-12-03", sessions), "2010-12-02")
        self.assertEqual(last("SPXW", "2010-12-10", sessions), "2010-12-10")
        self.assertEqual(last("SPX", "2010-12-10", sessions), "2010-12-09")
        self.assertIsNone(last("SPX", "2010-12-18", sessions))
        position = {"last_trading_day": "2010-12-10", "expiration": "2010-12-10",
                    "strike_short": 95, "strike_long": 85, "n_spreads": 2,
                    "credit": 5, "credit_mid": 6, "margin": 1500}
        trades = []
        state = strategy.settle_if_due(position, "2010-12-10", sessions, 0, 0, trades)
        self.assertEqual(state, (None, 1500, -1500))
        self.assertEqual(len(trades), 1)

    def test_drawdown(self):
        # The largest dollar loss comes later, but the first loss is larger in per cent.
        self.assertAlmostEqual(strategy.maximum_drawdown([-20, 100, 75], 100), -0.20)


if __name__ == "__main__":
    unittest.main()
