"""Engine semantics tests: fills, costs, pessimistic intrabar rules, and the
no-lookahead guarantee."""
import unittest
from datetime import datetime, timedelta, timezone

from backtest.candles import Candle
from backtest.costs import CostModel
from backtest.engine import Decision, run, EngineError
from backtest.indicators import IndicatorFactory
from backtest.strategies import EmaCross, EmaCrossRegime

BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
STEP = timedelta(minutes=15)


def make_candles(rows):
    return [Candle(BASE + STEP * i, *row) for i, row in enumerate(rows)]


def trend_candles(closes, pad=0.0005):
    rows = []
    previous = closes[0]
    for close in closes:
        rows.append((previous, max(previous, close) + pad, min(previous, close) - pad, close))
        previous = close
    return make_candles(rows)


class Scripted:
    """Test strategy: fires pre-scripted decisions at fixed bar indices."""
    def __init__(self, script, warmup=1):
        self.script = script
        self._warmup = warmup

    def warmup(self):
        return self._warmup

    def indicators(self, candles):
        return IndicatorFactory(candles)

    def decide(self, i, indicator, position):
        return self.script.get(i)


class FakeInd:
    def __init__(self, fast, slow, regime, closes, atr=0.01):
        self.series = {2: fast, 3: slow, 5: regime}
        self._closes = closes
        self._atr = [atr] * len(closes)

    def ema(self, period):
        return self.series[period]

    def atr(self, period):
        return self._atr

    def close(self, i):
        return self._closes[i]


COSTS = CostModel(spread=0.0010, slippage=0.0005, commission_per_lot_round_turn=7.0,
                  swap_long_per_night=-0.5, swap_short_per_night=-0.5,
                  contract_size=100000, lots=0.01, digits=5)


class EngineTests(unittest.TestCase):
    def test_entry_and_exit_fills_include_spread_slippage_commission(self):
        rows = [(1.0, 1.0, 1.0, 1.0)] * 5
        rows[4] = (1.04, 1.05, 0.99, 1.04)
        candles = make_candles(rows)
        script = {1: Decision('enter_long', 0.90, 1.20)}
        trades = run(candles, Scripted(script), COSTS)
        self.assertEqual(len(trades), 1)
        trade = trades[0]
        self.assertAlmostEqual(trade.entry_fill, 1.0 + 0.0005 + 0.0005)
        self.assertEqual(trade.exit_reason, 'end_of_data')
        self.assertAlmostEqual(trade.exit_fill, round(1.04 - 0.0005 - 0.0005, 5))
        expected_pnl = (trade.exit_fill - trade.entry_fill) * 0.01 * 100000 - 7.0 * 0.01
        self.assertAlmostEqual(trade.pnl, expected_pnl, places=6)
        self.assertAlmostEqual(trade.costs['spread_and_slippage'], 0.002 * 0.01 * 100000, places=6)

    def test_stop_wins_when_both_stop_and_target_touched(self):
        rows = [(1.0, 1.0, 1.0, 1.0)] * 4
        rows[2] = (1.0, 1.30, 0.85, 1.0)  # touches both protective levels
        candles = make_candles(rows)
        script = {1: Decision('enter_long', 0.90, 1.20)}
        trades = run(candles, Scripted(script), COSTS)
        self.assertEqual(trades[0].exit_reason, 'stop')
        self.assertAlmostEqual(trades[0].exit_fill, round(0.90 - 0.001, 5))

    def test_gap_through_stop_fills_at_open(self):
        rows = [(1.0, 1.0, 1.0, 1.0)] * 5
        rows[3] = (0.80, 0.82, 0.78, 0.81)  # opens below the stop
        candles = make_candles(rows)
        script = {1: Decision('enter_long', 0.90, 1.20)}
        trades = run(candles, Scripted(script), COSTS)
        self.assertEqual(trades[0].exit_reason, 'stop')
        self.assertAlmostEqual(trades[0].exit_fill, round(0.80 - 0.001, 5))

    def test_signal_exit_fills_at_next_open(self):
        rows = [(1.0, 1.0, 1.0, 1.0)] * 5
        rows[3] = (1.02, 1.03, 1.01, 1.02)
        candles = make_candles(rows)
        script = {1: Decision('enter_long', 0.50, 2.00), 2: Decision('exit')}
        trades = run(candles, Scripted(script), COSTS)
        self.assertEqual(trades[0].exit_reason, 'signal')
        self.assertAlmostEqual(trades[0].exit_fill, round(1.02 - 0.001, 5))

    def test_swap_charged_for_overnight_hold(self):
        rows = [(1.0, 1.0, 1.0, 1.0)] * 4
        candles = [Candle(BASE + timedelta(days=day), *rows[day]) for day in range(4)]
        script = {1: Decision('enter_long', 0.50, 2.00)}  # fills day 2, exits day 3
        trades = run(candles, Scripted(script), COSTS)
        self.assertEqual(trades[0].costs['swap'], -0.5 * 0.01)  # one night

    def test_invalid_entry_at_fill_price_is_skipped(self):
        rows = [(1.0, 1.0, 1.0, 1.0)] * 4
        candles = make_candles(rows)
        script = {1: Decision('enter_long', 1.5, 2.0)}  # stop above entry: invalid
        self.assertEqual(run(candles, Scripted(script), COSTS), [])

    def test_no_lookahead_extending_data_does_not_change_earlier_trades(self):
        closes = [1.0 + 0.002 * ((i * 7) % 5 - 2) for i in range(40)]
        candles = trend_candles(closes)
        script = {2: Decision('enter_long', 0.5, 2.0), 5: Decision('exit'),
                  8: Decision('enter_short', 2.0, 0.5), 12: Decision('exit')}
        short = run(candles[:16], Scripted(script), COSTS)
        long = run(candles, Scripted(script), COSTS)
        keys = lambda ts: [(t.side, t.entry_time, t.exit_time, t.exit_reason, round(t.pnl, 8)) for t in ts]
        self.assertEqual(keys(short), keys([t for t in long if t.entry_time < candles[16].time]))

    def test_not_enough_candles_raises(self):
        with self.assertRaises(EngineError):
            run(make_candles([(1.0, 1.0, 1.0, 1.0)] * 2), Scripted({}), COSTS)


class StrategyTests(unittest.TestCase):
    def test_ema_cross_triggers_on_crossover_only(self):
        fast = [-1.0, -0.5, 1.0]
        slow = [0.0, 0.0, 0.0]
        ind = FakeInd(fast, slow, [0.0] * 3, [1.0, 1.0, 1.0])
        strategy = EmaCross(fast=2, slow=3, atr_period=1, sl_atr=1.0, rr=2.0)
        self.assertIsNone(strategy.decide(0, ind, None))
        self.assertIsNone(strategy.decide(1, ind, None))  # still below
        decision = strategy.decide(2, ind, None)          # crossed up
        self.assertEqual(decision.kind, 'enter_long')
        self.assertAlmostEqual(decision.stop_loss, 1.0 - 0.01)
        self.assertAlmostEqual(decision.take_profit, 1.0 + 0.02)
        down = FakeInd([1.0, 0.5, -1.0], slow, [0.0] * 3, [1.0, 1.0, 1.0])
        self.assertEqual(strategy.decide(2, down, None).kind, 'enter_short')

    def test_regime_filter_blocks_counter_trend_entries(self):
        fast = [-1.0, -0.5, 1.0]
        slow = [0.0, 0.0, 0.0]
        closes = [1.0, 1.0, 1.0]
        at_regime = FakeInd(fast, slow, [1.0] * 3, closes)  # close == regime -> blocked
        blocked = FakeInd(fast, slow, [2.0] * 3, closes)    # close below regime
        allowed = FakeInd(fast, slow, [0.5] * 3, closes)    # close above regime
        strategy = EmaCrossRegime(fast=2, slow=3, atr_period=1, sl_atr=1.0, rr=2.0, regime=5)
        self.assertIsNone(strategy.decide(2, at_regime, None))
        self.assertIsNone(strategy.decide(2, blocked, None))
        self.assertEqual(strategy.decide(2, allowed, None).kind, 'enter_long')

    def test_chop_filter_blocks_flat_conditions(self):
        fast = [-1.0, -0.5, 1.0]
        slow = [0.0, 0.0, 0.0]
        ind = FakeInd(fast, slow, [0.5] * 3, [1.0] * 3, atr=0.0001)
        strategy = EmaCrossRegime(fast=2, slow=3, atr_period=1, sl_atr=1.0, rr=2.0,
                                  regime=5, chop_atr_pct=0.001)
        self.assertIsNone(strategy.decide(2, ind, None))


if __name__ == '__main__':
    unittest.main()
