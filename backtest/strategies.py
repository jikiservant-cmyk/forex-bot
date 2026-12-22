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
    classes = {EmaCross.name: EmaCross, EmaCrossRegime.name: EmaCrossRegime,
               DonchianBreakout.name: DonchianBreakout, TrendPullback.name: TrendPullback,
               SqueezeBreakout.name: SqueezeBreakout}
    if name not in classes:
        raise ValueError(f'Unknown strategy: {name}')
    return classes[name](**params)


def strategy_for_params(params):
    """Dispatch on the `family` key; legacy grids infer from the regime key."""
    fam = params.get('family') or (EmaCrossRegime.name if 'regime' in params else EmaCross.name)
    name = {'pullback_ext': TrendPullback.name}.get(fam, fam)
    return build_strategy(name, params)


class DonchianBreakout(Strategy):
    """Volatility/trend breakout: close above the prior N-bar high enters long,
    below the prior N-bar low enters short; the position exits on the opposite
    channel of a shorter window, on a fixed ATR multiple stop, or on a time
    stop. Optional slow-EMA trend filter. Momentum families pay their costs via
    many small losses and occasional large trend wins."""
    name = 'donchian'

    def __init__(self, **params):
        super().__init__(**params)
        self.entry_n = int(params.get('entry_n', 20))
        self.exit_n = int(params.get('exit_n', 10))
        self.atr_period = int(params.get('atr_period', 14))
        self.sl_atr = float(params.get('sl_atr', 2.0))
        self.trend = int(params.get('trend', 0))
        self.time_stop = int(params.get('time_stop', 0))
        if self.entry_n < 2 or self.exit_n < 2 or self.sl_atr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.entry_n, self.atr_period, self.trend) * 3

    def decide(self, i, indicator, position):
        if i <= self.entry_n:
            return None
        if position is not None:
            if indicator.close(i) < indicator.rolling_low(self.exit_n)[i - 1] and position.side == 'long':
                return Decision('exit')
            if indicator.close(i) > indicator.rolling_high(self.exit_n)[i - 1] and position.side == 'short':
                return Decision('exit')
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            return None
        close = indicator.close(i)
        if self.trend:
            regime = indicator.ema(self.trend)[i]
            if close <= regime:
                long_allowed = False
            else:
                long_allowed = True
            if close >= regime:
                short_allowed = False
            else:
                short_allowed = True
        else:
            long_allowed = short_allowed = True
        atr = indicator.atr(self.atr_period)[i]
        if atr <= 0:
            return None
        if long_allowed and close > indicator.rolling_high(self.entry_n)[i - 1]:
            return Decision('enter_long', close - self.sl_atr * atr, close + 2 * self.sl_atr * atr)
        if short_allowed and close < indicator.rolling_low(self.entry_n)[i - 1]:
            return Decision('enter_short', close + self.sl_atr * atr, close - 2 * self.sl_atr * atr)
        return None


class TrendPullback(Strategy):
    """Buy-the-dip / sell-the-rip: trade only in the slow-EMA trend direction,
    enter when the fast RSI pulls back into a value zone, exit when RSI reaches
    the opposite extreme, the fixed R:R target, the ATR stop or a time stop."""
    name = 'pullback'

    def __init__(self, **params):
        super().__init__(**params)
        self.trend = int(params.get('trend', 100))
        self.rsi_period = int(params.get('rsi_period', 7))
        self.rsi_entry = float(params.get('rsi_entry', 40.0))
        self.rsi_exit = float(params.get('rsi_exit', 75.0))
        self.atr_period = int(params.get('atr_period', 14))
        self.sl_atr = float(params.get('sl_atr', 2.0))
        self.rr = float(params.get('rr', 2.5))
        self.time_stop = int(params.get('time_stop', 0))
        if self.trend < 2 or self.sl_atr <= 0 or self.rr <= 0 or not 0 < self.rsi_entry < self.rsi_exit <= 100:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.trend, self.atr_period, self.rsi_period) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        rsi = indicator.rsi(self.rsi_period)[i]
        close = indicator.close(i)
        atr = indicator.atr(self.atr_period)[i]
        regime = indicator.ema(self.trend)[i]
        if position is not None:
            if position.side == 'long' and rsi >= self.rsi_exit:
                return Decision('exit')
            if position.side == 'short' and rsi <= 100.0 - self.rsi_exit:
                return Decision('exit')
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            return None
        if atr <= 0:
            return None
        if close > regime and rsi <= self.rsi_entry:
            return Decision('enter_long', close - self.sl_atr * atr, close + self.sl_atr * self.rr * atr)
        if close < regime and rsi >= 100.0 - self.rsi_entry:
            return Decision('enter_short', close + self.sl_atr * atr, close - self.sl_atr * self.rr * atr)
        return None


class SqueezeBreakout(Strategy):
    """Bollinger-inside-Keltner squeeze: while volatility contracts no entries
    fire; the first close beyond the prior Bollinger band after a squeeze
    enters with an ATR stop, fixed R:R target and time stop."""
    name = 'squeeze'

    def __init__(self, **params):
        super().__init__(**params)
        self.bb_period = int(params.get('bb_period', 20))
        self.bb_mult = float(params.get('bb_mult', 2.0))
        self.kc_mult = float(params.get('kc_mult', 1.5))
        self.kc_atr = int(params.get('kc_atr', 10))
        self.atr_period = int(params.get('atr_period', 14))
        self.sl_atr = float(params.get('sl_atr', 1.5))
        self.rr = float(params.get('rr', 3.0))
        self.time_stop = int(params.get('time_stop', 40))
        if self.bb_period < 2 or self.sl_atr <= 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.bb_period, self.kc_atr, self.atr_period) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        if position is not None:
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            return None
        close = indicator.close(i)
        atr = indicator.atr(self.atr_period)[i]
        if atr <= 0:
            return None
        upper, lower = indicator.bollinger(self.bb_period, self.bb_mult)
        basis = indicator.sma(self.bb_period)[i - 1]
        band = indicator.atr(self.kc_atr)[i - 1] * self.kc_mult
        squeezed = upper[i - 1] < basis + band and lower[i - 1] > basis - band
        if not squeezed:
            return None
        if close > upper[i - 1]:
            return Decision('enter_long', close - self.sl_atr * atr, close + self.sl_atr * self.rr * atr)
        if close < lower[i - 1]:
            return Decision('enter_short', close + self.sl_atr * atr, close - self.sl_atr * self.rr * atr)
        return None


def research_grid(family):
    """Small grids for candidate hunting; every point is tried, none are hidden."""
    if family == DonchianBreakout.name:
        grid = []
        for entry_n, exit_n in ((20, 10), (55, 20)):
            for sl_atr in (2.0, 3.0):
                for trend in (0, 200):
                    grid.append({'family': family, 'entry_n': entry_n, 'exit_n': exit_n,
                                 'atr_period': 14, 'sl_atr': sl_atr, 'trend': trend,
                                 'time_stop': 0})
        return grid
    if family == TrendPullback.name:
        grid = []
        for sl_atr in (1.5, 2.5):
            for rr in (2.0, 3.0):
                for time_stop in (0, 32):
                    grid.append({'family': family, 'trend': 100, 'rsi_period': 7,
                                 'rsi_entry': 40.0, 'rsi_exit': 75.0, 'atr_period': 14,
                                 'sl_atr': sl_atr, 'rr': rr, 'time_stop': time_stop})
        return grid
    if family == 'pullback_ext':
        grid = []
        for trend in (50, 100):
            for sl_atr in (2.5, 3.5):
                for rr in (2.0, 3.0):
                    grid.append({'family': family, 'trend': trend, 'rsi_period': 7,
                                 'rsi_entry': 40.0, 'rsi_exit': 75.0, 'atr_period': 14,
                                 'sl_atr': sl_atr, 'rr': rr, 'time_stop': 32})
        return grid
    if family == SqueezeBreakout.name:
        grid = []
        for sl_atr in (1.5, 2.5):
            for rr in (2.0, 3.0):
                grid.append({'family': family, 'bb_period': 20, 'bb_mult': 2.0,
                             'kc_mult': 1.5, 'kc_atr': 10, 'atr_period': 14,
                             'sl_atr': sl_atr, 'rr': rr, 'time_stop': 40})
        return grid
    raise ValueError(f'Unknown research family: {family}')
