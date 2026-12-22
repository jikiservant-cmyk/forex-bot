"""Read-only EMA strategy preview; it never submits or schedules orders."""
from datetime import datetime, timedelta, timezone
import math


class PreviewError(Exception):
    pass


def ema_preview(candles, timeframe, *, now=None):
    """Compare EMA(8) and EMA(21) on a recent demo bid-candle sample.

    Always discard the latest candle because it may still be forming. This
    deliberately does not infer profit, size, order eligibility or trade intent.
    """
    intervals = {'M5': 300, 'M15': 900, 'H1': 3600, 'H4': 14400}
    if timeframe not in intervals or not isinstance(candles, list) or not 22 <= len(candles) <= 50:
        raise PreviewError('Not enough candles for preview')
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise PreviewError('Invalid clock')
    rows = candles[:-1]  # Never use the last potentially incomplete bar.
    previous = None
    fast = slow = None
    try:
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('time'), str) or len(row['time']) > 80:
                raise ValueError
            opened = datetime.fromisoformat(row['time'].replace('Z', '+00:00'))
            if opened.tzinfo is None or (previous is not None and opened - previous != timedelta(seconds=intervals[timeframe])):
                raise ValueError
            price = row['close']
            if type(price) not in (float, int) or not math.isfinite(price) or not 0 < price < 1e15:
                raise ValueError
            fast = price if fast is None else fast + (price - fast) * 2 / 9
            slow = price if slow is None else slow + (price - slow) * 2 / 22
            previous = opened
        if previous + timedelta(seconds=intervals[timeframe]) > now or now - previous > timedelta(seconds=intervals[timeframe] * 5):
            raise ValueError  # stale/unfinished signal must not be represented as current
    except (KeyError, TypeError, ValueError, OverflowError):
        raise PreviewError('Candles invalid, stale or incomplete') from None
    return {'strategy':'ema_8_21', 'timeframe':timeframe, 'last_closed_candle':previous.isoformat(),
            'candles_used':len(rows), 'fast_ema':fast, 'slow_ema':slow,
            'signal':'bullish' if fast > slow else 'bearish' if fast < slow else 'neutral',
            'mode':'preview_only', 'orders_submitted':False}
