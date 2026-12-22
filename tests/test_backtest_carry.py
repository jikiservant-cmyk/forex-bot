import os
import unittest
from datetime import datetime

from backtest.carry import (load_policy_rates, rate_at, differential,
                            CarryCostModel, carry_for_pair, CarryError)
from backtest.costs import CostModel
from backtest.engine import run
from backtest.strategies import build_strategy

RATES_CSV = os.path.join(os.path.dirname(__file__), '..', 'backtest', 'datasets',
                         'policy_rates_bis_monthly_2000_2025.csv')


class RatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rates = load_policy_rates(RATES_CSV)

    def test_loads_seven_currencies(self):
        self.assertEqual(set(self.rates), {'USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'CHF'})

    def test_rate_at_is_a_step_function_with_fallback(self):
        self.assertAlmostEqual(rate_at(self.rates, 'USD', datetime(2021, 6, 15)), 0.125)   # pre-hike 2021
        self.assertGreater(rate_at(self.rates, 'USD', datetime(2023, 12, 1)), 5.0)          # post-hike
        self.assertAlmostEqual(rate_at(self.rates, 'JPY', datetime(2000, 1, 5)),             # before series
                               rate_at(self.rates, 'JPY', datetime(2000, 8, 1)))

    def test_differential_sign(self):
        mid_2023 = datetime(2023, 6, 15)
        self.assertGreater(differential(self.rates, 'USD', 'JPY', mid_2023), 0.04)   # long USDJPY earns
        self.assertLess(differential(self.rates, 'JPY', 'USD', mid_2023), 0.0)
        # 2021: USD ~0.125%, CHF ~-0.75% -> small positive for long USDCHF
        self.assertGreater(differential(self.rates, 'USD', 'CHF', datetime(2021, 6, 1)), 0.0)

    def test_carry_pair_parsing(self):
        model = carry_for_pair(self.rates, 'GBP/JPY')
        self.assertEqual((model.base_currency, model.quote_currency), ('GBP', 'JPY'))


class CarrySwapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rates = load_policy_rates(RATES_CSV)

    def _model(self, pair='USDJPY'):
        base, quote = pair[:3], pair[3:]
        return CarryCostModel(base_currency=base, quote_currency=quote, rates=self.rates,
                              spread=0.010, slippage=0.002,
                              commission_per_lot_round_turn=1050.0).validate()

    def test_long_usdjpy_earns_positive_swap(self):
        model = self._model('USDJPY')
        swap = model.swap('long', 5, entry_time=datetime(2023, 6, 15))
        diff = differential(self.rates, 'USD', 'JPY', datetime(2023, 6, 15))
        self.assertAlmostEqual(swap, diff / 360 * 100000.0 * model.lots * 5, places=6)
        self.assertGreater(swap, 0.0)
        self.assertLess(model.swap('short', 5, entry_time=datetime(2023, 6, 15)), 0.0)

    def test_falls_back_to_static_swap_without_entry_time(self):
        model = self._model('USDJPY')
        self.assertAlmostEqual(model.swap('long', 3), model.swap_long_per_night * model.lots * 3)

    def test_engine_accrues_carry_over_nights(self):
        from datetime import timedelta, timezone
        from backtest.candles import Candle
        base_time = datetime(2023, 6, 1, tzinfo=timezone.utc)
        rows = [(1.400, 1.401, 1.399, 1.400)] * 30   # warmup filler (strategy needs 33 bars)
        rows += [
            (1.400, 1.420, 1.380, 1.400),   # range 0.04
            (1.400, 1.460, 1.399, 1.455),   # close > open + 0.25*0.04 -> long signal
            (1.455, 1.465, 1.450, 1.460),
            (1.460, 1.470, 1.455, 1.465),
            (1.465, 1.475, 1.460, 1.470),
            (1.470, 1.480, 1.465, 1.475),
        ]
        candles = [Candle(base_time + timedelta(days=i), o, h, l, c) for i, (o, h, l, c) in enumerate(rows)]
        strategy = build_strategy('volatility_breakout', {'family': 'volatility_breakout',
                                                          'k': 0.25, 'sl_frac': 0.5, 'hold': 3})
        model = self._model('USDJPY')
        trades = run(candles, strategy, model)
        self.assertGreaterEqual(len(trades), 1)
        held = [t for t in trades if (t.exit_time.date() - t.entry_time.date()).days > 0]
        self.assertTrue(held, 'expected at least one overnight-held trade')
        trade = held[0]
        nights = (trade.exit_time.date() - trade.entry_time.date()).days
        diff = differential(self.rates, 'USD', 'JPY', trade.entry_time)
        self.assertAlmostEqual(trade.costs['swap'], diff / 360 * 100000.0 * model.lots * nights, places=6)
        self.assertGreater(trade.costs['swap'], 0.0)   # long USDJPY earns 2023 carry



if __name__ == '__main__':
    unittest.main()
