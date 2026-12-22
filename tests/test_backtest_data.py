"""Backtest data loading tests: CSV formats and strict validation."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from backtest.candles import load_csv, DataError


class DataTests(unittest.TestCase):
    def _load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candles.csv'
            path.write_text(text)
            return load_csv(path)

    def test_comma_iso_with_header(self):
        candles, meta = self._load(
            'timestamp,open,high,low,close\n'
            '2024-01-01T00:00:00Z,1.1,1.2,1.0,1.15\n'
            '2024-01-01T00:15:00Z,1.15,1.25,1.1,1.2\n')
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0].time, datetime(2024, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(candles[1].close, 1.2)
        self.assertEqual(meta['interval_seconds'], 900)
        self.assertEqual(meta['gap_bars'], 0)

    def test_semicolon_compact_datetime_positional(self):
        candles, meta = self._load(
            '20240101 000000;1.1;1.2;1.0;1.15;0\n'
            '20240101 010000;1.15;1.25;1.1;1.2;0\n')
        self.assertEqual(len(candles), 2)
        self.assertEqual(meta['interval_seconds'], 3600)

    def test_epoch_milliseconds_with_header(self):
        candles, _ = self._load(
            'time,open,high,low,close\n'
            '1704067200000,1.1,1.2,1.0,1.15\n'
            '1704068100000,1.15,1.25,1.1,1.2\n')
        self.assertEqual(candles[0].time, datetime(2024, 1, 1, tzinfo=timezone.utc))

    def test_gap_counted(self):
        _, meta = self._load(
            'time,open,high,low,close\n'
            '2024-01-01T00:00:00Z,1.1,1.2,1.0,1.15\n'
            '2024-01-01T00:15:00Z,1.15,1.25,1.1,1.2\n'
            '2024-01-01T01:15:00Z,1.2,1.3,1.1,1.25\n')
        self.assertEqual(meta['gap_bars'], 1)

    def test_rejects_inconsistent_ohlc(self):
        with self.assertRaises(DataError):
            self._load('time,open,high,low,close\n2024-01-01T00:00:00Z,1.1,1.0,1.2,1.15\n')

    def test_rejects_unsorted_timestamps(self):
        with self.assertRaises(DataError):
            self._load('time,open,high,low,close\n'
                       '2024-01-01T00:15:00Z,1.1,1.2,1.0,1.15\n'
                       '2024-01-01T00:00:00Z,1.1,1.2,1.0,1.15\n')

    def test_rejects_non_positive_price(self):
        with self.assertRaises(DataError):
            self._load('time,open,high,low,close\n2024-01-01T00:00:00Z,0,1.2,1.0,1.15\n')

    def test_rejects_empty(self):
        with self.assertRaises(DataError):
            self._load('')


if __name__ == '__main__':
    unittest.main()
