"""Statistics, bootstrap, Monte Carlo and verdict-gate tests."""
import unittest
from datetime import datetime, timedelta, timezone

from backtest.engine import Trade
from backtest.stats import summarize, bootstrap_expectancy_ci, monte_carlo, verdict

BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)


def make_trades(pnls):
    trades = []
    for i, pnl in enumerate(pnls):
        trade = Trade(side='long', entry_time=BASE + timedelta(hours=2 * i), entry_mid=1.0,
                      entry_fill=1.0, stop_loss=0.9, take_profit=1.2,
                      exit_time=BASE + timedelta(hours=2 * i + 1), exit_mid=1.0,
                      exit_fill=1.0, exit_reason='signal', pnl=pnl,
                      _lots=0.01, _contract=100000)
        trades.append(trade)
    return trades


class StatsTests(unittest.TestCase):
    def test_summarize_basics(self):
        stats = summarize(make_trades([3.0, -1.0, 2.0, -1.0]))
        self.assertEqual(stats['trades'], 4)
        self.assertEqual(stats['wins'], 2)
        self.assertAlmostEqual(stats['win_rate'], 0.5)
        self.assertAlmostEqual(stats['expectancy'], 0.75)
        self.assertAlmostEqual(stats['total_pnl'], 3.0)
        self.assertAlmostEqual(stats['profit_factor'], 5.0 / 2.0)
        self.assertEqual(summarize([])['trades'], 0)

    def test_max_drawdown(self):
        stats = summarize(make_trades([5.0, -8.0, 3.0]), initial_capital=100.0)
        self.assertAlmostEqual(stats['max_drawdown'], 8.0)
        self.assertAlmostEqual(stats['max_drawdown_pct'], 0.08)

    def test_bootstrap_is_deterministic_and_ordered(self):
        trades = make_trades([2.0, -1.0, 3.0, -0.5, 1.5, -0.5, 2.5, -1.0] * 3)
        first = bootstrap_expectancy_ci(trades, resamples=200, seed=7)
        second = bootstrap_expectancy_ci(trades, resamples=200, seed=7)
        self.assertEqual(first, second)
        self.assertLess(first[0], first[1])
        low_pnl = min(t.pnl for t in trades)
        high_pnl = max(t.pnl for t in trades)
        self.assertGreaterEqual(first[0], low_pnl)
        self.assertLessEqual(first[1], high_pnl)

    def test_bootstrap_needs_two_trades(self):
        self.assertIsNone(bootstrap_expectancy_ci(make_trades([1.0])))

    def test_monte_carlo_is_deterministic(self):
        trades = make_trades([2.0, -1.0, 1.5, -0.5, 1.0] * 6)
        first = monte_carlo(trades, runs=100, seed=3)
        second = monte_carlo(trades, runs=100, seed=3)
        self.assertEqual(first, second)
        self.assertEqual(first['runs'], 100)
        self.assertGreaterEqual(first['prob_terminal_negative'], 0.0)
        self.assertLessEqual(first['prob_terminal_negative'], 1.0)

    def test_verdict_gates(self):
        good = make_trades([1.0, 1.2, 0.8, 1.1, 1.3, 0.9, 1.05, 0.95] * 5)
        ci = bootstrap_expectancy_ci(good, resamples=200, seed=1)
        mc = monte_carlo(good, runs=100, seed=1)
        passing = verdict(good, ci, mc, min_trades=30)
        self.assertTrue(passing['pass'], passing['reasons'])
        bad = verdict(good[:10], bootstrap_expectancy_ci(good[:10], resamples=100, seed=1),
                      monte_carlo(good[:10], runs=50, seed=1), min_trades=30)
        self.assertFalse(bad['pass'])
        self.assertTrue(any('out-of-sample trades' in r for r in bad['reasons']))
        losing = make_trades([-1.0] * 40)
        negative = verdict(losing, bootstrap_expectancy_ci(losing, resamples=100, seed=1),
                           monte_carlo(losing, runs=50, seed=1), min_trades=30)
        self.assertFalse(negative['pass'])
        self.assertTrue(any('not positive' in r for r in negative['reasons']))


if __name__ == '__main__':
    unittest.main()
