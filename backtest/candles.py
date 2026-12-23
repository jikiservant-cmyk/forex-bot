"""Candle loading and validation for backtesting.

Candle prices are treated as MID prices. When the source is BID-only (for
example Exness `price_type=bid` or Dukascopy bid exports), configure the full
typical spread in the cost model so buys and sells are charged accordingly.
"""
import csv
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


class DataError(Exception):
    pass


@dataclass(frozen=True)
class Candle:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


_TIME_HEADERS = ('time', 'timestamp', 'date', 'datetime', 'datetime utc')
_OHLC = ('open', 'high', 'low', 'close')


def _parse_time(value):
    v = str(value).strip()
    if re.fullmatch(r'\d{13}', v):
        return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc)
    if re.fullmatch(r'\d{10}', v):
        return datetime.fromtimestamp(int(v), tz=timezone.utc)
    if re.fullmatch(r'\d{8} \d{6}', v) or re.fullmatch(r'\d{14}', v):
        s = v if ' ' in v else v[:8] + ' ' + v[8:]
        return datetime.strptime(s, '%Y%m%d %H%M%S').replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(v.replace('Z', '+00:00'))
    except ValueError:
        raise DataError(f'Unparseable timestamp: {value!r}') from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_price(value):
    try:
        price = float(str(value).strip())
    except (TypeError, ValueError):
        raise DataError(f'Unparseable price: {value!r}') from None
    if not (0 < price < 1e15):
        raise DataError(f'Price out of range: {value!r}')
    return price


def _row_to_candle(mapping):
    try:
        time = _parse_time(mapping['time'])
        open_ = _parse_price(mapping['open'])
        high = _parse_price(mapping['high'])
        low = _parse_price(mapping['low'])
        close = _parse_price(mapping['close'])
    except KeyError as missing:
        raise DataError(f'Missing column: {missing}') from None
    if high < max(open_, close) or low > min(open_, close) or high < low:
        raise DataError(f'Inconsistent OHLC at {time.isoformat()}')
    volume = 0.0
    if 'volume' in mapping and str(mapping['volume']).strip() != '':
        try:
            volume = float(str(mapping['volume']).strip())
        except ValueError:
            raise DataError(f'Invalid volume at {time.isoformat()}') from None
    return Candle(time, open_, high, low, close, volume)


def load_csv(path):
    """Load candles from CSV. Accepts ',' or ';' delimiters, an optional header
    row (`time/timestamp/date/datetime` + `open,high,low,close`), timestamps as
    ISO-8601, epoch seconds/milliseconds, or `YYYYMMDD HHMMSS`, and positional
    rows `time,open,high,low,close[,volume]` without a header.

    Returns (candles, meta). Raises DataError on any malformed row, non-positive
    price or non-ascending timestamps.
    """
    text = Path(path).read_text(encoding='utf-8')
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise DataError('Empty data file')
    delimiter = ';' if (';' in lines[0] and lines[0].count(';') >= lines[0].count(',')) else ','
    rows = list(csv.reader(lines, delimiter=delimiter))
    first = [cell.strip().lower() for cell in rows[0]]
    header = None
    if any(cell in _TIME_HEADERS for cell in first) and all(cell in first for cell in _OHLC):
        header = {name: first.index(name) for name in _OHLC}
        header['time'] = first.index(next(cell for cell in first if cell in _TIME_HEADERS))
        for vol_name in ('volume', 'tick_volume', 'vol'):
            if vol_name in first:
                header['volume'] = first.index(vol_name)
                break
        rows = rows[1:]
    elif not rows[0][0].replace('.', '', 1).isdigit() and not rows[0][0][:4].isdigit():
        raise DataError('Unrecognized header row')
    if not rows:
        raise DataError('No data rows')
    candles = []
    for index, row in enumerate(rows):
        if header is not None:
            mapping = {name: row[header[name]] for name in ('time',) + _OHLC}
            if 'volume' in header:
                mapping['volume'] = row[header['volume']]
        else:
            if len(row) < 5:
                raise DataError(f'Row {index + 1} has fewer than 5 columns')
            mapping = {'time': row[0], 'open': row[1], 'high': row[2], 'low': row[3], 'close': row[4]}
            if len(row) >= 6:
                mapping['volume'] = row[5]
        candles.append(_row_to_candle(mapping))
    previous = None
    deltas = {}
    for candle in candles:
        if previous is not None:
            if candle.time <= previous.time:
                raise DataError('Timestamps are not strictly ascending')
            seconds = int((candle.time - previous.time).total_seconds())
            deltas[seconds] = deltas.get(seconds, 0) + 1
        previous = candle
    step = max(deltas, key=deltas.get) if deltas else 0
    gaps = sum(count for seconds, count in deltas.items() if step and seconds > step)
    meta = {'rows': len(candles), 'start': candles[0].time.isoformat(), 'end': candles[-1].time.isoformat(),
            'interval_seconds': step, 'gap_bars': gaps, 'delimiter': delimiter}
    return candles, meta


def resample(candles, minutes):
    """Aggregate candles into `minutes` buckets (UTC-aligned). Open is the first
    open, high/low the extremes, close the last close of each bucket."""
    if type(minutes) is not int or minutes < 1:
        raise DataError('Invalid resample interval')
    if not candles:
        raise DataError('No candles to resample')
    span_seconds = minutes * 60
    buckets = {}
    for candle in candles:
        key = int(candle.time.timestamp()) // span_seconds
        if key not in buckets:
            buckets[key] = [candle.time, candle.open, candle.high, candle.low, candle.close, candle.volume]
        else:
            bucket = buckets[key]
            bucket[2] = max(bucket[2], candle.high)
            bucket[3] = min(bucket[3], candle.low)
            bucket[4] = candle.close
            bucket[5] += candle.volume
    output = []
    for key in sorted(buckets):
        bucket = buckets[key]
        time = datetime.fromtimestamp(key * span_seconds, tz=timezone.utc)
        if bucket[2] < max(bucket[1], bucket[4]) or bucket[3] > min(bucket[1], bucket[4]) or bucket[2] < bucket[3]:
            raise DataError('Inconsistent OHLC while resampling')
        output.append(Candle(time, bucket[1], bucket[2], bucket[3], bucket[4], bucket[5]))
    return output
