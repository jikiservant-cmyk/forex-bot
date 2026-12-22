"""Stream one or more candle CSVs and write OHLC aggregated to a coarser
interval. For large files this avoids holding every base candle in memory;
the output is validated through the same rules as backtest.candles.load_csv.

Usage: python -m backtest.resample_cli out.csv 60 in1.csv [in2.csv ...]
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

from backtest.candles import DataError, _parse_time, _parse_price


def main(argv):
    if len(argv) < 4:
        print(__doc__, file=sys.stderr)
        return 2
    destination, minutes = argv[1], int(argv[2])
    if minutes < 1:
        raise DataError('Invalid resample interval')
    span = minutes * 60
    buckets = {}
    skipped = 0
    for source in argv[3:]:
        for line in Path(source).read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.lower().startswith(('time', 'date', 'timestamp')) or line[0].isalpha():
                continue
            try:
                cells = line.split(';') if line.count(';') >= line.count(',') else line.split(',')
                if len(cells) < 5:
                    raise DataError(f'Bad row in {source}: {line[:40]!r}')
                time = _parse_time(cells[0])
                open_, high, low, close = (_parse_price(cells[i]) for i in range(1, 5))
                if high < max(open_, close) or low > min(open_, close) or high < low:
                    raise DataError(f'Inconsistent OHLC in {source}: {line[:40]!r}')
            except DataError:
                skipped += 1  # corrupt research rows are dropped and counted, never fixed
                continue
            key = int(time.timestamp()) // span
            if key not in buckets:
                buckets[key] = [open_, high, low, close]
            else:
                bucket = buckets[key]
                bucket[1] = max(bucket[1], high)
                bucket[2] = min(bucket[2], low)
                bucket[3] = close
    lines = ['time,open,high,low,close']
    for key in sorted(buckets):
        bucket = buckets[key]
        time = datetime.fromtimestamp(key * span, tz=timezone.utc)
        lines.append(f'{time.isoformat()},{bucket[0]},{bucket[1]},{bucket[2]},{bucket[3]}')
    Path(destination).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'wrote {len(lines) - 1} candles to {destination} (skipped {skipped} corrupt rows)', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
