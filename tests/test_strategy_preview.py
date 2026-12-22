"""Read-only EMA signal preview; no brokers or orders are involved."""
import unittest
from datetime import datetime, timedelta, timezone
from strategy_preview import ema_preview, PreviewError

class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,18,12,0,tzinfo=timezone.utc)
    def candles(self,closes):
        # Final bar is deliberately still forming; never used in computation.
        begin=self.now-timedelta(minutes=15*(len(closes)-1))
        return [{'time':(begin+timedelta(minutes=15*i)).isoformat(),'close':x} for i,x in enumerate(closes)]
    def test_direction_and_last_candle_never_used(self):
        rows=self.candles([1+i*.001 for i in range(30)])
        first=ema_preview(rows,'M15',now=self.now);self.assertEqual(first['signal'],'bullish');self.assertFalse(first['orders_submitted']);self.assertEqual(first['candles_used'],29)
        rows[-1]['close']=.001
        self.assertEqual(ema_preview(rows,'M15',now=self.now)['fast_ema'],first['fast_ema'])
        self.assertEqual(ema_preview(self.candles([2-i*.001 for i in range(30)]),'M15',now=self.now)['signal'],'bearish')
        self.assertEqual(ema_preview(self.candles([1]*30),'M15',now=self.now)['signal'],'neutral')
    def test_rejects_stale_incomplete_bad_input(self):
        rows=self.candles([1]*30)
        for invalid in ([], rows[:20], rows+[rows[-1]]*30):
            with self.assertRaises(PreviewError):ema_preview(invalid,'M15',now=self.now)
        with self.assertRaises(PreviewError):ema_preview(rows,'M1',now=self.now)
        with self.assertRaises(PreviewError):ema_preview(rows,'M15',now=self.now+timedelta(hours=2))
        with self.assertRaises(PreviewError):ema_preview(rows,'M15',now=self.now-timedelta(minutes=20))
        rows[5]['close']=float('nan')
        with self.assertRaises(PreviewError):ema_preview(rows,'M15',now=self.now)
    def test_rejects_gaps(self):
        rows=self.candles([1]*30);del rows[10]
        with self.assertRaises(PreviewError):ema_preview(rows,'M15',now=self.now)

    def test_rejects_duplicate_or_missing_time(self):
        rows=self.candles([1]*30);rows[10]['time']=rows[9]['time']
        with self.assertRaises(PreviewError):ema_preview(rows,'M15',now=self.now)
