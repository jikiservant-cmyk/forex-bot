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


class IbsReversion(Strategy):
    """Internal Bar Strength mean reversion.

    Provenance: documented rule set of QuantifiedStrategies.com (IBS indicator
    page + S&P 500 mean-reversion-with-IBS-and-RSI variant). IBS =
    (Close-Low)/(High-Low); buy when IBS < threshold (0.2 classic, 0.1
    aggressive), exit at the first close above the previous close (classic exit)
    or after `time_stop` bars; optional SMA(trend_sma) filter (Loomi 200-day
    variant). The published systems fill at the close of the signal bar; our
    engine fills at the next open (the sources themselves flag this fill gap) -
    a strict handicap, never an advantage. Optional rsi_confirm mirrors the
    RSI(21)<45 documented variant.
    """
    name = 'ibs'

    def __init__(self, **params):
        super().__init__(**params)
        self.entry_ibs = float(params.get('entry_ibs', 0.2))
        self.trend_sma = int(params.get('trend_sma', 0))
        self.rsi_period = int(params.get('rsi_period', 0))
        self.rsi_max = float(params.get('rsi_max', 100.0))
        self.time_stop = int(params.get('time_stop', 3))
        if not 0 < self.entry_ibs < 0.5:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.trend_sma, self.rsi_period, 10) * 3 + 2

    def decide(self, i, indicator, position):
        if i < 0:
            return None
        candle = indicator.candle(i)
        span = candle.high - candle.low
        ibs = (candle.close - candle.low) / span if span > 0 else 0.5
        if position is None:
            long_ok = (ibs < self.entry_ibs
                       and (self.trend_sma == 0 or candle.close > indicator.sma(self.trend_sma)[i])
                       and (self.rsi_period == 0 or indicator.rsi(self.rsi_period)[i] < self.rsi_max))
            short_ok = (ibs > 1.0 - self.entry_ibs
                        and (self.trend_sma == 0 or candle.close < indicator.sma(self.trend_sma)[i]))
            if long_ok:
                return Decision('enter_long', candle.close - (candle.high - candle.low),
                                candle.close + (candle.high - candle.low))
            if short_ok:
                return Decision('enter_short', candle.close + (candle.high - candle.low),
                                candle.close - (candle.high - candle.low))
            return None
        if self.time_stop and i - position.entry_index >= self.time_stop:
            return Decision('exit')
        prev_close = indicator.close(i - 1)
        if position.side == 'long' and candle.close > prev_close:
            return Decision('exit')
        if position.side == 'short' and candle.close < prev_close:
            return Decision('exit')
        return None


class TurtleSoup(Strategy):
    """Turtle Soup - fade failed breakouts (Street Smarts, Connors & Raschke 1995).

    Provenance: published rules (buy form): price makes a new `lookback`-bar low;
    the previous `lookback`-bar low must be at least `min_age` bars old (isolated
    level, not a falling knife); enter when price reclaims the old low (the
    documented close-reclaim variant), stop below the raid wick; edge is realized
    within ~2-6 bars, hence the short `time_stop`. Short side mirrors. Our
    engine's `rolling_low` does not track level age directly, so "at least
    min_age bars old" is approximated by requiring the rolling extreme to have
    been stable for `min_age` bars (documented deviation).
    """
    name = 'turtle_soup'

    def __init__(self, **params):
        super().__init__(**params)
        self.lookback = int(params.get('lookback', 20))
        self.min_age = int(params.get('min_age', 4))
        self.sl_atr = float(params.get('sl_atr', 1.0))
        self.rr = float(params.get('rr', 2.0))
        self.time_stop = int(params.get('time_stop', 6))
        if self.lookback < 2 or self.min_age < 1 or self.sl_atr <= 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return (self.lookback + self.min_age) * 3

    def decide(self, i, indicator, position):
        if i < self.lookback + self.min_age + 1:
            return None
        if position is None:
            lows = indicator.rolling_low(self.lookback)
            highs = indicator.rolling_high(self.lookback)
            candle = indicator.candle(i)
            atr = indicator.atr(14)[i]
            if atr <= 0:
                return None
            old_low, old_high = lows[i - 1], highs[i - 1]
            aged_low = lows[i - 1] == lows[i - 1 - self.min_age]
            aged_high = highs[i - 1] == highs[i - 1 - self.min_age]
            raid_low = candle.low < old_low and aged_low
            raid_high = candle.high > old_high and aged_high
            if raid_low and candle.close > old_low:    # reclaim of the old low
                stop = candle.low - self.sl_atr * atr
                return Decision('enter_long', stop, candle.close + self.rr * (candle.close - stop))
            if raid_high and candle.close < old_high:
                stop = candle.high + self.sl_atr * atr
                return Decision('enter_short', stop, candle.close - self.rr * (stop - candle.close))
            return None
        if self.time_stop and i - position.entry_index >= self.time_stop:
            return Decision('exit')
        return None


class VolatilityBreakout(Strategy):
    """Larry Williams volatility breakout (Long-Term Secrets to Short-Term
    Trading, 1999; trigger dated 1982).

    Provenance: buy stop at today's open + k * yesterday's range (high-low),
    mirrored for shorts; protective stop a fraction of the same range; short
    holding (published versions exit at the next session open). Published k
    values: 0.25 / 0.50 / 0.60. Our engine confirms at the bar close and enters
    at the next open (documented deviation from intraday stop fills - strictly
    later entries).
    """
    name = 'volatility_breakout'

    def __init__(self, **params):
        super().__init__(**params)
        self.k = float(params.get('k', 0.5))
        self.sl_frac = float(params.get('sl_frac', 0.5))
        self.hold = int(params.get('hold', 1))
        if not 0 < self.k < 2 or self.sl_frac <= 0 or self.hold < 1:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return 30

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        if position is None:
            prev = indicator.candle(i - 1)
            candle = indicator.candle(i)
            bar_range = prev.high - prev.low
            if bar_range <= 0:
                return None
            trigger_long = candle.open + self.k * bar_range
            trigger_short = candle.open - self.k * bar_range
            if candle.close > trigger_long:
                stop = candle.close - self.sl_frac * bar_range
                return Decision('enter_long', stop, candle.close + self.sl_frac * bar_range)
            if candle.close < trigger_short:
                stop = candle.close + self.sl_frac * bar_range
                return Decision('enter_short', stop, candle.close - self.sl_frac * bar_range)
            return None
        if i - position.entry_index >= self.hold:
            return Decision('exit')
        return None


class MacdCross(Strategy):
    """MACD line/signal cross (Appel) - the single most common strategy family
    in the surveyed repos (freqtrade/freqtrade-strategies UniversalMACD,
    keithorange/HUGE_FreqTrade_Strategy_Collection AwesomeMacd/ADXMomentum et al).

    Provenance: standard MACD(12,26,9): enter long when the MACD line crosses
    above the signal line (and close > EMA(trend) when the filter is set),
    mirrored for shorts; exit on the opposite cross. The wide ATR stop is our
    engine's standard crash-protector (the published versions exit only on the
    opposite cross).
    """
    name = 'macd_cross'

    def __init__(self, **params):
        super().__init__(**params)
        self.fast = int(params.get('fast', 12))
        self.slow = int(params.get('slow', 26))
        self.signal = int(params.get('signal', 9))
        self.trend = int(params.get('trend', 0))
        self.sl_atr = float(params.get('sl_atr', 3.0))
        if self.fast >= self.slow or self.sl_atr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.slow * 3, self.trend * 2, 30)

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        macd_line, signal_line = indicator.macd(self.fast, self.slow, self.signal)
        prev = macd_line[i - 1] - signal_line[i - 1]
        current = macd_line[i] - signal_line[i]
        crossed_up = prev <= 0 < current
        crossed_down = prev >= 0 > current
        if position is None:
            atr = indicator.atr(14)[i]
            if atr <= 0:
                return None
            close = indicator.close(i)
            if crossed_up and (self.trend == 0 or close > indicator.ema(self.trend)[i]):
                return Decision('enter_long', close - self.sl_atr * atr, close + self.sl_atr * 2 * atr)
            if crossed_down and (self.trend == 0 or close < indicator.ema(self.trend)[i]):
                return Decision('enter_short', close + self.sl_atr * atr, close - self.sl_atr * 2 * atr)
            return None
        if position.side == 'long' and crossed_down:
            return Decision('exit')
        if position.side == 'short' and crossed_up:
            return Decision('exit')
        return None


class IchimokuCross(Strategy):
    """Tenkan/Kijun cross with kumo filter - Hosoda Ichimoku standard rules
    (tenkan 9, kijun 26, senkou B 52), one of the most ported systems in the
    surveyed strategy collections (Ichimoku-based freqtrade strategies,
    Alligator-style variants).

    Provenance: standard rules - long when the tenkan-sen crosses above the
    kijun-sen with price above the kumo (senkou A/B) when `kumo_filter` is on;
    exit on the opposite cross or `time_stop`. Uses the engine's rolling
    high/low windows; the forward-shifted senkou span is NOT applied (signals
    use current-span values; documented deviation).
    """
    name = 'ichimoku_cross'

    def __init__(self, **params):
        super().__init__(**params)
        self.tenkan = int(params.get('tenkan', 9))
        self.kijun = int(params.get('kijun', 26))
        self.senkou_b = int(params.get('senkou_b', 52))
        self.kumo_filter = bool(params.get('kumo_filter', True))
        self.time_stop = int(params.get('time_stop', 0))
        if self.tenkan >= self.kijun or self.kijun >= self.senkou_b:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.senkou_b * 3

    def _mid(self, indicator, period, i):
        return (indicator.rolling_high(period)[i] + indicator.rolling_low(period)[i]) / 2.0

    def decide(self, i, indicator, position):
        if i < self.senkou_b + 1:
            return None
        tenkan_now = self._mid(indicator, self.tenkan, i)
        kijun_now = self._mid(indicator, self.kijun, i)
        tenkan_prev = self._mid(indicator, self.tenkan, i - 1)
        kijun_prev = self._mid(indicator, self.kijun, i - 1)
        crossed_up = tenkan_prev <= kijun_prev < tenkan_now
        crossed_down = tenkan_prev >= kijun_prev > tenkan_now
        if position is None:
            close = indicator.close(i)
            kumo_top = max(self._mid(indicator, self.tenkan, i), self._mid(indicator, self.kijun, i),
                           self._mid(indicator, self.senkou_b, i)) if self.kumo_filter else float('-inf')
            kumo_bottom = min(self._mid(indicator, self.tenkan, i), self._mid(indicator, self.kijun, i),
                              self._mid(indicator, self.senkou_b, i)) if self.kumo_filter else float('inf')
            if crossed_up and close > kumo_top:
                kijun = kijun_now
                return Decision('enter_long', min(kijun, close * 0.99), close + (close - kijun) * 2)
            if crossed_down and close < kumo_bottom:
                kijun = kijun_now
                return Decision('enter_short', max(kijun, close * 1.01), close - (kijun - close) * 2)
            return None
        if self.time_stop and i - position.entry_index >= self.time_stop:
            return Decision('exit')
        if position.side == 'long' and crossed_down:
            return Decision('exit')
        if position.side == 'short' and crossed_up:
            return Decision('exit')
        return None


class SuperTrendFlip(Strategy):
    """SuperTrend flip system (published formula; standard defaults ATR 10,
    multiplier 3 - Investopedia/TradingView; massively ported in the surveyed
    collections: freqtrade/freqtrade-strategies Supertrend.py and dozens of
    variants).

    Provenance: enter long when close flips the SuperTrend line from red to
    green (direction -1 -> +1), short on the mirror flip; exit on the opposite
    flip; the SuperTrend line is the trailing stop. The engine requires a
    take_profit on every entry, so an unreachable far target (100x ATR) is used
    as a documented no-op.
    """
    name = 'supertrend_flip'

    def __init__(self, **params):
        super().__init__(**params)
        self.period = int(params.get('period', 10))
        self.mult = float(params.get('mult', 3.0))
        if self.period < 2 or self.mult <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.period * 3 + 2

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        direction, line = indicator.supertrend(self.period, self.mult)
        flipped_up = direction[i - 1] == -1 and direction[i] == 1
        flipped_down = direction[i - 1] == 1 and direction[i] == -1
        if position is None:
            close = indicator.close(i)
            atr = indicator.atr(self.period)[i]
            far = 100.0 * max(atr, 1e-9)
            if flipped_up:
                return Decision('enter_long', line[i], close + far)
            if flipped_down:
                return Decision('enter_short', line[i], close - far)
            return None
        if position.side == 'long' and flipped_down:
            return Decision('exit')
        if position.side == 'short' and flipped_up:
            return Decision('exit')
        return None


def build_strategy(name, params):
    classes = {EmaCross.name: EmaCross, EmaCrossRegime.name: EmaCrossRegime,
               DonchianBreakout.name: DonchianBreakout, TrendPullback.name: TrendPullback,
               SqueezeBreakout.name: SqueezeBreakout, ConnorsRsi2.name: ConnorsRsi2,
               TimeSeriesMomentum.name: TimeSeriesMomentum, SessionBreakout.name: SessionBreakout,
               AdxDonchian.name: AdxDonchian, BbRsiReversion.name: BbRsiReversion,
               IbsReversion.name: IbsReversion, TurtleSoup.name: TurtleSoup,
               VolatilityBreakout.name: VolatilityBreakout, MacdCross.name: MacdCross,
               IchimokuCross.name: IchimokuCross, SuperTrendFlip.name: SuperTrendFlip}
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


class ConnorsRsi2(Strategy):
    """RSI(2) short-term mean reversion (Connors, "Short Term Trading Strategies
    That Work"; the quantifiedstrategies RSI-2 ruleset replicated across GitHub):
    in a long-term uptrend (close > SMA), buy extreme 2-period RSI dips and exit
    when the fast RSI normalizes, price closes above the fast SMA, or a short
    time stop expires. Connors uses no stop; this engine requires protective
    levels, so an intentionally wide ATR backstop is used and rarely binds."""
    name = 'connors_rsi2'

    def __init__(self, **params):
        super().__init__(**params)
        self.rsi_period = int(params.get('rsi_period', 2))
        self.trend_sma = int(params.get('trend_sma', 200))
        self.exit_sma = int(params.get('exit_sma', 5))
        self.entry_rsi = float(params.get('entry_rsi', 10.0))
        self.exit_rsi = float(params.get('exit_rsi', 65.0))
        self.sl_atr = float(params.get('sl_atr', 8.0))
        self.rr = float(params.get('rr', 10.0))
        self.time_stop = int(params.get('time_stop', 10))
        if not 0 < self.entry_rsi < self.exit_rsi <= 100 or self.sl_atr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.trend_sma * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        rsi = indicator.rsi(self.rsi_period)[i]
        close = indicator.close(i)
        atr = indicator.atr(14)[i]
        trend = indicator.sma(self.trend_sma)[i]
        fast_exit = indicator.sma(self.exit_sma)[i]
        if position is not None:
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            if position.side == 'long' and (rsi >= self.exit_rsi or close > fast_exit):
                return Decision('exit')
            if position.side == 'short' and (rsi <= 100.0 - self.exit_rsi or close < fast_exit):
                return Decision('exit')
            return None
        if atr <= 0:
            return None
        if close > trend and rsi <= self.entry_rsi:
            return Decision('enter_long', close - self.sl_atr * atr, close + self.sl_atr * self.rr * atr)
        if close < trend and rsi >= 100.0 - self.entry_rsi:
            return Decision('enter_short', close + self.sl_atr * atr, close - self.sl_atr * self.rr * atr)
        return None


class TimeSeriesMomentum(Strategy):
    """Time-series momentum (Moskowitz, Ooi & Pedersen 2011; the academic spec
    replicated in rkohli3/TSMOM): hold long when the trailing return is positive,
    short when negative. This variant adds an optional dead-zone threshold, a
    wide ATR backstop and a maximum holding period; sizing is fixed-lot, so the
    paper's ex-ante volatility scaling is not reproduced."""
    name = 'tsmom'

    def __init__(self, **params):
        super().__init__(**params)
        self.lookback = int(params.get('lookback', 252))
        self.threshold = float(params.get('threshold', 0.0))
        self.exit_frac = float(params.get('exit_frac', 0.5))
        self.sl_atr = float(params.get('sl_atr', 4.0))
        self.rr = float(params.get('rr', 10.0))
        self.time_stop = int(params.get('time_stop', 21))
        if self.lookback < 2 or self.threshold < 0 or self.sl_atr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.lookback * 3

    def decide(self, i, indicator, position):
        if i < self.lookback + 1:
            return None
        momentum = indicator.momentum(self.lookback)[i]
        atr = indicator.atr(14)[i]
        if position is not None:
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            if position.side == 'long' and momentum <= 0:
                return Decision('exit')
            if position.side == 'short' and momentum >= 0:
                return Decision('exit')
            if abs(momentum) < self.threshold * self.exit_frac and self.threshold > 0:
                return Decision('exit')
            return None
        if atr <= 0:
            return None
        if momentum > self.threshold:
            return Decision('enter_long', indicator.close(i) - self.sl_atr * atr,
                            indicator.close(i) + self.sl_atr * self.rr * atr)
        if momentum < -self.threshold:
            return Decision('enter_short', indicator.close(i) + self.sl_atr * atr,
                            indicator.close(i) - self.sl_atr * self.rr * atr)
        return None


class SessionBreakout(Strategy):
    """Asian-range breakout at the London open (documented retail archetype,
    widely implemented on GitHub): trade the first breakout of the pre-London
    session range, stop at the opposite range edge, fixed R:R target, exit at
    the end of the trading day. One decision point per day."""
    name = 'session_breakout'

    def __init__(self, **params):
        super().__init__(**params)
        self.session_end = int(params.get('session_end', 7))   # UTC hour; range window [00:00, 07:00)
        self.breakout_hour = int(params.get('breakout_hour', 7))
        self.buffer_atr = float(params.get('buffer_atr', 0.0))
        self.rr = float(params.get('rr', 2.0))
        self.time_stop = int(params.get('time_stop', 13))
        if not 0 <= self.session_end <= self.breakout_hour <= 23 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return 48

    def decide(self, i, indicator, position):
        if position is not None:
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            return None
        bar = indicator.candle(i)
        if bar.time.hour != self.breakout_hour:
            return None
        previous = indicator.candle(i - 1)
        if previous.time.hour == self.breakout_hour and previous.time.date() == bar.time.date():
            return None  # only the first bar of the breakout hour decides
        day = bar.time.date()
        highs, lows = [], []
        j = i - 1
        while j >= 0:
            candidate = indicator.candle(j)
            if candidate.time.date() != day or candidate.time.hour >= self.session_end:
                break
            highs.append(candidate.high)
            lows.append(candidate.low)
            j -= 1
        if len(highs) < 2:
            return None  # no meaningful session range
        range_high, range_low = max(highs), min(lows)
        if range_high <= range_low:
            return None
        close = bar.close
        atr = indicator.atr(14)[i]
        buffer = self.buffer_atr * atr
        if close > range_high + buffer:
            stop = range_low
            risk = close - stop
            return Decision('enter_long', stop, close + self.rr * risk)
        if close < range_low - buffer:
            stop = range_high
            risk = stop - close
            return Decision('enter_short', stop, close - self.rr * risk)
        return None


class AdxDonchian(Strategy):
    """Donchian breakout gated by Wilder-ADX trend strength (the
    Abu-Ishak/systematic-regime-backtesting 'VolatilityBreakoutRegime' pattern:
    20-bar channel breakout confirmed by ADX above a threshold). The ADX gate is
    the only difference from the plain Donchian family tested earlier."""
    name = 'adx_donchian'

    def __init__(self, **params):
        super().__init__(**params)
        self.entry_n = int(params.get('entry_n', 20))
        self.exit_n = int(params.get('exit_n', 10))
        self.adx_period = int(params.get('adx_period', 14))
        self.adx_min = float(params.get('adx_min', 25.0))
        self.atr_period = int(params.get('atr_period', 14))
        self.sl_atr = float(params.get('sl_atr', 2.0))
        if self.entry_n < 2 or self.exit_n < 2 or self.sl_atr <= 0 or self.adx_min < 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.entry_n, self.adx_period * 2, self.atr_period) * 3

    def decide(self, i, indicator, position):
        if i <= self.entry_n + 1:
            return None
        if position is not None:
            if indicator.close(i) < indicator.rolling_low(self.exit_n)[i - 1] and position.side == 'long':
                return Decision('exit')
            if indicator.close(i) > indicator.rolling_high(self.exit_n)[i - 1] and position.side == 'short':
                return Decision('exit')
            return None
        close = indicator.close(i)
        atr = indicator.atr(self.atr_period)[i]
        adx = indicator.adx(self.adx_period)[i]
        if atr <= 0 or adx < self.adx_min:
            return None
        if close > indicator.rolling_high(self.entry_n)[i - 1]:
            return Decision('enter_long', close - self.sl_atr * atr, close + 2 * self.sl_atr * atr)
        if close < indicator.rolling_low(self.entry_n)[i - 1]:
            return Decision('enter_short', close + self.sl_atr * atr, close - 2 * self.sl_atr * atr)
        return None


class BbRsiReversion(Strategy):
    """Bollinger-band exhaustion mean reversion (the freqtrade RSI-mean-reversion
    lesson combined with the Abu-Ishak KalmanZ regime gate): buy closes below the
    lower band with depressed RSI while ADX says the market is ranging (ADX below
    a threshold) and price remains above the long SMA; exit when RSI normalizes
    or price reclaims the band basis, with a time stop."""
    name = 'bb_rsi_reversion'

    def __init__(self, **params):
        super().__init__(**params)
        self.bb_period = int(params.get('bb_period', 20))
        self.bb_mult = float(params.get('bb_mult', 2.0))
        self.rsi_period = int(params.get('rsi_period', 7))
        self.rsi_entry = float(params.get('rsi_entry', 30.0))
        self.rsi_exit = float(params.get('rsi_exit', 50.0))
        self.adx_period = int(params.get('adx_period', 14))
        self.adx_max = float(params.get('adx_max', 25.0))
        self.trend_sma = int(params.get('trend_sma', 50))
        self.atr_period = int(params.get('atr_period', 14))
        self.sl_atr = float(params.get('sl_atr', 3.0))
        self.rr = float(params.get('rr', 5.0))
        self.time_stop = int(params.get('time_stop', 20))
        if not 0 < self.rsi_entry < self.rsi_exit <= 100 or self.sl_atr <= 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.bb_period, self.trend_sma, self.adx_period * 2) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        close = indicator.close(i)
        rsi = indicator.rsi(self.rsi_period)[i]
        atr = indicator.atr(self.atr_period)[i]
        basis = indicator.sma(self.bb_period)[i]
        upper, lower = indicator.bollinger(self.bb_period, self.bb_mult)
        if position is not None:
            if self.time_stop and i - position.entry_index >= self.time_stop:
                return Decision('exit')
            if position.side == 'long' and (rsi >= self.rsi_exit or close > basis):
                return Decision('exit')
            if position.side == 'short' and (rsi <= 100.0 - self.rsi_exit or close < basis):
                return Decision('exit')
            return None
        if atr <= 0:
            return None
        adx_ok = self.adx_max <= 0 or indicator.adx(self.adx_period)[i] < self.adx_max
        trend = indicator.sma(self.trend_sma)[i] if self.trend_sma > 0 else float('-inf')
        if adx_ok and close > trend and close < lower[i] and rsi <= self.rsi_entry:
            return Decision('enter_long', close - self.sl_atr * atr, close + self.sl_atr * self.rr * atr)
        upper_trend = indicator.sma(self.trend_sma)[i] if self.trend_sma > 0 else float('inf')
        if adx_ok and close < upper_trend and close > upper[i] and rsi >= 100.0 - self.rsi_entry:
            return Decision('enter_short', close + self.sl_atr * atr, close - self.sl_atr * self.rr * atr)
        return None


def research_grid(family):
    """Small grids for candidate hunting; every point is tried, none are hidden."""
    if family == EmaCross.name:
        grid = []
        for fast, slow in ((12, 26), (50, 200)):
            for rr in (2.0, 3.0):
                grid.append({'family': family, 'fast': fast, 'slow': slow,
                             'atr_period': 14, 'sl_atr': 2.0, 'rr': rr})
        return grid
    if family == EmaCrossRegime.name:
        grid = []
        for chop_atr_pct in (0.0, 0.002):
            for sl_atr in (2.0, 3.0):
                grid.append({'family': family, 'fast': 12, 'slow': 26, 'regime': 200,
                             'chop_atr_pct': chop_atr_pct, 'atr_period': 14,
                             'sl_atr': sl_atr, 'rr': 2.0})
        return grid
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
    if family == ConnorsRsi2.name:
        grid = []
        for entry_rsi in (5.0, 10.0):
            for exit_rsi in (65.0, 75.0):
                grid.append({'family': family, 'rsi_period': 2, 'trend_sma': 200, 'exit_sma': 5,
                             'entry_rsi': entry_rsi, 'exit_rsi': exit_rsi,
                             'sl_atr': 8.0, 'rr': 10.0, 'time_stop': 10})
        return grid
    if family == TimeSeriesMomentum.name:
        grid = []
        for lookback in (60, 252):
            for threshold in (0.0, 0.02):
                grid.append({'family': family, 'lookback': lookback, 'threshold': threshold,
                             'exit_frac': 0.5, 'sl_atr': 4.0, 'rr': 10.0, 'time_stop': 21})
        return grid
    if family == SessionBreakout.name:
        grid = []
        for rr in (1.5, 2.5):
            for buffer_atr in (0.0, 0.25):
                grid.append({'family': family, 'session_end': 7, 'breakout_hour': 7,
                             'buffer_atr': buffer_atr, 'rr': rr, 'time_stop': 13})
        return grid
    if family == AdxDonchian.name:
        grid = []
        for adx_min in (20.0, 25.0):
            for sl_atr in (2.0, 3.0):
                grid.append({'family': family, 'entry_n': 20, 'exit_n': 10, 'adx_period': 14,
                             'adx_min': adx_min, 'atr_period': 14, 'sl_atr': sl_atr})
        return grid
    if family == BbRsiReversion.name:
        grid = []
        for adx_max in (0.0, 25.0):
            for time_stop in (20, 40):
                grid.append({'family': family, 'bb_period': 20, 'bb_mult': 2.0, 'rsi_period': 7,
                             'rsi_entry': 30.0, 'rsi_exit': 50.0, 'adx_period': 14,
                             'adx_max': adx_max, 'trend_sma': 50, 'atr_period': 14,
                             'sl_atr': 3.0, 'rr': 5.0, 'time_stop': time_stop})
        return grid
    if family == IbsReversion.name:
        grid = []
        for entry_ibs in (0.1, 0.2):
            for trend_sma in (0, 200):
                grid.append({'family': family, 'entry_ibs': entry_ibs, 'trend_sma': trend_sma,
                             'rsi_period': 0, 'rsi_max': 100.0, 'time_stop': 3})
        return grid
    if family == TurtleSoup.name:
        grid = []
        for rr in (1.5, 3.0):
            for time_stop in (3, 6):
                grid.append({'family': family, 'lookback': 20, 'min_age': 4,
                             'sl_atr': 1.0, 'rr': rr, 'time_stop': time_stop})
        return grid
    if family == VolatilityBreakout.name:
        grid = []
        for k in (0.25, 0.5):
            for hold in (1, 3):
                grid.append({'family': family, 'k': k, 'sl_frac': 0.5, 'hold': hold})
        return grid
    if family == MacdCross.name:
        grid = []
        for trend in (0, 200):
            for sl_atr in (2.0, 3.0):
                grid.append({'family': family, 'fast': 12, 'slow': 26, 'signal': 9,
                             'trend': trend, 'sl_atr': sl_atr})
        return grid
    if family == IchimokuCross.name:
        grid = []
        for kumo_filter in (True, False):
            for time_stop in (0, 30):
                grid.append({'family': family, 'tenkan': 9, 'kijun': 26, 'senkou_b': 52,
                             'kumo_filter': kumo_filter, 'time_stop': time_stop})
        return grid
    if family == SuperTrendFlip.name:
        grid = []
        for period in (7, 10):
            for mult in (2.0, 3.0):
                grid.append({'family': family, 'period': period, 'mult': mult})
        return grid
    raise ValueError(f'Unknown research family: {family}')
