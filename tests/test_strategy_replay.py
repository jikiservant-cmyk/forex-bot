import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from strategy_replay import replay, ReplayError


class ReplayTests(unittest.TestCase):
    def candles(self, prices):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return [{'time': (start + timedelta(minutes=15*i)).isoformat(), 'close': p}
                for i, p in enumerate(prices)]

    def test_flat_and_crosses_after_warmup(self):
        self.assertEqual(replay(self.candles([1]*50), 'M15')['events'], [])
        rows = self.candles([1+i*.01 for i in range(30)] + [1.3-i*.02 for i in range(30)] + [0.7+i*.03 for i in range(30)])
        result = replay(rows, 'M15')
        self.assertEqual([e['signal'] for e in result['events']], ['bearish_cross', 'bullish_cross'])
        self.assertFalse(result['orders_submitted'])
        for e in result['events']:
            self.assertEqual(datetime.fromisoformat(e['signal_available_at']) - datetime.fromisoformat(e['bar_open_time']), timedelta(minutes=15))

    def test_no_lookahead(self):
        rows = self.candles([1+i*.01 for i in range(30)] + [1.3-i*.02 for i in range(30)])
        for n in range(22, len(rows)+1):
            short = replay(rows[:n], 'M15')['events']
            long = replay(rows, 'M15')['events']
            self.assertEqual(short, [e for e in long if e['bar_open_time'] <= rows[n-1]['time']])

    def test_bad_data(self):
        rows = self.candles([1]*30)
        for bad in (rows[:21], rows+[rows[-1]]*10000, None):
            with self.assertRaises(ReplayError): replay(bad, 'M15')
        for key, value in [('close', float('nan')), ('close', True), ('time', 'bad'), ('time', rows[4]['time'])]:
            bad = [dict(x) for x in rows]; bad[5][key] = value
            with self.assertRaises(ReplayError): replay(bad, 'M15')
        with self.assertRaises(ReplayError): replay(rows, 'M1')

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'data.json'; path.write_text(json.dumps(self.candles([1]*30)))
            cmd = [sys.executable, 'strategy_replay.py', str(path), '--timeframe', 'M15']
            p = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads(p.stdout)['mode'], 'offline_research_only')
            path.write_text('x' * 2000001)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
