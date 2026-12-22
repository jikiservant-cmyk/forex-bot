"""Tests for candidate-hunt components: resampling, new indicators, new strategy
families, time stops and the research/holdout orchestration."""
import unittest
from datetime import datetime, timedelta, timezone

from backtest.candles import Candle, DataError, resample
from backtest.costs import CostModel
from backtest.engine import run
from backtest.indicators import IndicatorFactory
from backtest.strategies import (DonchianBreakout, TrendPullback, SqueezeBreakout,
                                 ConnorsRsi2, TimeSeriesMomentum, SessionBreakout,
                                 AdxDonchian, BbRsiReversion, IbsReversion, TurtleSoup,
                                 VolatilityBreakout, MacdCross, IchimokuCross, SuperTrendFlip,
                                 research_grid, strategy_for_params)
from backtest.hunt import hunt

BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
STEP = timedelta(minutes=15)
COSTS = CostModel(spread=0.00008, slippage=0.00002, commission_per_lot_round_turn=7.0,
                  swap_long_per_night=-0.5, swap_short_per_night=-0.5,
                  contract_size=100000, lots=0.01, digits=5)


def make_candles(rows):
    return [Candle(BASE + STEP * i, *row) for i, row in enumerate(rows)]


class IndicatorTests(unittest.TestCase):
    def test_rsi_bounds_and_direction(self):
        rising = [1.0 + 0.01 * i for i in range(20)]
        candles = make_candles([(p, p, p, p) for p in rising])
        values = IndicatorFactory(candles).rsi(5)
        self.assertGreater(values[-1], 90)
        falling = [2.0 - 0.01 * i for i in range(20)]
        candles = make_candles([(p, p, p, p) for p in falling])
        values = IndicatorFactory(candles).rsi(5)
        self.assertLess(values[-1], 10)

    def test_rolling_high_low_exclusive_window_semantics(self):
        rows = [(1.0, 1.0 + i * 0.1, 1.0 - i * 0.1, 1.0) for i in range(5)]
        candles = make_candles(rows)
        indicator = IndicatorFactory(candles)
        self.assertAlmostEqual(indicator.rolling_high(3)[2], 1.2 + 1e-9, places=6)
        self.assertAlmostEqual(indicator.rolling_high(3)[4], 1.4 + 1e-9, places=6)
        self.assertAlmostEqual(indicator.rolling_low(3)[4], 1.0 - 4 * 0.1, places=6)

    def test_bollinger_symmetric(self):
        candles = make_candles([(1.0, 1.0, 1.0, 1.0)] * 20)
        upper, lower = IndicatorFactory(candles).bollinger(20, 2.0)
        self.assertAlmostEqual(upper[-1], 1.0)
        self.assertAlmostEqual(lower[-1], 1.0)

    def test_resample_aggregates_ohlc(self):
        rows = [(1.0, 1.1, 0.9, 1.05), (1.05, 1.2, 1.0, 1.1), (1.1, 1.15, 1.05, 1.12), (1.12, 1.13, 1.11, 1.13)]
        candles = make_candles(rows)  # four 15-minute bars -> one hourly bar
        hourly = resample(candles, 60)
        self.assertEqual(len(hourly), 1)
        bar = hourly[0]
        self.assertEqual(bar.time, BASE)
        self.assertEqual((bar.open, bar.high, bar.low, bar.close), (1.0, 1.2, 0.9, 1.13))

    def test_resample_rejects_bad_interval(self):
        with self.assertRaises(DataError):
            resample(make_candles([(1.0, 1.0, 1.0, 1.0)]), 0)


class FakeInd:
    def __init__(self, series, closes, atr=0.01):
        self.series = series
        self._closes = closes
        self._atr_values = [atr] * len(closes)

    def ema(self, period):
        return self.series[('ema', period)]

    def atr(self, period):
        return self._atr_values

    def close(self, i):
        return self._closes[i]

    def rsi(self, period):
        return self.series[('rsi', period)]

    def momentum(self, period):
        return self.series[('mom', period)]

    def adx(self, period):
        return self.series[('adx', period)]

    def candle(self, i):
        return self.candles[i]

    def ema(self, period):
        return self.series[('ema', period)]

    def macd(self, fast=12, slow=26, signal=9):
        return self.series[('macd', fast, slow, signal)]

    def supertrend(self, period=10, mult=3.0):
        return self.series[('supertrend', period, mult)]

    def rolling_high(self, period):
        return self.series[('high', period)]

    def rolling_low(self, period):
        return self.series[('low', period)]

    def bollinger(self, period, mult):
        return self.series[('bb', period, mult)]

    def sma(self, period):
        return self.series[('sma', period)]


class PositionStub:
    def __init__(self, side, entry_index):
        self.side = side
        self.entry_index = entry_index


class StrategyFamilyTests(unittest.TestCase):
    def test_donchian_breakout_and_channel_exit(self):
        closes = [1.0] * 6
        series = {('high', 3): [0.9, 0.9, 0.9, 0.9, 0.9, 0.9],
                  ('low', 3): [0.5, 0.5, 0.5, 0.5, 0.5, 0.5],
                  ('ema', 200): [1.0] * 6}
        ind = FakeInd(series, closes)
        strategy = DonchianBreakout(entry_n=3, exit_n=2, atr_period=1, sl_atr=2.0, trend=0)
        decision = strategy.decide(5, ind, None)   # close 1.0 > prior high 0.9
        self.assertEqual(decision.kind, 'enter_long')
        ind2 = FakeInd({**series, ('low', 2): [0.9] * 6, ('high', 2): [1.5] * 6}, closes)
        self.assertIsNone(strategy.decide(5, ind2, PositionStub('long', 2)))  # still above channel
        ind3 = FakeInd({**series, ('low', 2): [1.5] * 6, ('high', 2): [1.5] * 6}, closes)
        self.assertEqual(strategy.decide(5, ind3, PositionStub('long', 2)).kind, 'exit')  # close < prior low

    def test_donchian_trend_filter_blocks_counter_trend(self):
        closes = [1.0] * 6
        series = {('high', 3): [0.9] * 6, ('low', 3): [0.5] * 6, ('ema', 200): [2.0] * 6}
        ind = FakeInd(series, closes)
        strategy = DonchianBreakout(entry_n=3, exit_n=2, atr_period=1, sl_atr=2.0, trend=200)
        self.assertIsNone(strategy.decide(5, ind, None))  # close below regime -> no long

    def test_time_stop_exits_after_configured_bars(self):
        closes = [1.0] * 6
        series = {('high', 3): [0.9] * 6, ('low', 3): [0.5] * 6,
                  ('high', 2): [0.9] * 6, ('low', 2): [0.5] * 6, ('ema', 200): [1.0] * 6}
        ind = FakeInd(series, closes)
        strategy = DonchianBreakout(entry_n=3, exit_n=2, atr_period=1, sl_atr=2.0, trend=0, time_stop=3)
        self.assertIsNone(strategy.decide(4, ind, PositionStub('long', 2)))
        self.assertEqual(strategy.decide(5, ind, PositionStub('long', 2)).kind, 'exit')

    def test_pullback_requires_trend_and_rsi_zone(self):
        closes = [1.0] * 4
        up = FakeInd({('ema', 100): [0.5] * 4, ('rsi', 7): [50, 50, 39, 38]}, closes)
        strategy = TrendPullback(trend=100, rsi_period=7, rsi_entry=40.0, rsi_exit=75.0,
                                 atr_period=1, sl_atr=1.5, rr=2.0)
        self.assertEqual(strategy.decide(3, up, None).kind, 'enter_long')
        down_regime = FakeInd({('ema', 100): [2.0] * 4, ('rsi', 7): [50, 50, 39, 38]}, closes)
        self.assertIsNone(strategy.decide(3, down_regime, None))
        recovered = FakeInd({('ema', 100): [0.5] * 4, ('rsi', 7): [50, 50, 39, 80]}, closes)
        self.assertIsNone(strategy.decide(3, recovered, None))  # no longer in the zone

    def test_squeeze_only_fires_after_contraction(self):
        closes = [1.0] * 4
        squeezed_bb = ([1.1] * 4, [0.9] * 4)
        wide_bb = ([1.5] * 4, [0.5] * 4)
        squeeze = FakeInd({('bb', 20, 2.0): squeezed_bb, ('sma', 20): [1.0] * 4}, closes, atr=0.1)
        strategy = SqueezeBreakout(bb_period=20, bb_mult=2.0, kc_mult=1.5, kc_atr=1,
                                   atr_period=1, sl_atr=1.5, rr=3.0, time_stop=40)
        self.assertIsNone(strategy.decide(3, squeeze, None))  # squeezed but no breakout
        rising = [1.0, 1.0, 1.0, 1.2]
        squeeze_up = FakeInd({('bb', 20, 2.0): squeezed_bb, ('sma', 20): [1.0] * 4}, rising, atr=0.1)
        self.assertEqual(strategy.decide(3, squeeze_up, None).kind, 'enter_long')
        not_squeezed = FakeInd({('bb', 20, 2.0): wide_bb, ('sma', 20): [1.0] * 4}, rising, atr=0.1)
        self.assertIsNone(strategy.decide(3, not_squeezed, None))

    def test_family_dispatch(self):
        self.assertIsInstance(strategy_for_params({'family': 'donchian', 'entry_n': 3, 'exit_n': 2}), DonchianBreakout)
        self.assertIsInstance(strategy_for_params({'family': 'pullback', 'trend': 100, 'rsi_period': 7}), TrendPullback)
        self.assertIsInstance(strategy_for_params({'family': 'squeeze'}), SqueezeBreakout)
        for family in ('donchian', 'pullback', 'squeeze'):
            self.assertTrue(research_grid(family))


class HuntTests(unittest.TestCase):
    def _walk(self, n, seed=3):
        import random
        rng = random.Random(seed)
        candles, price = [], 1.10
        for i in range(n):
            open_ = price
            close = price + rng.gauss(0, 0.0012)
            high = max(open_, close) + abs(rng.gauss(0, 0.0005))
            low = min(open_, close) - abs(rng.gauss(0, 0.0005))
            candles.append(Candle(BASE + STEP * i, open_, high, low, close))
            price = close
        return candles

    def test_hunt_keeps_holdout_sealed_when_nothing_passes(self):
        candles = self._walk(4200)
        meta = {'rows': len(candles), 'start': candles[0].time.isoformat(), 'end': candles[-1].time.isoformat()}
        holdout_from = (BASE + STEP * 3200)
        result = hunt(candles, meta, COSTS, holdout_from=holdout_from,
                      timeframes=('M15',), families=('squeeze',), seed=1,
                      min_oos_trades=200, do_final=True)  # impossible gate -> holdout stays sealed
        self.assertEqual(result['final_sections'], [])
        self.assertEqual(len(result['results']), 1)
        self.assertFalse(result['results'][0]['research']['verdict']['pass'])

    def test_hunt_is_reproducible(self):
        candles = self._walk(2600)
        meta = {'rows': len(candles), 'start': candles[0].time.isoformat(), 'end': candles[-1].time.isoformat()}
        holdout_from = (BASE + STEP * 2000)
        kwargs = dict(holdout_from=holdout_from, timeframes=('M15',), families=('pullback',),
                      seed=2, min_oos_trades=5, do_final=False)
        first = hunt(candles, meta, COSTS, **kwargs)
        second = hunt(candles, meta, COSTS, **kwargs)
        self.assertEqual(first['results'][0]['research']['stats'], second['results'][0]['research']['stats'])


if __name__ == '__main__':
    unittest.main()


class ResampleCliTests(unittest.TestCase):
    def test_streams_and_skips_corrupt_rows_with_count(self):
        import sys
        import tempfile
        from pathlib import Path
        from backtest.resample_cli import main as resample_main
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'm1.csv'
            source.write_text(
                '20240101 000000;1.1;1.2;1.0;1.15;0\n'
                '20240101 000100;-.0001;1.2;1.0;1.15;0\n'   # corrupt price -> skipped
                '20240101 000200;1.15;1.25;1.1;1.2;0\n')
            out = Path(tmp) / 'h1.csv'
            code = resample_main([sys.argv[0], str(out), 60, str(source)])
            self.assertEqual(code, 0)
            rows = out.read_text().strip().splitlines()
            self.assertEqual(len(rows), 2)  # header + one aggregated candle
            self.assertIn('1.25', rows[1])  # high carried through


class ResearchSkillsTests(unittest.TestCase):
    def test_adx_rises_in_a_trend_and_stays_low_when_flat(self):
        rising = [1.0 + 0.002 * i for i in range(80)]
        trend_candles = make_candles([(p, p + 0.001, p - 0.001, p) for p in rising])
        trend_adx = IndicatorFactory(trend_candles).adx(14)
        self.assertGreater(trend_adx[-1], 25)
        flat_candles = make_candles([(1.0, 1.001, 0.999, 1.0)] * 80)
        flat_adx = IndicatorFactory(flat_candles).adx(14)
        self.assertLess(flat_adx[-1], trend_adx[-1])

    def test_momentum_lookback(self):
        closes = [1.0, 1.1, 1.2, 1.32]
        candles = make_candles([(p, p, p, p) for p in closes])
        momentum = IndicatorFactory(candles).momentum(2)
        self.assertAlmostEqual(momentum[3], 0.2)
        self.assertEqual(momentum[0], 0.0)

    def test_connors_rsi2_rules(self):
        closes = [1.0] * 5
        series = {('rsi', 2): [50, 50, 5, 80, 80], ('sma', 200): [0.5] * 5, ('sma', 5): [1.5] * 5}
        ind = FakeInd(series, closes)
        strategy = ConnorsRsi2(trend_sma=200, exit_sma=5, entry_rsi=10.0, exit_rsi=65.0)
        decision = strategy.decide(2, ind, None)   # deep RSI dip in uptrend
        self.assertEqual(decision.kind, 'enter_long')
        self.assertEqual(strategy.decide(3, ind, PositionStub('long', 0)).kind, 'exit')  # RSI recovered
        below = FakeInd({**series, ('sma', 200): [2.0] * 5}, closes)
        self.assertIsNone(strategy.decide(2, below, None))  # downtrend blocks long

    def test_tsmom_sign_and_threshold(self):
        closes = [1.0] * 6
        series_up = {('mom', 2): [0, 0, 0.05, 0.05, 0.05, 0.05]}
        series_flat = {('mom', 2): [0, 0, 0.005, 0.005, 0.005, 0.005]}
        up = FakeInd(series_up, closes)
        flat = FakeInd(series_flat, closes)
        strategy = TimeSeriesMomentum(lookback=2, threshold=0.02, exit_frac=0.5)
        self.assertEqual(strategy.decide(3, up, None).kind, 'enter_long')
        self.assertIsNone(strategy.decide(3, flat, None))            # inside dead zone
        self.assertEqual(strategy.decide(3, up, PositionStub('short', 0)).kind, 'exit')  # sign flipped

    def test_session_breakout_fires_once_per_day(self):
        base = datetime(2024, 1, 2, 0, 0, tzinfo=timezone.utc)
        rows = []
        for hour in range(8):
            rows.append((base + timedelta(hours=hour), 1.0, 1.01, 0.99, 1.0))   # Asian range 0.99-1.01
        rows.append((base + timedelta(hours=8), 1.0, 1.01, 0.99, 1.0))
        candles = [Candle(t, o, h, l, c) for t, o, h, l, c in rows]
        indicator = IndicatorFactory(candles)
        strategy = SessionBreakout(session_end=7, breakout_hour=7, buffer_atr=0.0, rr=2.0, time_stop=13)
        decision = strategy.decide(7, indicator, None)   # 07:00 bar, close 1.0 == range middle -> no break
        self.assertIsNone(decision)
        breakout = [Candle(t, o, h, l, c) for t, o, h, l, c in rows]
        breakout[7] = Candle(base + timedelta(hours=7), 1.0, 1.05, 0.99, 1.04)  # closes above range
        decision = strategy.decide(7, IndicatorFactory(breakout), None)
        self.assertEqual(decision.kind, 'enter_long')
        self.assertAlmostEqual(decision.stop_loss, 0.99)
        second = strategy.decide(8, IndicatorFactory(breakout), None)  # 08:00 bar: not the decision hour
        self.assertIsNone(second)

    def test_bb_rsi_reversion_gates(self):
        closes = [1.0] * 4
        series = {('bb', 20, 2.0): ([1.2] * 4, [0.95] * 4), ('sma', 20): [1.1] * 4,
                  ('sma', 50): [0.5] * 4, ('rsi', 7): [50, 50, 25, 25]}
        low_close = [1.0, 1.0, 0.9, 0.9]
        ranging = FakeInd(series, low_close, atr=0.01)
        ranging.series[('adx', 14)] = [10.0] * 4
        strategy = BbRsiReversion(adx_max=25.0, trend_sma=50, rsi_entry=30.0, rsi_exit=50.0)
        self.assertEqual(strategy.decide(3, ranging, None).kind, 'enter_long')  # below band, RSI low, range regime
        trending = FakeInd(series, low_close, atr=0.01)
        trending.series[('adx', 14)] = [40.0] * 4
        self.assertIsNone(strategy.decide(3, trending, None))                  # ADX gate blocks
        under_trend = FakeInd({**series, ('sma', 50): [2.0] * 4}, low_close, atr=0.01)
        under_trend.series[('adx', 14)] = [10.0] * 4
        self.assertIsNone(strategy.decide(3, under_trend, None))               # trend gate blocks

    def test_research_grids_cover_all_new_families(self):
        for family in ('ema_cross', 'ema_cross_regime', 'connors_rsi2', 'tsmom',
                       'session_breakout', 'adx_donchian', 'bb_rsi_reversion',
                       'ibs', 'turtle_soup', 'volatility_breakout', 'macd_cross',
                       'ichimoku_cross', 'supertrend_flip'):
            grid = research_grid(family)
            self.assertTrue(all(point['family'] == family for point in grid))
            for point in grid:
                strategy_for_params(point)  # every grid point must build

    def test_ibs_rules(self):
        rows = [(1.0, 1.02, 0.99, 0.992),   # IBS ~0.067 -> long signal
                (1.0, 1.05, 1.00, 1.04),   # close > prev close -> exit
                (1.04, 1.04, 1.00, 1.005),
                (1.005, 1.01, 1.00, 1.006)]
        ind = IndicatorFactory(make_candles(rows))
        strategy = IbsReversion(entry_ibs=0.2, trend_sma=0)
        self.assertEqual(strategy.decide(0, ind, None).kind, 'enter_long')
        self.assertEqual(strategy.decide(1, ind, PositionStub('long', 0)).kind, 'exit')

    def test_turtle_soup_raid_and_reclaim(self):
        # 20-bar range 0.99-1.01, then a raid below 0.99 that closes back above
        rows = [(1.0, 1.01, 0.99, 1.0)] * 26
        rows.append((1.0, 1.0, 0.995, 0.985))    # bar 26: raid below old low, close below too
        rows.append((0.985, 1.005, 0.984, 1.0))  # bar 27: reclaim - low < 0.99, close > 0.99
        ind = IndicatorFactory(make_candles(rows))
        strategy = TurtleSoup(lookback=20, min_age=4, rr=2.0, time_stop=6)
        self.assertIsNone(strategy.decide(26, ind, None))           # no reclaim on the raid bar
        decision = strategy.decide(27, ind, None)                    # reclaim
        self.assertEqual(decision.kind, 'enter_long')
        self.assertLess(decision.stop_loss, 0.984)
        self.assertEqual(strategy.decide(33, ind, PositionStub('long', 27)).kind, 'exit')  # time stop

    def test_volatility_breakout_trigger(self):
        rows = [(1.0, 1.0, 1.0, 1.0),
                (1.0, 1.02, 0.98, 1.0),          # prev range 0.04
                (1.0, 1.03, 1.0, 1.03),          # close > open + 0.25*0.04 = 1.01 -> long
                (1.03, 1.03, 1.02, 1.025)]
        ind = IndicatorFactory(make_candles(rows))
        strategy = VolatilityBreakout(k=0.25, hold=1)
        self.assertEqual(strategy.decide(2, ind, None).kind, 'enter_long')
        self.assertEqual(strategy.decide(3, ind, PositionStub('long', 2)).kind, 'exit')  # hold=1

    def test_macd_cross_rules(self):
        n = 6
        series = {('macd', 12, 26, 9): ([0.0] * n, [0.0] * n), ('ema', 200): [0.5] * n}
        series[('macd', 12, 26, 9)] = ([0.0, 0.0, 1.0, 1.0, -1.0, -1.0], [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        ind = FakeInd(series, [1.0] * n, atr=0.01)
        strategy = MacdCross(trend=200, sl_atr=2.0)
        self.assertEqual(strategy.decide(2, ind, None).kind, 'enter_long')          # cross up in trend
        self.assertEqual(strategy.decide(4, ind, PositionStub('long', 2)).kind, 'exit')  # cross down
        below = FakeInd({**series, ('ema', 200): [2.0] * n}, [1.0] * n, atr=0.01)
        self.assertIsNone(strategy.decide(2, below, None))                          # trend filter blocks

    def test_ichimoku_cross_and_kumo(self):
        n = 60
        flat = IndicatorFactory(make_candles([(1.0, 1.0, 1.0, 1.0)] * n))
        strategy = IchimokuCross(kumo_filter=True, time_stop=30)
        self.assertIsNone(strategy.decide(n - 2, flat, None))   # flat series: tenkan == kijun, no cross
        # rising series: tenkan tracks price; a cross needs a pivot
        up_rows = [(1.0 + 0.001 * i, 1.0 + 0.001 * i, 1.0 + 0.001 * i, 1.0 + 0.001 * i) for i in range(n)]
        up_rows += [(1.06, 1.061, 1.06, 1.061)] * 5
        up = IndicatorFactory(make_candles(up_rows))
        for i in range(n - 2, n + 4):
            decision = strategy.decide(i, up, None)
            self.assertTrue(decision is None or decision.kind in ('enter_long', 'enter_short'))

    def test_supertrend_flip_uses_direction(self):
        n = 5
        series = {('supertrend', 10, 3.0): ([1, 1, -1, -1, 1], [1.0] * n)}
        ind = FakeInd(series, [1.0] * n, atr=0.01)
        strategy = SuperTrendFlip(period=10, mult=3.0)
        self.assertEqual(strategy.decide(2, ind, None).kind, 'enter_short')          # flip to -1
        self.assertEqual(strategy.decide(2, ind, PositionStub('long', 0)).kind, 'exit')
        self.assertEqual(strategy.decide(4, ind, None).kind, 'enter_long')           # flip to +1

    def test_macd_indicator_matches_ema_difference(self):
        closes = [1.0 + 0.001 * i * (1 if i % 3 else -1) for i in range(60)]
        candles = make_candles([(c, c, c, c) for c in closes])
        indicator = IndicatorFactory(candles)
        macd_line, signal_line = indicator.macd(12, 26, 9)
        fast, slow = indicator.ema(12), indicator.ema(26)
        self.assertAlmostEqual(macd_line[59], fast[59] - slow[59])
        self.assertEqual(len(signal_line), 60)
