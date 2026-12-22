"""Offline, deterministic EMA crossover research; never connects to a broker.

Input is a local JSON array of timestamped close prices. Events are observations,
not fills or trading recommendations. No scheduling, positions, P&L or orders.
"""
import argparse
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

INTERVALS = {'M5': 300, 'M15': 900, 'H1': 3600, 'H4': 14400}
MAX_ROWS = 10000
MAX_FILE_BYTES = 2_000_000


class ReplayError(ValueError):
    """Invalid replay input."""


def replay(candles, timeframe):
    """Replay explicitly closed, consecutive bars in their given order.

    EMAs start at the first close. The first 21 closes are warm-up, and the
    first comparison after warm-up establishes the baseline rather than an event.
    Every emitted event uses only data through its bar; it is *not* an execution.
    """
    if timeframe not in INTERVALS or not isinstance(candles, list) or not 22 <= len(candles) <= MAX_ROWS:
        raise ReplayError('Expected 22 to 10000 candles and a supported timeframe')
    interval = timedelta(seconds=INTERVALS[timeframe])
    previous = None
    fast = slow = None
    baseline = None
    events = []
    for index, row in enumerate(candles):
        try:
            if not isinstance(row, dict) or not isinstance(row.get('time'), str) or len(row['time']) > 80:
                raise ValueError
            opened = datetime.fromisoformat(row['time'].replace('Z', '+00:00'))
            if opened.tzinfo is None or (previous is not None and opened - previous != interval):
                raise ValueError
            close = row['close']
            if type(close) not in (int, float) or not math.isfinite(close) or not 0 < close < 1e15:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ReplayError(f'Invalid or nonconsecutive candle at index {index}') from None
        fast = close if fast is None else fast + (close - fast) * 2 / 9
        slow = close if slow is None else slow + (close - slow) * 2 / 22
        previous = opened
        if index < 20:
            continue
        direction = 1 if fast > slow else -1 if fast < slow else 0
        # Equality retains the previous non-zero direction, avoiding duplicate
        # events when a sequence touches equality before continuing.
        if direction:
            if baseline is not None and direction != baseline:
                events.append({'bar_open_time': opened.isoformat(),
                               'signal_available_at': (opened + interval).isoformat(),
                               'signal': 'bullish_cross' if direction == 1 else 'bearish_cross'})
            baseline = direction
    return {'strategy': 'ema_8_21', 'timeframe': timeframe, 'candles_used': len(candles),
            'warmup_candles': 21, 'events': events, 'mode': 'offline_research_only',
            'orders_submitted': False}


def main():
    parser = argparse.ArgumentParser(description='Offline closed-candle crossover observations; no trading or P&L.')
    parser.add_argument('file', help='JSON array of explicitly closed candles with time and close')
    parser.add_argument('--timeframe', choices=INTERVALS, required=True)
    args = parser.parse_args()
    try:
        # Limit memory exposure even when the file changes after stat().
        with Path(args.file).open('rb') as source:
            raw = source.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ReplayError('Input file exceeds 2 MB')
        result = replay(json.loads(raw), args.timeframe)
    except (OSError, UnicodeError, json.JSONDecodeError, ReplayError, RecursionError) as exc:
        parser.exit(2, f'Replay failed: {exc}\n')
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
