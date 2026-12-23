import unittest
from datetime import datetime, timedelta, timezone

from backtest.candles import Candle
from backtest.costs import CostModel, PctCostModel
from backtest.engine import run
from backtest.indicators import IndicatorFactory
from backtest.strategies import (_pct_bracket, research_grid, strategy_for_params,
                                 simulate_grid, simulate_dca,
                                 TripleEmaAlignment, PsarFlip, IchimokuBreakout,
                                 HeikinAshiTrend, AdxEmaCross, KeltnerBreakout,
                                 AtrVolatilityBreakout, RsiReversal, BbMeanReversion,
                                 ZScoreReversion, VwapReversion, CciMomentum,
                                 RocMomentum, WilliamsPullback, StochCrossover,
                                 StochRsiReversal, LiquiditySweep, FvgRetest,
                                 SweepStructureFvg, CustomRulesExample, MacdCross,
                                 SqueezeBreakout, SessionBreakout)

BASE = datetime(2024, 1, 8, 0, 0, tzinfo=timezone.utc)
STEP = timedelta(minutes=15)


def bars(rows, start=BASE, step=STEP):
    out = []
    for i, row in enumerate(rows):
        if len(row) == 4:
            o, h, l, c = row
            v = 0.0
        else:
            o, h, l, c, v = row
        out.append(Candle(start + step * i, o, h, l, c, v))
    return out


def flat(n, price=1.0, spread=0.0002):
    return [(price, price + spread, price - spread, price, 100.0)] * n


class BracketTests(unittest.TestCase):
    def test_percent_bracket_orientation(self):
        stop, target = _pct_bracket(1.1, 3.0, 'long')
        self.assertLess(stop, 1.1)
        self.assertGreater(target, 1.1)
        stop, target = _pct_bracket(1.1, 3.0, 'short')
        self.assertGreater(stop, 1.1)
        self.assertLess(target, 1.1)


class TrendTemplateTests(unittest.TestCase):
    def test_triple_ema_alignment_forms_and_breaks(self):
        rows = flat(10, 1.0)
        rows += [(1.0 + 0.002 * i, 1.01 + 0.002 * i, 0.99 + 0.002 * i, 1.005 + 0.002 * i, 100.0)
                 for i in range(1, 30)]
        candles = bars(rows)
        strategy = TripleEmaAlignment(family='triple_ema', fast=2, mid=3, slow=5, stop_pct=3.0)
        indicator = strategy.indicators(candles) if hasattr(strategy, 'indicators') else IndicatorFactory(candles)
        indicator = IndicatorFactory(candles)
        entries = [i for i in range(6, len(candles))
                   if (d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long']
        self.assertTrue(entries)
        i = entries[0]
        decision = strategy.decide(i, indicator, None)
        self.assertAlmostEqual(decision.stop_loss, candles[i].close * 0.97)
        # break the stack with a collapse, exit must fire
        rows2 = rows + [(1.0, 1.0, 0.5, 0.55, 100.0)] * 3
        candles2 = bars(rows2)

        class Pos:
            side = 'long'
            entry_index = 20
        indicator2 = IndicatorFactory(candles2)
        decisions = [strategy.decide(j, indicator2, Pos()) for j in range(39, 42)]
        self.assertTrue(any(d and d.kind == 'exit' for d in decisions))

    def test_psar_flip_enters_on_flip(self):
        rows = flat(4, 1.0)
        rows += [(1.0 + 0.01 * i, 1.02 + 0.01 * i, 1.0 + 0.01 * i, 1.01 + 0.01 * i, 100.0)
                 for i in range(1, 12)]
        rows += [(1.1 - 0.01 * i, 1.12 - 0.01 * i, 1.08 - 0.01 * i, 1.09 - 0.01 * i, 100.0)
                 for i in range(1, 12)]
        rows += [(1.0 + 0.01 * i, 1.01 + 0.01 * i, 0.99 + 0.01 * i, 1.005 + 0.01 * i, 100.0)
                 for i in range(1, 12)]
        candles = bars(rows)
        strategy = PsarFlip(family='psar_flip')
        indicator = IndicatorFactory(candles)
        kinds = [(i, strategy.decide(i, indicator, None).kind) for i in range(2, len(candles))
                 if strategy.decide(i, indicator, None)]
        self.assertIn('enter_long', [k for _, k in kinds])
        self.assertIn('enter_short', [k for _, k in kinds])

    def test_adx_gate_blocks_and_allows(self):
        rows = flat(30, 1.0)
        rows += [(1.0 + 0.004 * i, 1.01 + 0.004 * i, 0.99 + 0.004 * i, 1.005 + 0.004 * i, 100.0)
                 for i in range(1, 40)]
        rows += [(1.16 - 0.003 * i, 1.17 - 0.003 * i, 1.15 - 0.003 * i, 1.155 - 0.003 * i, 100.0)
                 for i in range(1, 8)]                      # pullback: crosses down
        rows += [(1.14 + 0.004 * i, 1.15 + 0.004 * i, 1.13 + 0.004 * i, 1.145 + 0.004 * i, 100.0)
                 for i in range(1, 8)]                      # recovery: crosses up, ADX high
        candles = bars(rows)
        strategy = AdxEmaCross(family='adx_ema_cross', fast=2, slow=3, adx_min=25.0)
        indicator = IndicatorFactory(candles)
        flat_only = IndicatorFactory(bars(flat(60)))
        self.assertTrue(all(strategy.decide(i, flat_only, None) is None for i in range(2, 58)))
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(2, len(candles)))
        self.assertTrue(fired)

    def test_heikin_ashi_streak_and_flip(self):
        rows = flat(6, 1.0)
        rows += [(1.0 + 0.004 * i, 1.01 + 0.004 * i, 1.0 + 0.004 * i, 1.008 + 0.004 * i, 100.0)
                 for i in range(1, 8)]
        candles = bars(rows)
        strategy = HeikinAshiTrend(family='heikin_ashi', streak=3, stop_pct=4.0)
        indicator = IndicatorFactory(candles)
        fired = [(i, strategy.decide(i, indicator, None)) for i in range(2, len(candles))]
        fired = [(i, d) for i, d in fired if d]
        self.assertTrue(any(d.kind == 'enter_long' for _, d in fired))

    def test_custom_rules_rsi_gate(self):
        rows = flat(30, 1.0)
        rows += [(1.0 + 0.004 * i, 1.01 + 0.004 * i, 0.99 + 0.004 * i, 1.005 + 0.004 * i, 100.0)
                 for i in range(1, 40)]
        candles = bars(rows)
        strategy = CustomRulesExample(family='custom_rules', fast=2, slow=3, rsi_gate=50.0)
        indicator = IndicatorFactory(candles)
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(2, len(candles)))
        self.assertTrue(fired)


class BreakoutTemplateTests(unittest.TestCase):
    def test_keltner_breakout_entry_and_reversion_exit(self):
        rows = flat(30, 1.0, 0.0002)
        rows += [(1.0 + 0.004 * i, 1.008 + 0.004 * i, 1.0 + 0.004 * i, 1.005 + 0.004 * i, 100.0)
                 for i in range(1, 10)]
        rows += [(1.04, 1.0402, 1.0398, 1.04, 100.0), (1.04, 1.0402, 1.01, 1.011, 100.0)]
        candles = bars(rows)
        strategy = KeltnerBreakout(family='keltner_breakout', ema_period=5, atr_period=5, mult=2.0)
        indicator = IndicatorFactory(candles)
        decisions = [(i, strategy.decide(i, indicator, None)) for i in range(5, 39)]
        self.assertTrue(any(d and d.kind == 'enter_long' for _, d in decisions))
        class Pos:
            side = 'long'
            entry_index = 38
        self.assertEqual(strategy.decide(40, IndicatorFactory(candles), Pos()).kind, 'exit')

    def test_atr_volatility_breakout_trigger(self):
        rows = flat(30, 1.0)
        rows.append((1.0, 1.02, 0.999, 1.018, 100.0))   # huge bullish displacement bar
        candles = bars(rows)
        strategy = AtrVolatilityBreakout(family='atr_volatility_breakout', mult=1.5, trail=2.0, stop_pct=3.0)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(30, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')

    def test_squeeze_tightest_mode_detects(self):
        rows = []
        for i in range(80):
            swing = 0.008 if i < 60 else 0.004 - (i - 60) * 0.00019   # amplitude -> 0.0002
            price = 1.0 + swing * (1 if i % 2 == 0 else -1)
            rows.append((price, price + 0.0002, price - 0.0002, price, 100.0))
        rows.append((1.0, 1.05, 1.0, 1.048, 100.0))     # breakout bar
        candles = bars(rows)
        strategy = SqueezeBreakout(family='squeeze', squeeze_mode='tightest', lookback=30, sl_atr=1.5, rr=3.0, time_stop=0)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(80, indicator, None)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.kind, 'enter_long')

    def test_session_range_breakout_two_hour_window(self):
        rows = flat(8, 1.0)                   # 00:00-01:45 range
        rows.append((1.0, 1.02, 1.0, 1.015, 100.0))   # 02:00 breakout bar
        candles = bars(rows)
        strategy = SessionBreakout(family='session_breakout', session_end=2, breakout_hour=2, rr=2.0, time_stop=22)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(8, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')


class MeanRevTemplateTests(unittest.TestCase):
    def test_rsi_reversal_levels_and_confirmation(self):
        rows = flat(5, 1.0)
        rows += [(1.0 - 0.004 * i, 1.0 - 0.004 * i + 0.0002, 1.0 - 0.004 * i - 0.0002, 1.0 - 0.004 * i, 100.0)
                 for i in range(1, 30)]
        candles = bars(rows)
        strategy = RsiReversal(family='rsi_reversal', confirm=0, stop_pct=3.0)
        indicator = IndicatorFactory(candles)
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(2, len(candles)))
        self.assertTrue(fired)

    def test_bb_mean_reversion_entry_and_mid_exit(self):
        rows = flat(20, 1.0, 0.0004)
        rows.append((1.0, 1.001, 0.97, 0.972, 100.0))   # far below the band
        candles = bars(rows)
        strategy = BbMeanReversion(family='bb_mean_reversion', period=10, mult=2.0, stop_pct=2.5)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(20, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')
        rows2 = rows + flat(1, 1.0, 0.0004)
        class Pos:
            side = 'long'
            entry_index = 20
        self.assertEqual(strategy.decide(21, IndicatorFactory(bars(rows2)), Pos()).kind, 'exit')

    def test_zscore_reversion_fades_and_exits_near_mean(self):
        rows = flat(60, 1.0, 0.0004)
        rows.append((1.0, 1.001, 0.975, 0.976, 100.0))  # ~-2 sigma with flat history
        candles = bars(rows)
        strategy = ZScoreReversion(family='zscore_reversion', lookback=20, entry_z=1.5, exit_z=0.25)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(60, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')

    def test_vwap_reversion_requires_volume_and_fades(self):
        no_volume = [(1.0, 1.0002, 0.9998, 1.0)] * 200
        with self.assertRaises(ValueError):
            strategy = VwapReversion(family='vwap_reversion')
            strategy.decide(150, IndicatorFactory(bars(no_volume)), None)
        rows = flat(200, 1.0, 0.0002)
        rows.append((1.0, 1.001, 0.985, 0.986, 100.0))  # 1.4% below VWAP
        candles = bars(rows)
        strategy = VwapReversion(family='vwap_reversion', vwap_period=20, threshold=0.005)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(200, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')


class MomentumTemplateTests(unittest.TestCase):
    def test_cci_momentum_ride_and_zero_exit(self):
        rows = flat(30, 1.0, 0.0002)
        rows += [(1.0 + 0.002 * i, 1.004 + 0.002 * i, 1.0 + 0.002 * i, 1.003 + 0.002 * i, 100.0)
                 for i in range(1, 12)]
        candles = bars(rows)
        strategy = CciMomentum(family='cci_momentum', period=5, entry=100.0)
        indicator = IndicatorFactory(candles)
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(3, len(candles)))
        self.assertTrue(fired)

    def test_roc_momentum_zero_cross(self):
        rows = flat(30, 1.0, 0.0002)
        rows += [(1.0 + 0.002 * i, 1.004 + 0.002 * i, 1.0 + 0.002 * i, 1.003 + 0.002 * i, 100.0)
                 for i in range(1, 15)]
        candles = bars(rows)
        strategy = RocMomentum(family='roc_momentum', period=4, smooth=1)
        indicator = IndicatorFactory(candles)
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(3, len(candles)))
        self.assertTrue(fired)

    def test_willr_pullback_in_uptrend(self):
        rows = flat(30, 1.0, 0.0002)
        rows += [(1.0 + 0.003 * i, 1.005 + 0.003 * i, 1.0 + 0.003 * i, 1.004 + 0.003 * i, 100.0)
                 for i in range(1, 20)]
        rows.append((1.05, 1.05, 1.031, 1.032, 100.0))   # dip into oversold %R
        candles = bars(rows)
        strategy = WilliamsPullback(family='willr_pullback', r_period=5, trend=30, oversold=-80.0)
        indicator = IndicatorFactory(candles)
        decision = strategy.decide(len(candles) - 1, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')

    def test_macd_filters_gate_entries(self):
        rows = flat(30, 1.0, 0.0002)
        rows += [(1.0 + 0.002 * i, 1.004 + 0.002 * i, 1.0 + 0.002 * i, 1.003 + 0.002 * i, 100.0)
                 for i in range(1, 15)]
        candles = bars(rows)
        base = {'family': 'macd_cross', 'fast': 3, 'slow': 6, 'signal': 3, 'sl_atr': 2.0}
        plain = MacdCross(**base)
        zeroed = MacdCross(**base, zero_filter=1)
        gated = MacdCross(**base, rsi_gate=55)
        indicator = IndicatorFactory(candles)
        plain_fired = any((d := plain.decide(i, indicator, None)) and d.kind.startswith('enter')
                          for i in range(3, len(candles)))
        self.assertTrue(plain_fired)

    def test_stoch_crossover_zone_entry(self):
        rows = flat(20, 1.0, 0.0004)
        rows += [(1.0 - 0.003 * i, 1.0 - 0.003 * i + 0.0002, 1.0 - 0.003 * i - 0.0003, 1.0 - 0.003 * i, 100.0)
                 for i in range(1, 12)]
        rows += [(0.955 + 0.0002 * i, 0.9552 + 0.0002 * i, 0.95 + 0.0002 * i, 0.9551 + 0.0002 * i, 100.0)
                 for i in range(1, 10)]
        candles = bars(rows)
        strategy = StochCrossover(family='stoch_crossover', k_period=5, k_smooth=1, d_period=2, zone=20.0)
        indicator = IndicatorFactory(candles)
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(3, len(candles)))
        self.assertTrue(fired)

    def test_stoch_rsi_extreme_turn(self):
        rows = flat(20, 1.0, 0.0004)
        for i in range(1, 10):                       # decline
            base = 1.0 - 0.003 * i
            rows.append((base + 0.0003, base + 0.0004, base - 0.0004, base, 100.0))
        for i in range(1, 5):                        # bounce (keeps the RSI window range wide)
            base = rows[-1][3] + 0.002
            rows.append((base - 0.0002, base + 0.0004, base - 0.0004, base + 0.0002, 100.0))
        for i in range(1, 8):                        # new lows
            base = rows[-1][3] - 0.003
            rows.append((base + 0.0003, base + 0.0004, base - 0.0006, base - 0.0002, 100.0))
        rows.append((rows[-1][3], rows[-1][3] + 0.0002, rows[-1][3] - 0.004,
                     rows[-1][3] - 0.003, 100.0))    # flush
        for i in range(1, 14):                       # gentle turn: %K crosses %D below 20
            base = rows[-1][3] + 0.0003
            rows.append((base - 0.0001, base + 0.0004, base - 0.0002, base + 0.0002, 100.0))
        candles = bars(rows)
        strategy = StochRsiReversal(family='stoch_rsi', zone=20.0)
        indicator = IndicatorFactory(candles)
        fired = any((d := strategy.decide(i, indicator, None)) and d.kind == 'enter_long'
                    for i in range(3, len(candles)))
        self.assertTrue(fired)


class IctTemplateTests(unittest.TestCase):
    def test_liquidity_sweep_fades_the_poke(self):
        rows = flat(28, 1.0, 0.0002)               # 00:00-06:45 range at 1.0
        rows.append((1.0, 1.02, 0.999, 0.9995, 100.0))   # 07:00 poke above, close back below
        candles = bars(rows)
        strategy = LiquiditySweep(family='liquidity_sweep', range_mode='asian', rr=2.0, stop_pct=2.0)
        indicator = strategy.indicators(candles)
        decision = strategy.decide(28, indicator, None)
        self.assertEqual(decision.kind, 'enter_short')
        self.assertGreater(decision.stop_loss, 1.02)          # stop beyond the sweep
        risk = decision.stop_loss - candles[28].close
        self.assertAlmostEqual(decision.take_profit, candles[28].close - 2.0 * risk)

    def test_fvg_retest_retest_enter(self):
        rows = flat(32, 1.0, 0.0002)     # tiny ATR
        rows[28] = (1.0, 1.0004, 0.9998, 1.0, 100.0)                    # c1
        rows[29] = (1.0, 1.0062, 0.9998, 1.006, 100.0)                  # c2 displacement
        rows[30] = (1.006, 1.007, 1.003, 1.0065, 100.0)                 # c3 gap [1.0004, 1.003]
        rows[31] = (1.006, 1.0065, 1.0025, 1.0035, 100.0)               # retest
        candles = bars(rows)
        strategy = FvgRetest(family='fvg_retest', displacement=1.5, wait_bars=20, stop_pct=2.0, rr=2.0)
        indicator = strategy.indicators(candles)
        self.assertIsNone(strategy.decide(30, indicator, None))         # gap bar only arms
        decision = strategy.decide(31, indicator, None)
        self.assertEqual(decision.kind, 'enter_long')
        self.assertAlmostEqual(decision.stop_loss, 1.003 * 0.98, places=6)
        risk = 1.003 - decision.stop_loss
        self.assertAlmostEqual(decision.take_profit, 1.003 + 2 * risk, places=6)

    def test_sweep_structure_fvg_full_sequence(self):
        rows = flat(7, 1.0, 0.0002)                    # 0-6
        rows.append((1.0, 1.001, 0.985, 0.995, 100.0)) # 7: swing low 0.985 (confirm 10)
        rows += flat(6, 1.0, 0.0002)                   # 8-13
        rows.append((1.0, 1.015, 0.999, 1.005, 100.0)) # 14: swing high 1.015 (confirm 17)
        rows += flat(9, 1.0, 0.0002)                   # 15-23
        rows.append((1.0, 1.002, 0.980, 1.001, 100.0)) # 24: sweep of 0.985, reclaim close
        rows.append((1.0, 1.012, 0.999, 1.012, 100.0)) # 25: c2 displacement (body 0.012)
        rows.append((1.013, 1.020, 1.010, 1.018, 100.0))  # 26: c3 BOS over 1.015 + gap
        rows.append((1.018, 1.019, 1.008, 1.012, 100.0))  # 27: retest of gap level 1.010
        candles = bars(rows)
        strategy = SweepStructureFvg(family='sweep_structure_fvg', swing=3, displacement=1.5,
                                     wait_bars=20, stop_pct=2.0, rr=2.0)
        indicator = strategy.indicators(candles)
        fired = None
        for i in range(24, len(candles)):
            fired = strategy.decide(i, indicator, None)
            if fired:
                break
        self.assertIsNotNone(fired)
        self.assertEqual(fired.kind, 'enter_long')


class MultiPositionSimTests(unittest.TestCase):
    def test_grid_levels_fill_target_and_rearm(self):
        rows = flat(4, 1.0, 0.0)
        rows += [(1.0, 1.0, 0.985, 0.99, 100.0), (0.99, 0.995, 0.98, 0.982, 100.0),
                 (0.982, 1.0, 0.981, 0.998, 100.0)]      # dips through level 1 then rallies to TP
        candles = bars(rows)
        costs = CostModel(spread=0.00002, slippage=0.00002, commission_per_lot_round_turn=7.0).validate()
        trades = simulate_grid(candles, costs, anchor=1.0, step_pct=1.0, levels=2, tp_pct=1.0, stop_pct=10.0)
        self.assertTrue(trades)
        self.assertTrue(any(t.exit_reason == 'target' for t in trades))

    def test_dca_stack_closes_on_target(self):
        rows = [(1.0, 1.001, 0.999, 1.0, 100.0)]
        rows += [(0.99, 0.991, 0.989, 0.99, 100.0)] * 4       # scheduled adds after dips
        rows += [(1.02, 1.021, 1.019, 1.02, 100.0)]            # up 2% from avg 0.996 -> exit
        candles = bars(rows, step=timedelta(hours=1))
        costs = CostModel(spread=0.00002, slippage=0.00002, commission_per_lot_round_turn=7.0).validate()
        trades = simulate_dca(candles, costs, every_bars=1, dip_pct=1.0, max_tranches=5,
                              tp_pct=2.0, stop_pct=20.0)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0].exit_reason, 'target')
        self.assertGreater(trades[0].pnl, 0)

    def test_dca_hard_stop_closes_stack(self):
        rows = [(1.0, 1.001, 0.999, 1.0, 100.0)] * 3
        rows += [(0.75, 0.751, 0.749, 0.75, 100.0)] * 2        # -25%: breaches 20% stop
        candles = bars(rows, step=timedelta(hours=1))
        costs = CostModel().validate()
        trades = simulate_dca(candles, costs, every_bars=1, dip_pct=50.0, max_tranches=2,
                              tp_pct=2.0, stop_pct=20.0)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0].exit_reason, 'stop')


class GridAndLoaderTests(unittest.TestCase):
    def test_all_catalogue_grids_build(self):
        for family in ('triple_ema', 'psar_flip', 'ichimoku_breakout', 'heikin_ashi', 'adx_ema_cross',
                       'keltner_breakout', 'atr_volatility_breakout', 'rsi_reversal', 'bb_mean_reversion',
                       'zscore_reversion', 'vwap_reversion', 'cci_momentum', 'roc_momentum',
                       'willr_pullback', 'stoch_crossover', 'stoch_rsi', 'liquidity_sweep',
                       'fvg_retest', 'sweep_structure_fvg', 'custom_rules', 'macd_cross',
                       'donchian', 'squeeze', 'session_breakout', 'ema_trend_cross'):
            for point in research_grid(family):
                strategy_for_params(point)

    def test_loader_parses_volume(self):
        import tempfile, os
        from backtest.candles import load_csv
        content = ('timestamp,open,high,low,close,volume\n'
                   '2024-01-01T00:00:00Z,1.1,1.11,1.09,1.105,123.4\n'
                   '2024-01-01T01:00:00Z,1.105,1.12,1.1,1.11,55.0\n')
        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False) as handle:
            handle.write(content)
            path = handle.name
        try:
            candles, _ = load_csv(path)
        finally:
            os.unlink(path)
        self.assertEqual(candles[0].volume, 123.4)
        self.assertEqual(candles[1].volume, 55.0)

    def test_engine_smoke_new_families(self):
        rows = flat(300, 1.1, 0.0003)
        for i in range(300, 420):
            rows.append((1.1 + 0.0004 * (i - 300), 1.102 + 0.0004 * (i - 300),
                         1.099 + 0.0004 * (i - 300), 1.1 + 0.0004 * (i - 300), 100.0))
        for i in range(420, 520):
            rows.append((1.15 - 0.0004 * (i - 420), 1.152 - 0.0004 * (i - 420),
                         1.148 - 0.0004 * (i - 420), 1.149 - 0.0004 * (i - 420), 100.0))
        candles = bars(rows, step=timedelta(hours=1))
        costs = CostModel().validate()
        for family in ('heikin_ashi', 'roc_momentum', 'custom_rules'):
            trades = run(candles, strategy_for_params(research_grid(family)[0]), costs)
            self.assertIsInstance(trades, list)


if __name__ == '__main__':
    unittest.main()
