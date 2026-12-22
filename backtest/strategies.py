"""Backtest strategies.

`EmaCross` is the baseline: exact parity with the live bot's ema_preview
signal (EMA 8/21 on closed candles), traded symmetrically on crossovers.
`EmaCrossRegime` is the "worth testing" variant: the same trigger with a
trend-regime filter (longs only above a slow EMA, shorts only below) and an
optional ATR chop filter. These are research candidates, not recommendations.
"""
from backtest.engine import Decision
from backtest.indicators import IndicatorFactory


class Strategy:
    name = 'base'

    def __init__(self, **params):
        self.params = params

    def warmup(self):
        raise NotImplementedError

    def indicators(self, candles):
        return IndicatorFactory(candles)

    def decide(self, i, indicator, position):
        raise NotImplementedError


class EmaCross(Strategy):
    """EMA(fast)/EMA(slow) crossover with ATR-based stop and fixed R:R target.

    Same EMA seeding/smoothing as the live bot's preview. The live one-shot
    automation arms a single direction; this backtest variant trades both
    directions to measure the signal itself.
    """
    name = 'ema_cross'

    def __init__(self, **params):
        super().__init__(**params)
        self.fast = int(params.get('fast', 8))
        self.slow = int(params.get('slow', 21))
        self.atr_period = int(params.get('atr_period', 14))
        self.sl_atr = float(params.get('sl_atr', 2.0))
        self.rr = float(params.get('rr', 2.0))
        if self.fast >= self.slow or self.sl_atr <= 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.slow, self.atr_period) * 3

    def decide(self, i, indicator, position):
        if i < 1:
            return None
        fast, slow = indicator.ema(self.fast), indicator.ema(self.slow)
        previous = fast[i - 1] - slow[i - 1]
        current = fast[i] - slow[i]
        crossed_up = previous <= 0 < current
        crossed_down = previous >= 0 > current
        if position is None:
            atr = indicator.atr(self.atr_period)[i]
            if atr <= 0:
                return None
            close = indicator.close(i)
            if crossed_up:
                return Decision('enter_long', close - self.sl_atr * atr,
                                close + self.sl_atr * self.rr * atr)
            if crossed_down:
                return Decision('enter_short', close + self.sl_atr * atr,
                                close - self.sl_atr * self.rr * atr)
            return None
        if position.side == 'long' and crossed_down:
            return Decision('exit')
        if position.side == 'short' and crossed_up:
            return Decision('exit')
        return None


class EmaCrossRegime(EmaCross):
    """EmaCross plus a slow-EMA trend regime filter and an ATR chop filter.

    Longs require close > EMA(regime) and shorts close < EMA(regime). When
    `chop_atr_pct` is set, entries are skipped while ATR/close is below the
    threshold (quiet, choppy conditions).
    """
    name = 'ema_cross_regime'

    def __init__(self, **params):
        super().__init__(**params)
        self.regime = int(params.get('regime', 200))
        self.chop_atr_pct = float(params.get('chop_atr_pct', 0.0))
        if self.regime <= self.slow:
            raise ValueError('Regime EMA must exceed the slow EMA')

    def warmup(self):
        return max(self.regime, super().warmup()) * 2

    def decide(self, i, indicator, position):
        if position is None:
            regime = indicator.ema(self.regime)[i]
            close = indicator.close(i)
            atr = indicator.atr(self.atr_period)[i]
            if self.chop_atr_pct > 0 and close > 0 and atr / close < self.chop_atr_pct:
                return None
            decision = super().decide(i, indicator, position)
            if decision is None:
                return None
            if decision.kind == 'enter_long' and close <= regime:
                return None
            if decision.kind == 'enter_short' and close >= regime:
                return None
            return decision
        return super().decide(i, indicator, position)


def baseline_grid():
    """Small honest grid around the live bot's EMA 8/21 defaults."""
    grid = []
    for fast, slow in ((8, 21), (12, 34)):
        for sl_atr in (1.5, 2.5):
            for rr in (1.5, 2.5):
                grid.append({'fast': fast, 'slow': slow, 'atr_period': 14,
                             'sl_atr': sl_atr, 'rr': rr})
    return grid


def default_grid():
    """Grid for the regime-filtered candidate, plus the baseline for comparison."""
    grid = []
    for fast, slow in ((8, 21), (12, 34)):
        for sl_atr in (1.5, 2.5):
            for rr in (1.5, 2.5):
                grid.append({'fast': fast, 'slow': slow, 'atr_period': 14,
                             'sl_atr': sl_atr, 'rr': rr, 'regime': 200, 'chop_atr_pct': 0.0})
                grid.append({'fast': fast, 'slow': slow, 'atr_period': 14,
                             'sl_atr': sl_atr, 'rr': rr, 'regime': 200, 'chop_atr_pct': 0.0004})
    return grid


def build_strategy(name, params):
    classes = {EmaCross.name: EmaCross, EmaCrossRegime.name: EmaCrossRegime}
    if name not in classes:
        raise ValueError(f'Unknown strategy: {name}')
    return classes[name](**params)


def strategy_for_params(params):
    """Pick the class implied by a grid point (regime key selects the variant)."""
    name = EmaCrossRegime.name if 'regime' in params else EmaCross.name
    return build_strategy(name, params)
