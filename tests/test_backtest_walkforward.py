"""Walk-forward and CLI pipeline tests."""
import json
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backtest.candles import Candle
from backtest.costs import CostModel
from backtest.walkforward import walk_forward
from backtest.strategies import baseline_grid
import backtest.run_backtest as cli

BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
STEP = timedelta(minutes=15)
COSTS = CostModel(spread=0.00008, slippage=0.00002, commission_per_lot_round_turn=7.0,
                  swap_long_per_night=-0.5, swap_short_per_night=-0.5,
                  contract_size=100000, lots=0.01, digits=5)


def random_walk_candles(n, seed=99):
    rng = random.Random(seed)
    candles = []
    price = 1.10
    for i in range(n):
        open_ = price
        close = price + rng.gauss(0, 0.001)
        high = max(open_, close) + abs(rng.gauss(0, 0.0004))
        low = min(open_, close) - abs(rng.gauss(0, 0.0004))
        candles.append(Candle(BASE + STEP * i, open_, high, low, close))
        price = close
    return candles


class WalkForwardTests(unittest.TestCase):
    def test_windows_are_ordered_and_oos_trades_stay_inside_test_windows(self):
        candles = random_walk_candles(1500)
        result = walk_forward(candles, baseline_grid(), COSTS, n_splits=2, min_train_trades=1)
        self.assertEqual(len(result['windows']), 2)
        previous_test_start = None
        for window in result['windows']:
            if window['params'] is None:
                continue
            train_start = datetime.fromisoformat(window['train_start'])
            train_end = datetime.fromisoformat(window['train_end'])
            test_start = datetime.fromisoformat(window['test_start'])
            test_end = datetime.fromisoformat(window['test_end'])
            self.assertLessEqual(train_end, test_start)   # no overlap, no look-ahead
            self.assertLess(test_start, test_end)
            if previous_test_start is not None:
                self.assertGreaterEqual(test_start, previous_test_start)  # test windows tile forward
            previous_test_start = test_start
            self.assertIn(window['params'], baseline_grid())
        for trade in result['oos_trades']:
            inside = any(datetime.fromisoformat(w['test_start']) <= trade.entry_time
                         < datetime.fromisoformat(w['test_end'])
                         for w in result['windows'] if w['params'] is not None)
            self.assertTrue(inside, f'trade at {trade.entry_time} outside test windows')

    def test_walk_forward_is_deterministic(self):
        candles = random_walk_candles(900)
        first = walk_forward(candles, baseline_grid(), COSTS, n_splits=2, min_train_trades=1)
        second = walk_forward(candles, baseline_grid(), COSTS, n_splits=2, min_train_trades=1)
        self.assertEqual([w['params'] for w in first['windows']], [w['params'] for w in second['windows']])

    def test_rejects_too_little_data(self):
        with self.assertRaises(ValueError):
            walk_forward(random_walk_candles(200), baseline_grid(), COSTS, n_splits=4)


class CliTests(unittest.TestCase):
    def test_cli_end_to_end_writes_report(self):
        candles = random_walk_candles(1500, seed=5)
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / 'candles.csv'
            lines = ['time,open,high,low,close']
            for c in candles:
                lines.append(f'{c.time.isoformat()},{c.open},{c.high},{c.low},{c.close}')
            csv_path.write_text('\n'.join(lines))
            config = {'instrument': 'EURUSD', 'timeframe': 'M15', 'seed': 2, 'grid': 'default',
                      'walk_forward': {'n_splits': 2, 'min_train_trades': 1, 'min_oos_trades': 1},
                      'bootstrap': {'resamples': 60}, 'monte_carlo': {'runs': 60},
                      'costs': {'spread': 0.00008, 'slippage': 0.00002,
                                'commission_per_lot_round_turn': 7.0,
                                'swap_long_per_night': -0.5, 'swap_short_per_night': -0.5,
                                'contract_size': 100000, 'lots': 0.01, 'digits': 5}}
            config_path = Path(tmp) / 'config.json'
            config_path.write_text(json.dumps(config))
            out = Path(tmp) / 'report.md'
            js = Path(tmp) / 'result.json'
            code = cli.main(['--csv', str(csv_path), '--config', str(config_path),
                             '--out', str(out), '--json', str(js)])
            self.assertEqual(code, 0)
            report = out.read_text()
            self.assertIn('Walk-forward', report)
            self.assertIn('Monte Carlo', report)
            self.assertIn('Verdict', report)
            self.assertIn('Not financial advice', report)
            payload = json.loads(js.read_text())
            self.assertIn('verdict', payload)
            self.assertIn('oos_trades', payload)


if __name__ == '__main__':
    unittest.main()
