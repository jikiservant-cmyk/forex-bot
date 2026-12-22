import unittest
from datetime import datetime, timedelta, timezone

from backtest.candles import Candle
from backtest.costs import PctCostModel, CostModel
from backtest.engine import run
from backtest.indicators import IndicatorFactory
from backtest.strategies import (_ny_offset_minutes, _ny_local, _confirmed_swings,
                                 EmaTrendCross, IctSilverBullet,
                                 research_grid, strategy_for_params)

BASE = datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc)   # winter: NY = UTC-5
STEP = timedelta(minutes=15)


def bars(rows, start=BASE, step=STEP):
    return [Candle(start + step * i, o, h, l, c) for i, (o, h, l, c) in enumerate(rows)]


class StubIndicator:
    def __init__(self, closes, emas):
        self._closes = closes
        self._emas = emas

    def close(self, i):
        return self._closes[i]

    def ema(self, period):
        return self._emas[period]


class PositionStub:
    def __init__(self, side, entry_index):
        self.side = side
        self.entry_index = entry_index


class NyTimeTests(unittest.TestCase):
    def test_offsets_and_local_time(self):
        self.assertEqual(_ny_offset_minutes(datetime(2024, 1, 15, tzinfo=timezone.utc)), -300)
        self.assertEqual(_ny_offset_minutes(datetime(2024, 7, 15, tzinfo=timezone.utc)), -240)
        # DST boundaries 2024: Mar 10 07:00 UTC -> EDT, Nov 3 06:00 UTC -> EST
        self.assertEqual(_ny_offset_minutes(datetime(2024, 3, 10, 6, 59, tzinfo=timezone.utc)), -300)
        self.assertEqual(_ny_offset_minutes(datetime(2024, 3, 10, 7, 0, tzinfo=timezone.utc)), -240)
        self.assertEqual(_ny_offset_minutes(datetime(2024, 11, 3, 5, 59, tzinfo=timezone.utc)), -240)
        self.assertEqual(_ny_offset_minutes(datetime(2024, 11, 3, 6, 0, tzinfo=timezone.utc)), -300)
        self.assertEqual(_ny_local(datetime(2024, 1, 15, 15, 0, tzinfo=timezone.utc)).hour, 10)


class SwingTests(unittest.TestCase):
    def test_confirmed_swings_are_causal(self):
        rows = [(1.0, 1.0 + 0.001 * (5 - abs(5 - i)), 1.0, 1.0) for i in range(12)]
        candles = bars(rows)
        highs, lows = _confirmed_swings(candles, 2)
        peak = [(c, v) for c, v in highs if abs(v - 1.005) < 1e-9]
        self.assertTrue(peak)
        confirm, value = peak[0]
        self.assertEqual(confirm, 5 + 2)          # confirmed 2 bars after the peak
        self.assertAlmostEqual(value, 1.005)


class EmaTrendCrossTests(unittest.TestCase):
    def test_cross_entry_filter_and_percent_stop(self):
        closes = [1.0, 1.0, 1.0, 1.0, 1.0, 1.0]
        fast = [0.9, 0.9, 1.1, 1.1, 1.1, 1.1]
        slow = [1.0] * 6
        trend = [0.5] * 6
        ind = StubIndicator(closes, {12: fast, 26: slow, 200: trend})
        strategy = EmaTrendCross(fast=12, slow=26, trend_ema=200, stop_pct=1.0)
        decision = strategy.decide(2, ind, None)                  # cross up in trend
        self.assertEqual(decision.kind, 'enter_long')
        self.assertAlmostEqual(decision.stop_loss, 0.99)
        self.assertGreater(decision.take_profit, 1.0)            # far no-op target
        below = StubIndicator(closes, {12: fast, 26: slow, 200: [2.0] * 6})
        self.assertIsNone(strategy.decide(2, below, None))        # trend filter blocks
        self.assertIsNone(strategy.decide(2, ind, PositionStub('long', 0)))   # cross-up is no exit
        # exit fires on the DOWN cross:
        fast_down = [1.1, 1.1, 0.9, 0.9, 0.9, 0.9]
        ind_down = StubIndicator(closes, {12: fast_down, 26: slow, 200: trend})
        self.assertEqual(strategy.decide(2, ind_down, PositionStub('long', 0)).kind, 'exit')

    def test_trade_direction_filter(self):
        closes = [1.0] * 6
        fast = [0.9, 0.9, 1.1, 1.1, 1.1, 1.1]
        slow = [1.0] * 6
        ind = StubIndicator(closes, {12: fast, 26: slow})
        strategy = EmaTrendCross(fast=12, slow=26, trend_ema=0, stop_pct=1.0, trade='short')
        self.assertIsNone(strategy.decide(2, ind, None))


class SilverBulletTests(unittest.TestCase):
    def _flat(self, n, price=1.0):
        return [(price, price + 0.0002, price - 0.0002, price)] * n

    def _gap_series(self, gap_hour_utc=15):
        """Flat warmup, then a bullish FVG with middle candle at gap_hour_utc, then a retest."""
        rows = self._flat(32)
        t0 = BASE  # 12:00 UTC
        # index of the 15:00 UTC bar within the flat block: bars are 15-min steps from 12:00
        offset = (gap_hour_utc - 12) * 4            # bar index of the c1 bar
        # ensure the flat block covers it
        while len(rows) < offset + 8:
            rows.append((1.0, 1.0002, 0.9998, 1.0))
        rows[offset] = (1.0, 1.0002, 0.9998, 1.0)                     # c1
        rows[offset + 1] = (1.0, 1.0062, 0.9998, 1.0060)              # c2 displacement (body 0.006)
        rows[offset + 2] = (1.0060, 1.0070, 1.0030, 1.0065)           # c3: gap [1.0002, 1.0030]
        rows[offset + 3] = (1.0060, 1.0065, 1.0025, 1.0035)           # retest bar: low <= 1.0030
        while len(rows) < offset + 26:
            rows.append((1.0035, 1.0040, 1.0030, 1.0035))
        return bars(rows), offset

    def _strategy(self, candles, **params):
        base = dict(window='am', bias='both', trend_ema=50, swing=5, displacement=1.5,
                    min_gap=0.25, entry='edge', wait_bars=20, stop_buffer=0.5,
                    target='liquidity', rr=2.0, atr_period=14,
                    close_at_ny_close=True, trade='both')
        base.update(params)
        strategy = IctSilverBullet(**base)
        indicator = strategy.indicators(candles)
        return strategy, indicator

    def test_gap_forms_and_retest_enters_at_next_open_semantics(self):
        candles, offset = self._gap_series(gap_hour_utc=15)   # 15:00 UTC = 10:00 NY
        strategy, ind = self._strategy(candles)
        self.assertIsNone(strategy.decide(offset + 2, ind, None))     # gap bar: no entry yet
        decision = strategy.decide(offset + 3, ind, None)             # retest bar
        self.assertEqual(decision.kind, 'enter_long')
        self.assertAlmostEqual(decision.stop_loss, 0.9998 - 0.5 * ind.atr(14)[offset + 3], places=6)
        risk = 1.0030 - decision.stop_loss
        self.assertAlmostEqual(decision.take_profit, 1.0030 + 2.0 * risk, places=6)  # fallback R multiple

    def test_window_filter_blocks_out_of_hour_gap(self):
        candles, offset = self._gap_series(gap_hour_utc=12)   # 07:00 NY: outside AM window
        strategy, ind = self._strategy(candles)
        for i in range(offset, offset + 6):
            self.assertIsNone(strategy.decide(i, ind, None))

    def test_first_gap_only_per_day_and_window(self):
        candles, offset = self._gap_series(gap_hour_utc=15)
        # bar16 = c3 of a SECOND qualifying bullish gap (c1=bar14=c3 of gap1, c2=bar15)
        rows = [(c.open, c.high, c.low, c.close) for c in candles]
        rows[offset + 4] = (1.0085, 1.0095, 1.0080, 1.0090)    # c3.low 1.0080 > c1.high 1.0070
        candles2 = bars(rows)
        strategy, ind = self._strategy(candles2)
        self.assertIsNone(strategy.decide(offset + 2, ind, None))    # gap bar arms the setup
        self.assertIsNotNone(strategy._active)
        self.assertEqual(strategy.decide(offset + 3, ind, None).kind, 'enter_long')  # retest fires
        self.assertIsNone(strategy.decide(offset + 4, ind, None))     # gap2 forms same slot -> ignored
        self.assertIsNone(strategy._active)

    def test_ny_close_exit(self):
        candles, offset = self._gap_series()
        strategy, ind = self._strategy(candles)
        # 21:00 UTC = 16:00 NY (winter). Place a bar there and one before.
        self.assertIsNone(strategy.decide(offset, ind, PositionStub('long', 0)))
        late = bars(self._flat(4), start=datetime(2024, 1, 15, 20, 45, tzinfo=timezone.utc))
        strategy2, ind2 = self._strategy(late)
        self.assertIsNone(strategy2.decide(0, ind2, PositionStub('long', 0)))   # 15:45 NY: too early
        self.assertEqual(strategy2.decide(1, ind2, PositionStub('long', 0)).kind, 'exit')  # 16:00 NY
        self.assertIsNone(strategy2.decide(2, ind2, PositionStub('long', 0)))   # 16:15: already closed

    def test_bias_last_sweep_gates_direction(self):
        candles, offset = self._gap_series()
        strategy, ind = self._strategy(candles, bias='last_sweep')
        # inject a synthetic sweep-of-lows before the gap: bar with low below swing low, close above
        self.assertFalse(strategy._bias_ok('bearish', offset + 2, ind))   # no sweep yet -> no trades
        # craft: place a sweep bar by monkey-patching the swing series
        strategy._last_lo = [1.0001] * len(candles)
        rows = [(c.open, c.high, c.low, c.close) for c in candles]
        rows[offset] = (1.0, 1.0002, 0.9990, 1.0005)     # sweeps 1.0001 low, closes above
        candles2 = bars(rows)
        strategy2, ind2 = self._strategy(candles2, bias='last_sweep')
        strategy2._last_lo = [1.0001] * len(candles2)
        self.assertEqual(strategy2._latest_sweep(offset + 2), 'bullish')
        self.assertTrue(strategy2._bias_ok('bullish', offset + 2, ind2))
        self.assertFalse(strategy2._bias_ok('bearish', offset + 2, ind2))


class PctCostTests(unittest.TestCase):
    def test_percentage_fills_and_commission_round_turn(self):
        model = PctCostModel(spread_pct=0.0004, slippage_pct=0.0002,
                             commission_pct=0.001, digits=8).validate()
        buy = model.buy_fill(50000.0)
        self.assertAlmostEqual(buy, 50000.0 * (1 + 0.0002 + 0.0002), places=4)
        sell = model.sell_fill(51000.0)
        self.assertAlmostEqual(sell, 51000.0 * (1 - 0.0002 - 0.0002), places=4)
        commission = model.commission()
        expected = 0.001 * (50000.0 + 51000.0) * model.lots * model.contract_size
        self.assertAlmostEqual(commission, expected, places=6)
        self.assertEqual(model.commission(), 0.0)   # reset after each call


class GridTests(unittest.TestCase):
    def test_new_family_grids_build(self):
        for family in ('ema_trend_cross', 'ict_silver_bullet'):
            for point in research_grid(family):
                strategy_for_params(point)


class EngineIntegrationTests(unittest.TestCase):
    def test_ema_trend_cross_runs_end_to_end(self):
        rows = []
        price = 1.10
        for i in range(400):
            price += 0.0004 if (i // 25) % 2 == 0 else -0.0003
            rows.append((price, price + 0.001, price - 0.001, price + 0.0002))
        candles = bars(rows, start=datetime(2013, 1, 1, tzinfo=timezone.utc),
                       step=timedelta(days=1))
        strategy = EmaTrendCross(fast=12, slow=26, trend_ema=0, stop_pct=1.0)
        trades = run(candles, strategy, CostModel().validate())
        self.assertIsInstance(trades, list)
        for trade in trades:
            self.assertIn(trade.exit_reason, ('stop', 'target', 'signal', 'end_of_data'))


if __name__ == '__main__':
    unittest.main()
