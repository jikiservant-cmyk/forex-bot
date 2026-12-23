import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from backtest.tracker import (load_frozen, track, trade_records, realized_stats,
                              compare, write_log, FrozenError, FrozenCandidate)
import backtest.track_cli as track_cli

FROZEN = os.path.join(os.path.dirname(__file__), '..', 'backtest', 'configs', 'frozen_candidates.json')


def synth_csv(path, bars=620):
    base = datetime(2022, 1, 3, tzinfo=timezone.utc)
    price = 1.10
    rows = []
    for i in range(bars):
        drift = 0.0006 if (i // 40) % 2 == 0 else -0.0005
        price += drift
        o = price
        h = price + 0.0012
        l = price - 0.0012
        c = price + (0.0007 if drift > 0 else -0.0007)
        t = (base + timedelta(days=i)).isoformat().replace('+00:00', '+00:00')
        rows.append(f'{t},{o:.5f},{h:.5f},{l:.5f},{c:.5f}\n')
    with open(path, 'w') as handle:
        handle.write('time,open,high,low,close\n')
        handle.writewise = handle.writelines(rows)


class FrozenGovernanceTests(unittest.TestCase):
    def test_committed_config_loads_and_builds(self):
        candidates = load_frozen(FROZEN)
        ids = {c.candidate_id for c in candidates}
        self.assertEqual(ids, {'eurusd_d1_pullback_2026', 'gbpjpy_h1_pullback_2026',
                               'eurusd_h1_rsi_reversal_2026', 'xauusd_h1_cci_momentum_2026'})
        for candidate in candidates:
            candidate.strategy()      # must build
            candidate.cost_model()    # must validate
            self.assertIn('trades', candidate.expected)
            self.assertGreater(candidate.pip(), 0)

    def test_single_candidate_filter_and_unknown_id(self):
        one = load_frozen(FROZEN, 'eurusd_d1_pullback_2026')
        self.assertEqual(len(one), 1)
        with self.assertRaises(FrozenError):
            load_frozen(FROZEN, 'no_such_candidate')

    def test_missing_keys_rejected(self):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as handle:
            json.dump({'candidates': [{'candidate_id': 'x'}]}, handle)
            path = handle.name
        try:
            with self.assertRaises(FrozenError):
                load_frozen(path)
        finally:
            os.unlink(path)


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.csv = os.path.join(self.tmp, 'data.csv')
        synth_csv(self.csv)

    def test_track_records_are_consistent(self):
        from backtest.candles import load_csv
        candidate = load_frozen(FROZEN, 'eurusd_d1_pullback_2026')[0]
        candles, _ = load_csv(self.csv)
        trades = track(candles, candidate)
        records = trade_records(trades, candidate)
        self.assertEqual(len(records), len(trades))
        for trade, record in zip(trades, records):
            expected_pips = trade.pnl / (0.01 * 100000.0) / 0.0001
            self.assertAlmostEqual(record['pnl_pips'], round(expected_pips, 3))
            self.assertEqual(record['candidate_id'], 'eurusd_d1_pullback_2026')
            self.assertIn(record['exit_reason'], ('stop', 'target', 'signal', 'end_of_data', 'time_stop'))

    def test_realized_stats_and_compare(self):
        from backtest.candles import load_csv
        candidate = load_frozen(FROZEN, 'eurusd_d1_pullback_2026')[0]
        candles, _ = load_csv(self.csv)
        trades = track(candles, candidate)
        realized = realized_stats(trades, candidate)
        rows = compare(realized, candidate.expected)
        keys = [row[0] for row in rows]
        self.assertEqual(keys, ['trades', 'win_rate', 'expectancy_pips'])

    def test_write_log_appends_jsonl(self):
        from backtest.candles import load_csv
        candidate = load_frozen(FROZEN, 'eurusd_d1_pullback_2026')[0]
        candles, _ = load_csv(self.csv)
        records = trade_records(track(candles, candidate), candidate)
        log = os.path.join(self.tmp, 'signals.jsonl')
        write_log(records[:1], log)
        write_log(records[1:2], log)
        lines = open(log).read().strip().splitlines()
        self.assertEqual(len(lines), 2)
        json.loads(lines[0])

    def test_cli_smoke(self):
        report = os.path.join(self.tmp, 'report.md')
        log = os.path.join(self.tmp, 'log.jsonl')
        code = track_cli.main(['--csv', self.csv, '--frozen', FROZEN,
                               '--candidate', 'eurusd_d1_pullback_2026',
                               '--out', report, '--log', log])
        self.assertEqual(code, 0)
        text = open(report).read()
        self.assertIn('Signal tracking report', text)
        self.assertIn('not trade advice', text)
        self.assertIn('eurusd_d1_pullback_2026', text)


if __name__ == '__main__':
    unittest.main()
