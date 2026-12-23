"""Backtest strategies.

`EmaCross` is the baseline: exact parity with the live bot's ema_preview
signal (EMA 8/21 on closed candles), traded symmetrically on crossovers.
`EmaCrossRegime` is the "worth testing" variant: the same trigger with a
trend-regime filter (longs only above a slow EMA, shorts only below) and an
optional ATR chop filter. These are research candidates, not recommendations.
"""
from backtest.engine import Decision, Trade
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
        self.zero_filter = bool(int(params.get('zero_filter', 0)))   # catalogue 'MACD Momentum'
        self.rsi_gate = int(params.get('rsi_gate', 0))               # catalogue 'MACD + RSI Confluence'
        self.rsi_period = int(params.get('rsi_period', 14))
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
            rsi_ok = True
            if self.rsi_gate:
                rsi = indicator.rsi(self.rsi_period)[i]
                rsi_ok = not (rsi > self.rsi_gate or rsi < 100 - self.rsi_gate)
            zero_ok_long = not self.zero_filter or macd_line[i] > 0
            zero_ok_short = not self.zero_filter or macd_line[i] < 0
            if crossed_up and zero_ok_long and rsi_ok and (self.trend == 0 or close > indicator.ema(self.trend)[i]):
                return Decision('enter_long', close - self.sl_atr * atr, close + self.sl_atr * 2 * atr)
            if crossed_down and zero_ok_short and rsi_ok and (self.trend == 0 or close < indicator.ema(self.trend)[i]):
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


# ---------------------------------------------------------------------------
# Shared helpers for the smart-money / desk-rule ports below.
# ---------------------------------------------------------------------------
from datetime import timedelta, timezone as _tz, datetime as _dt


def _ny_offset_minutes(dt):
    """New York local offset from UTC for a UTC datetime (EST -300 / EDT -240).

    US DST rules since 2007: 2nd Sunday of March 02:00 local -> 1st Sunday of
    November 02:00 local. Self-contained (no tz database dependency).
    """
    y = dt.year
    mar = _dt(y, 3, 1, tzinfo=_tz.utc)
    start = mar + timedelta(days=(6 - mar.weekday()) % 7 + 7, hours=7)   # 2am EST = 07:00 UTC
    nov = _dt(y, 11, 1, tzinfo=_tz.utc)
    end = nov + timedelta(days=(6 - nov.weekday()) % 7, hours=6)         # 2am EDT = 06:00 UTC
    return -240 if start <= dt < end else -300


def _ny_local(dt):
    """Naive New York local time for a UTC datetime."""
    return dt.replace(tzinfo=None) + timedelta(minutes=_ny_offset_minutes(dt))


def _ny_minutes(dt):
    local = _ny_local(dt)
    return local.hour * 60 + local.minute, local.date()


def _confirmed_swings(candles, length):
    """Causally confirmed fractal swings.

    Swing high at s: high[s] is the strict first maximum of the window
    [s-length, s+length]; it is CONFIRMED at s+length (nothing before that can
    know it). Returns (highs, lows) as lists of (confirm_index, value).
    """
    highs, lows = [], []
    n = len(candles)
    for s in range(length, n - length):
        window = [candles[k].high for k in range(s - length, s + length + 1)]
        if candles[s].high == max(window) and window.index(candles[s].high) == length:
            highs.append((s + length, candles[s].high))
        window = [candles[k].low for k in range(s - length, s + length + 1)]
        if candles[s].low == min(window) and window.index(candles[s].low) == length:
            lows.append((s + length, candles[s].low))
    return highs, lows


class EmaTrendCross(Strategy):
    """EMA Trend Cross — the desk's "fast EMA crosses the slow one: follow the
    trend" strategy, ported from its settings panel.

    Provenance: the platform's documented rules. Enter long when the fast EMA
    crosses above the slow EMA (short mirrored), filtered by an optional trend
    EMA (longs only above, shorts only below; 0 = off). Exits on the opposite
    cross ("its own rules"); a take-profit percentage is optional (0 = none).
    Stop loss is a PERCENT from the decision-bar close (the panel's 0.05-40%);
    the engine fills at the next open and cancels entries that gap beyond the
    stop — a documented deviation from stopping at the fill price. The panel's
    "AI double-check" and "News check" are advice-only overlays and are not
    part of the trading rules.
    """
    name = 'ema_trend_cross'

    def __init__(self, **params):
        super().__init__(**params)
        self.fast = int(params.get('fast', 12))
        self.slow = int(params.get('slow', 26))
        self.trend_ema = int(params.get('trend_ema', 0))
        self.stop_pct = float(params.get('stop_pct', 1.0))
        self.take_profit_pct = float(params.get('take_profit_pct', 0.0))
        self.trade = params.get('trade', 'both')
        if self.fast >= self.slow or self.stop_pct <= 0 or self.take_profit_pct < 0:
            raise ValueError('Invalid strategy parameters')
        if self.trade not in ('both', 'long', 'short'):
            raise ValueError('Invalid trade direction')

    def warmup(self):
        return max(self.slow, self.trend_ema) * 3

    def decide(self, i, indicator, position):
        if i < 1:
            return None
        fast, slow = indicator.ema(self.fast), indicator.ema(self.slow)
        previous = fast[i - 1] - slow[i - 1]
        current = fast[i] - slow[i]
        crossed_up = previous <= 0 < current
        crossed_down = previous >= 0 > current
        close = indicator.close(i)
        if position is None:
            if crossed_up and self.trade in ('both', 'long'):
                if self.trend_ema == 0 or close > indicator.ema(self.trend_ema)[i]:
                    stop = close * (1 - self.stop_pct / 100.0)
                    target = (close * (1 + self.take_profit_pct / 100.0)
                              if self.take_profit_pct > 0 else close * 1.5)  # far no-op target
                    return Decision('enter_long', stop, target)
            if crossed_down and self.trade in ('both', 'short'):
                if self.trend_ema == 0 or close < indicator.ema(self.trend_ema)[i]:
                    stop = close * (1 + self.stop_pct / 100.0)
                    target = (close * (1 - self.take_profit_pct / 100.0)
                              if self.take_profit_pct > 0 else close * 0.5)  # far no-op target
                    return Decision('enter_short', stop, target)
            return None
        if position.side == 'long' and crossed_down:
            return Decision('exit')
        if position.side == 'short' and crossed_up:
            return Decision('exit')
        return None


class IctSilverBullet(Strategy):
    """ICT Silver Bullet — "first fair value gap of the 10-11 am New York hour",
    ported from the desk's settings panel (smart-money family).

    Provenance: the platform's documented rules, with the ambiguities resolved
    and documented here. Formation: a 3-candle displacement leaves a fair value
    gap (bullish: c3.low > c1.high) whose MIDDLE candle falls in the chosen
    New York hour (AM 10-11, PM 14-15, London 03-04; DST handled), body >=
    `displacement` ATRs, gap >= `min_gap` ATRs. Only the FIRST qualifying gap
    per NY day and window is a setup. Bias: 'last_sweep' counts gaps against
    the latest liquidity sweep (sweep of lows -> bullish gaps only, mirrored;
    no sweep within 200 bars -> no trade), 'trend_ema' filters by the trend
    EMA, 'both' passes everything. Retest: a later bar must trade into the
    entry level (gap near edge, or its middle = "consequent encroachment")
    within `wait_bars`; the engine then buys/sells at the NEXT bar's open —
    exactly the panel's "it does not rest a limit order" semantics. Stop:
    pattern extreme (min/max of the three FVG candles) buffered by
    `stop_buffer` ATRs (interpretation of "extra room beyond the stop level";
    the panel does not define the level itself). Target: nearest confirmed
    swing level in the profit direction at least 1R away (swings use the same
    `swing` fractal length as the bias), falling back to `rr` x R. Any trade
    still open at the first bar at/after 16:00 New York is closed when
    `close_at_ny_close` is set (decided at that bar, filled at its next open —
    a documented one-bar-late approximation of "close at 4 pm"). The panel's
    "AI double-check" and "News check" are advice-only and are not modeled.
    """
    name = 'ict_silver_bullet'

    def __init__(self, **params):
        super().__init__(**params)
        self.window = params.get('window', 'am')
        self.bias = params.get('bias', 'both')
        self.trend_ema = int(params.get('trend_ema', 50))
        self.swing = int(params.get('swing', 5))
        self.displacement = float(params.get('displacement', 1.5))
        self.min_gap = float(params.get('min_gap', 0.25))
        self.entry = params.get('entry', 'edge')
        self.wait_bars = int(params.get('wait_bars', 20))
        self.stop_buffer = float(params.get('stop_buffer', 0.5))
        self.target = params.get('target', 'liquidity')
        self.rr = float(params.get('rr', 2.0))
        self.atr_period = int(params.get('atr_period', 14))
        self.close_at_ny_close = bool(params.get('close_at_ny_close', True))
        self.trade = params.get('trade', 'both')
        if self.window not in ('am', 'pm', 'london', 'all'):
            raise ValueError('Invalid window')
        if self.bias not in ('last_sweep', 'trend_ema', 'both'):
            raise ValueError('Invalid bias')
        if self.entry not in ('edge', 'middle'):
            raise ValueError('Invalid entry level')
        if self.target not in ('liquidity', 'r_multiple'):
            raise ValueError('Invalid target mode')
        if self.swing < 1 or self.displacement < 0 or self.min_gap < 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(30, self.atr_period * 2, (self.swing + 1) * 3,
                   self.trend_ema if self.bias == 'trend_ema' else 0)

    def indicators(self, candles):
        self._candles = candles
        self._swing_highs, self._swing_lows = _confirmed_swings(candles, self.swing)
        n = len(candles)
        self._last_hi = [None] * n
        self._last_lo = [None] * n
        for idx, value in self._swing_highs:
            for j in range(idx, n):
                self._last_hi[j] = value
        for idx, value in self._swing_lows:
            for j in range(idx, n):
                self._last_lo[j] = value
        self._used_slots = set()      # (ny_date, window) already consumed
        self._active = None           # dict of the pending gap awaiting retest
        return super().indicators(candles)

    def _window_ok(self, dt):
        if self.window == 'all':
            return True
        hour = _ny_local(dt).hour
        return {'am': hour == 10, 'pm': hour == 14, 'london': hour == 3}[self.window]

    def _latest_sweep(self, i):
        """Direction of the most recent liquidity sweep within 200 bars: 'bullish'
        (sweep of lows -> faded up) or 'bearish' (sweep of highs -> faded down)."""
        for t in range(i - 1, max(0, i - 201), -1):
            bar = self._candles[t]
            prev_lo = self._last_lo[t - 1] if t >= 1 else None
            if prev_lo is not None and bar.low < prev_lo and bar.close > prev_lo:
                return 'bullish'
            prev_hi = self._last_hi[t - 1] if t >= 1 else None
            if prev_hi is not None and bar.high > prev_hi and bar.close < prev_hi:
                return 'bearish'
        return None

    def _bias_ok(self, direction, i, indicator):
        if self.bias == 'both':
            return True
        if self.bias == 'trend_ema':
            close = indicator.close(i)
            trend = indicator.ema(self.trend_ema)[i]
            return (close > trend) if direction == 'bullish' else (close < trend)
        return self._latest_sweep(i) == direction

    def _try_new_gap(self, i, indicator):
        if i < 2 or not self._window_ok(self._candles[i - 1].time):
            return
        c1, c2, c3 = self._candles[i - 2], self._candles[i - 1], self._candles[i]
        atr = indicator.atr(self.atr_period)[i - 1]
        if atr <= 0:
            return
        body = abs(c2.close - c2.open)
        if self.displacement > 0 and body < self.displacement * atr:
            return
        bullish = c3.low > c1.high
        bearish = c3.high < c1.low
        if not (bullish or bearish):
            return
        if bullish and bearish:
            return
        direction = 'bullish' if bullish else 'bearish'
        gap_size = (c3.low - c1.high) if bullish else (c1.low - c3.high)
        if gap_size < self.min_gap * atr:
            return
        if not self._bias_ok(direction, i, indicator):
            return
        _, ny_date = _ny_minutes(c2.time)
        slot = (ny_date, self.window)
        if slot in self._used_slots:
            return          # first qualifying gap of the window per NY day only
        self._used_slots.add(slot)
        if direction == 'bullish' and self.trade in ('both', 'long'):
            level = c3.low if self.entry == 'edge' else (c1.high + c3.low) / 2.0
            self._active = {'direction': 'bullish', 'level': level, 'formed': i,
                            'extreme': min(c1.low, c2.low, c3.low)}
        elif direction == 'bearish' and self.trade in ('both', 'short'):
            level = c3.high if self.entry == 'edge' else (c3.high + c1.low) / 2.0
            self._active = {'direction': 'bearish', 'level': level, 'formed': i,
                            'extreme': max(c1.high, c2.high, c3.high)}
        else:
            self._active = None

    def _retest_entry(self, i, indicator):
        gap = self._active
        bar = self._candles[i]
        touched = (bar.low <= gap['level']) if gap['direction'] == 'bullish' \
            else (bar.high >= gap['level'])
        if not touched:
            return None
        atr = indicator.atr(self.atr_period)[i]
        if atr <= 0:
            return None
        level = gap['level']
        if gap['direction'] == 'bullish':
            stop = gap['extreme'] - self.stop_buffer * atr
            if stop >= level:
                return None
            risk = level - stop
            target = self._liquidity_target(i, 'bullish', level, risk) \
                if self.target == 'liquidity' else level + self.rr * risk
            self._active = None
            return Decision('enter_long', stop, max(target, level + 0.1 * risk))
        stop = gap['extreme'] + self.stop_buffer * atr
        if stop <= level:
            return None
        risk = stop - level
        target = self._liquidity_target(i, 'bearish', level, risk) \
            if self.target == 'liquidity' else level - self.rr * risk
        self._active = None
        return Decision('enter_short', stop, min(target, level - 0.1 * risk))

    def _liquidity_target(self, i, direction, level, risk):
        if direction == 'bullish':
            candidates = [v for c, v in self._swing_highs if c <= i and v >= level + risk]
            if candidates:
                return min(candidates)
            return level + self.rr * risk
        candidates = [v for c, v in self._swing_lows if c <= i and v <= level - risk]
        if candidates:
            return max(candidates)
        return level - self.rr * risk

    def decide(self, i, indicator, position):
        if position is not None:
            if self.close_at_ny_close:
                minutes, day = _ny_minutes(self._candles[i].time)
                prev_minutes, prev_day = _ny_minutes(self._candles[i - 1].time) if i >= 1 else (0, day)
                if minutes >= 16 * 60 and (prev_minutes < 16 * 60 or prev_day != day):
                    return Decision('exit')
            return None
        if self._active is not None:
            if i - self._active['formed'] > self.wait_bars:
                self._active = None
            else:
                decision = self._retest_entry(i, indicator)
                if decision is not None:
                    return decision
        if self._active is None:
            self._try_new_gap(i, indicator)
        return None


def build_strategy(name, params):
    classes = {EmaCross.name: EmaCross, EmaCrossRegime.name: EmaCrossRegime,
               DonchianBreakout.name: DonchianBreakout, TrendPullback.name: TrendPullback,
               SqueezeBreakout.name: SqueezeBreakout, ConnorsRsi2.name: ConnorsRsi2,
               TimeSeriesMomentum.name: TimeSeriesMomentum, SessionBreakout.name: SessionBreakout,
               AdxDonchian.name: AdxDonchian, BbRsiReversion.name: BbRsiReversion,
               IbsReversion.name: IbsReversion, TurtleSoup.name: TurtleSoup,
               VolatilityBreakout.name: VolatilityBreakout, MacdCross.name: MacdCross,
               IchimokuCross.name: IchimokuCross, SuperTrendFlip.name: SuperTrendFlip,
               EmaTrendCross.name: EmaTrendCross, IctSilverBullet.name: IctSilverBullet,
               TripleEmaAlignment.name: TripleEmaAlignment, PsarFlip.name: PsarFlip,
               IchimokuBreakout.name: IchimokuBreakout, HeikinAshiTrend.name: HeikinAshiTrend,
               AdxEmaCross.name: AdxEmaCross, KeltnerBreakout.name: KeltnerBreakout,
               AtrVolatilityBreakout.name: AtrVolatilityBreakout, RsiReversal.name: RsiReversal,
               BbMeanReversion.name: BbMeanReversion, ZScoreReversion.name: ZScoreReversion,
               VwapReversion.name: VwapReversion, CciMomentum.name: CciMomentum,
               RocMomentum.name: RocMomentum, WilliamsPullback.name: WilliamsPullback,
               StochCrossover.name: StochCrossover, StochRsiReversal.name: StochRsiReversal,
               LiquiditySweep.name: LiquiditySweep, FvgRetest.name: FvgRetest,
               SweepStructureFvg.name: SweepStructureFvg, CustomRulesExample.name: CustomRulesExample}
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
        self.squeeze_mode = params.get('squeeze_mode', 'bb_kc')   # or 'tightest' (catalogue)
        self.lookback = int(params.get('lookback', 60))
        if self.bb_period < 2 or self.sl_atr <= 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')
        if self.squeeze_mode not in ('bb_kc', 'tightest'):
            raise ValueError('Invalid squeeze mode')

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
        if self.squeeze_mode == 'tightest':
            width = upper[i - 1] - lower[i - 1]
            lookbacks = []
            for j in range(max(self.bb_period, i - self.lookback + 1), i):
                lookbacks.append(upper[j] - lower[j])
            squeezed = lookbacks and width <= min(lookbacks)
        else:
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
    if family == EmaTrendCross.name:
        grid = []
        for fast, slow in ((9, 21), (12, 26), (21, 55), (50, 200)):
            for trend_ema in (0, 200):
                for stop_pct in (2.0, 3.0, 5.0):
                    grid.append({'family': family, 'fast': fast, 'slow': slow,
                                 'trend_ema': trend_ema, 'stop_pct': stop_pct,
                                 'take_profit_pct': 0.0, 'trade': 'both'})
        return grid
    if family == IctSilverBullet.name:
        grid = []
        for bias in ('last_sweep', 'trend_ema', 'both'):
            for entry in ('edge', 'middle'):
                grid.append({'family': family, 'window': 'am', 'bias': bias,
                             'trend_ema': 50, 'swing': 5, 'displacement': 1.5,
                             'min_gap': 0.25, 'entry': entry, 'wait_bars': 20,
                             'stop_buffer': 0.5, 'target': 'liquidity', 'rr': 2.0,
                             'atr_period': 14, 'close_at_ny_close': True, 'trade': 'both'})
        return grid
    catalogue = {
        # (family, [param dicts...]) - small honest grids centred on the catalogue defaults
        TripleEmaAlignment.name: [{'fast': 8, 'mid': 21, 'slow': 55, 'stop_pct': 3.0},
                                  {'fast': 8, 'mid': 21, 'slow': 55, 'stop_pct': 5.0}],
        PsarFlip.name: [{'step': 0.02, 'max_af': 0.2, 'stop_pct': 5.0},
                        {'step': 0.03, 'max_af': 0.2, 'stop_pct': 5.0}],
        IchimokuBreakout.name: [{'tenkan': 9, 'kijun': 26, 'senkou': 52, 'stop_pct': 5.0}],
        HeikinAshiTrend.name: [{'streak': 3, 'stop_pct': 4.0}, {'streak': 5, 'stop_pct': 4.0}],
        AdxEmaCross.name: [{'fast': 9, 'slow': 21, 'adx_min': 25.0, 'stop_pct': 3.0},
                           {'fast': 12, 'slow': 26, 'adx_min': 25.0, 'stop_pct': 3.0}],
        KeltnerBreakout.name: [{'ema_period': 20, 'atr_period': 10, 'mult': 2.0, 'stop_pct': 3.0},
                               {'ema_period': 20, 'atr_period': 20, 'mult': 2.0, 'stop_pct': 3.0}],
        AtrVolatilityBreakout.name: [{'atr_period': 14, 'mult': 1.5, 'trail': 2.0, 'stop_pct': 3.0},
                                     {'atr_period': 14, 'mult': 1.5, 'trail': 3.0, 'stop_pct': 3.0}],
        RsiReversal.name: [{'confirm': 0, 'stop_pct': 3.0}, {'confirm': 1, 'stop_pct': 3.0}],
        BbMeanReversion.name: [{'period': 20, 'mult': 2.0, 'stop_pct': 2.5},
                               {'period': 20, 'mult': 1.5, 'stop_pct': 2.5}],
        ZScoreReversion.name: [{'lookback': 50, 'entry_z': 2.0, 'stop_pct': 3.0},
                               {'lookback': 50, 'entry_z': 1.5, 'stop_pct': 3.0}],
        VwapReversion.name: [{'vwap_period': 96, 'threshold': 0.005, 'stop_pct': 2.5},
                             {'vwap_period': 96, 'threshold': 0.003, 'stop_pct': 2.5}],
        CciMomentum.name: [{'period': 20, 'entry': 100.0, 'stop_pct': 3.0},
                           {'period': 20, 'entry': 150.0, 'stop_pct': 3.0}],
        RocMomentum.name: [{'period': 24, 'smooth': 3, 'stop_pct': 3.0},
                           {'period': 12, 'smooth': 3, 'stop_pct': 3.0}],
        WilliamsPullback.name: [{'oversold': -80.0, 'overbought': -20.0, 'stop_pct': 3.0},
                                {'oversold': -90.0, 'overbought': -10.0, 'stop_pct': 3.0}],
        StochCrossover.name: [{'zone': 20.0, 'stop_pct': 2.5}, {'zone': 25.0, 'stop_pct': 2.5}],
        StochRsiReversal.name: [{'zone': 20.0, 'stop_pct': 2.5}, {'zone': 15.0, 'stop_pct': 2.5}],
        LiquiditySweep.name: [{'range_mode': 'asian', 'rr': 2.0, 'stop_pct': 2.0},
                              {'range_mode': 'prevday', 'rr': 2.0, 'stop_pct': 2.0}],
        FvgRetest.name: [{'displacement': 1.5, 'wait_bars': 20, 'stop_pct': 2.0, 'rr': 2.0},
                         {'displacement': 2.0, 'wait_bars': 10, 'stop_pct': 2.0, 'rr': 2.0}],
        SweepStructureFvg.name: [{'swing': 5, 'displacement': 1.5, 'wait_bars': 20, 'stop_pct': 2.0, 'rr': 2.0}],
        CustomRulesExample.name: [{'fast': 9, 'slow': 21, 'rsi_gate': 50.0, 'stop_pct': 3.0},
                                  {'fast': 9, 'slow': 21, 'rsi_gate': 55.0, 'stop_pct': 3.0}],
        # catalogue-mapped families: add catalogue-default points to their grids
        MacdCross.name: [{'fast': 12, 'slow': 26, 'signal': 9, 'zero_filter': 0, 'sl_atr': 3.0},
                         {'fast': 12, 'slow': 26, 'signal': 9, 'zero_filter': 1, 'sl_atr': 3.0},
                         {'fast': 12, 'slow': 26, 'signal': 9, 'rsi_gate': 70, 'sl_atr': 3.0}],
        DonchianBreakout.name: [{'entry_n': 20, 'exit_n': 10, 'sl_atr': 2.0},
                                {'entry_n': 20, 'exit_n': 10, 'sl_atr': 4.0}],
        SqueezeBreakout.name: [{'squeeze_mode': 'tightest', 'lookback': 60, 'sl_atr': 1.5},
                               {'squeeze_mode': 'bb_kc', 'sl_atr': 1.5}],
        SessionBreakout.name: [{'session_end': 2, 'breakout_hour': 2, 'rr': 2.0, 'time_stop': 22},
                               {'session_end': 2, 'breakout_hour': 3, 'rr': 2.0, 'time_stop': 21}],
    }
    if family in catalogue:
        return [{'family': family, **point} for point in catalogue[family]]
    raise ValueError(f'Unknown research family: {family}')


# ---------------------------------------------------------------------------
# Catalogue template ports (2026-12-18). Every interpretation of catalogue
# text that the docs leave open is flagged in the class docstring and covered
# by tests in tests/test_backtest_templates.py.
# ---------------------------------------------------------------------------

def _pct_bracket(close, stop_pct, side):
    """Percent-of-price hard stop + far no-op target (catalogue 'Default stop').
    Long: stop below, target far above (1.5x close); short mirrored (0.5x)."""
    if side == 'long':
        return close * (1.0 - stop_pct / 100.0), close * 1.5
    return close * (1.0 + stop_pct / 100.0), close * 0.5


def _trade_allows(direction, trade):
    return trade == 'both' or trade == direction


class TripleEmaAlignment(Strategy):
    """Catalogue 'Triple EMA Alignment (1h)': three EMAs stacked in order.
    Interpretation: enter when the stack first forms, exit when it breaks;
    percent stop as crash guard (docs give no exit rule)."""
    name = 'triple_ema'

    def __init__(self, **params):
        super().__init__(**params)
        self.fast = int(params.get('fast', 8))
        self.mid = int(params.get('mid', 21))
        self.slow = int(params.get('slow', 55))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if not 0 < self.fast < self.mid < self.slow or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.slow + 10

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        fast, mid, slow = indicator.ema(self.fast), indicator.ema(self.mid), indicator.ema(self.slow)
        ordered_long = fast[i] > mid[i] > slow[i]
        ordered_short = fast[i] < mid[i] < slow[i]
        if position is not None:
            if position.side == 'long' and not ordered_long:
                return Decision('exit')
            if position.side == 'short' and not ordered_short:
                return Decision('exit')
            return None
        prev_long = fast[i - 1] > mid[i - 1] > slow[i - 1]
        prev_short = fast[i - 1] < mid[i - 1] < slow[i - 1]
        close = indicator.close(i)
        if ordered_long and not prev_long and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if ordered_short and not prev_short and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class PsarFlip(Strategy):
    """Catalogue 'Parabolic SAR (4h)': flip long/short when price crosses a PSAR
    dot. Interpretation: flips are the PSAR direction changes; exit on the
    opposite flip; percent stop as crash guard."""
    name = 'psar_flip'

    def __init__(self, **params):
        super().__init__(**params)
        self.step = float(params.get('step', 0.02))
        self.max_af = float(params.get('max_af', 0.2))
        self.stop_pct = float(params.get('stop_pct', 5.0))
        self.trade = params.get('trade', 'both')
        if self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return 60

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        _, direction = indicator.psar(self.step, self.max_af)
        flipped = direction[i] != direction[i - 1]
        close = indicator.close(i)
        if position is not None:
            if flipped and position.side == 'long' and direction[i] == -1:
                return Decision('exit')
            if flipped and position.side == 'short' and direction[i] == 1:
                return Decision('exit')
            return None
        if flipped and direction[i] == 1 and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if flipped and direction[i] == -1 and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class IchimokuBreakout(Strategy):
    """Catalogue 'Ichimoku Cloud Breakout (4h)': buy when price rises above the
    cloud with Tenkan above Kijun. Interpretation: enter on close beyond the
    plotted cloud with agreement; exit when close returns inside the cloud;
    percent stop as crash guard."""
    name = 'ichimoku_breakout'

    def __init__(self, **params):
        super().__init__(**params)
        self.tenkan = int(params.get('tenkan', 9))
        self.kijun = int(params.get('kijun', 26))
        self.senkou = int(params.get('senkou', 52))
        self.stop_pct = float(params.get('stop_pct', 5.0))
        self.trade = params.get('trade', 'both')
        if self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.senkou + self.kijun + 10

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        tenkan, kijun, span_a, span_b = indicator.ichimoku(self.tenkan, self.kijun, self.senkou)
        if span_a[i] is None or span_b[i] is None:
            return None
        cloud_top = max(span_a[i], span_b[i])
        cloud_bottom = min(span_a[i], span_b[i])
        close = indicator.close(i)
        if position is not None:
            inside = cloud_bottom <= close <= cloud_top
            if inside:
                return Decision('exit')
            return None
        if tenkan[i] is None or kijun[i] is None:
            return None
        if close > cloud_top and tenkan[i] > kijun[i] and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if close < cloud_bottom and tenkan[i] < kijun[i] and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class HeikinAshiTrend(Strategy):
    """Catalogue 'Heikin Ashi Trend (4h)': trade after `streak` same-colour HA
    candles in a row. Interpretation: enter on the streak bar, exit on the first
    opposite-colour HA candle; percent stop as crash guard."""
    name = 'heikin_ashi'

    def __init__(self, **params):
        super().__init__(**params)
        self.streak = int(params.get('streak', 3))
        self.stop_pct = float(params.get('stop_pct', 4.0))
        self.trade = params.get('trade', 'both')
        if self.streak < 2 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return 60

    def decide(self, i, indicator, position):
        if i < 1:
            return None
        ha = indicator.heikin_ashi()
        green = [entry[3] > entry[0] for entry in ha]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and not green[i]:
                return Decision('exit')
            if position.side == 'short' and green[i]:
                return Decision('exit')
            return None
        run = 1
        while run < self.streak and i - run >= 0 and green[i - run] == green[i]:
            run += 1
        if run < self.streak:
            return None
        if green[i] and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if not green[i] and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class AdxEmaCross(Strategy):
    """Catalogue 'ADX Trend Filter (1h)': the EMA trend cross (9/21 defaults)
    only when ADX(14) >= adx_min. Exit on the opposite cross."""
    name = 'adx_ema_cross'

    def __init__(self, **params):
        super().__init__(**params)
        self.fast = int(params.get('fast', 9))
        self.slow = int(params.get('slow', 21))
        self.adx_period = int(params.get('adx_period', 14))
        self.adx_min = float(params.get('adx_min', 25.0))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if not 0 < self.fast < self.slow or self.adx_min <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.slow * 3, self.adx_period * 3)

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        fast, slow = indicator.ema(self.fast), indicator.ema(self.slow)
        crossed_up = fast[i - 1] <= slow[i - 1] < fast[i]
        crossed_down = fast[i - 1] >= slow[i - 1] > fast[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and crossed_down:
                return Decision('exit')
            if position.side == 'short' and crossed_up:
                return Decision('exit')
            return None
        if indicator.adx(self.adx_period)[i] < self.adx_min:
            return None
        if crossed_up and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if crossed_down and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class KeltnerBreakout(Strategy):
    """Catalogue 'Keltner Channel Breakout (1h)': trade closes outside the
    EMA/ATR channel, exit when the close returns inside."""
    name = 'keltner_breakout'

    def __init__(self, **params):
        super().__init__(**params)
        self.ema_period = int(params.get('ema_period', 20))
        self.atr_period = int(params.get('atr_period', 10))
        self.mult = float(params.get('mult', 2.0))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if self.mult <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.ema_period, self.atr_period) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        mid = indicator.ema(self.ema_period)[i]
        band = self.mult * indicator.atr(self.atr_period)[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and close <= mid + band:
                return Decision('exit')
            if position.side == 'short' and close >= mid - band:
                return Decision('exit')
            return None
        if band <= 0:
            return None
        if close > mid + band and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if close < mid - band and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class AtrVolatilityBreakout(Strategy):
    """Catalogue 'ATR Volatility Breakout (1h)': a bar moving more than
    `mult` x ATR starts a leg; the exit is an ATR chandelier trail
    (`trail` x ATR behind the best price) plus the percent stop."""
    name = 'atr_volatility_breakout'

    def __init__(self, **params):
        super().__init__(**params)
        self.atr_period = int(params.get('atr_period', 14))
        self.mult = float(params.get('mult', 1.5))
        self.trail = float(params.get('trail', 2.0))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if self.mult <= 0 or self.trail <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.atr_period * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        atr = indicator.atr(self.atr_period)[i - 1]
        candle = indicator.candle(i)
        close = indicator.close(i)
        if position is not None:
            trail_atr = indicator.atr(self.atr_period)[i]
            if position.side == 'long':
                best = max(indicator.candle(j).high for j in range(position.entry_index, i + 1))
                if close < best - self.trail * trail_atr:
                    return Decision('exit')
            else:
                best = min(indicator.candle(j).low for j in range(position.entry_index, i + 1))
                if close > best + self.trail * trail_atr:
                    return Decision('exit')
            return None
        if atr <= 0:
            return None
        move = candle.close - candle.open
        if abs(move) > self.mult * atr:
            if move > 0 and _trade_allows('long', self.trade):
                return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
            if move < 0 and _trade_allows('short', self.trade):
                return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class RsiReversal(Strategy):
    """Catalogue 'RSI Reversal (1h)': buy RSI < 30 / sell RSI > 70, optional
    'price turns' confirmation (RSI ticks back), exit through the 50 line."""
    name = 'rsi_reversal'

    def __init__(self, **params):
        super().__init__(**params)
        self.rsi_period = int(params.get('rsi_period', 14))
        self.buy_level = float(params.get('buy_level', 30.0))
        self.sell_level = float(params.get('sell_level', 70.0))
        self.exit_level = float(params.get('exit_level', 50.0))
        self.confirm = bool(int(params.get('confirm', 0)))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if not 0 < self.buy_level < self.exit_level < self.sell_level < 100 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.rsi_period * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        rsi = indicator.rsi(self.rsi_period)
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and rsi[i] >= self.exit_level:
                return Decision('exit')
            if position.side == 'short' and rsi[i] <= self.exit_level:
                return Decision('exit')
            return None
        turned_up = rsi[i] > rsi[i - 1]
        turned_down = rsi[i] < rsi[i - 1]
        if rsi[i] < self.buy_level and (not self.confirm or turned_up) and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if rsi[i] > self.sell_level and (not self.confirm or turned_down) and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class BbMeanReversion(Strategy):
    """Catalogue 'Bollinger Mean Reversion (15m)': short closes above the upper
    band, buy closes below the lower band, exit at the middle average."""
    name = 'bb_mean_reversion'

    def __init__(self, **params):
        super().__init__(**params)
        self.period = int(params.get('period', 20))
        self.mult = float(params.get('mult', 2.0))
        self.stop_pct = float(params.get('stop_pct', 2.5))
        self.trade = params.get('trade', 'both')
        if self.period < 2 or self.mult <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.period * 3

    def decide(self, i, indicator, position):
        if i < 1:
            return None
        upper, lower = indicator.bollinger(self.period, self.mult)
        middle = indicator.sma(self.period)[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and close >= middle:
                return Decision('exit')
            if position.side == 'short' and close <= middle:
                return Decision('exit')
            return None
        if close < lower[i] and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if close > upper[i] and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class ZScoreReversion(Strategy):
    """Catalogue 'Z-Score Reversion (1h)': fade |z| >= entry_z standard
    deviations from the `lookback`-bar average, exit near the average."""
    name = 'zscore_reversion'

    def __init__(self, **params):
        super().__init__(**params)
        self.lookback = int(params.get('lookback', 50))
        self.entry_z = float(params.get('entry_z', 2.0))
        self.exit_z = float(params.get('exit_z', 0.25))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if self.lookback < 2 or self.entry_z <= 0 or self.exit_z < 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.lookback * 2

    def decide(self, i, indicator, position):
        if i < self.lookback:
            return None
        mean = indicator.sma(self.lookback)[i]
        dev = indicator.stdev(self.lookback)[i]
        if dev <= 0:
            return None
        z = (indicator.close(i) - mean) / dev
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and z <= self.exit_z:
                return Decision('exit')
            if position.side == 'short' and z >= -self.exit_z:
                return Decision('exit')
            return None
        if z <= -self.entry_z and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if z >= self.entry_z and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class VwapReversion(Strategy):
    """Catalogue 'VWAP Reversion (15m, crypto only)': fade stretches beyond
    `threshold` fractional distance from rolling VWAP, exit at the VWAP.
    Requires volume data (raises ValueError without it)."""
    name = 'vwap_reversion'

    def __init__(self, **params):
        super().__init__(**params)
        self.vwap_period = int(params.get('vwap_period', 96))
        self.threshold = float(params.get('threshold', 0.005))
        self.exit_dist = float(params.get('exit_dist', 0.0005))
        self.stop_pct = float(params.get('stop_pct', 2.5))
        self.trade = params.get('trade', 'both')
        if self.vwap_period < 1 or self.threshold <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.vwap_period * 2

    def decide(self, i, indicator, position):
        if i < 1:
            return None
        vwap = indicator.vwap(self.vwap_period)[i]
        close = indicator.close(i)
        deviation = (close - vwap) / vwap if vwap > 0 else 0.0
        if position is not None:
            if position.side == 'long' and deviation >= -self.exit_dist:
                return Decision('exit')
            if position.side == 'short' and deviation <= self.exit_dist:
                return Decision('exit')
            return None
        if deviation <= -self.threshold and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if deviation >= self.threshold and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class CciMomentum(Strategy):
    """Catalogue 'CCI Momentum (1h)': ride moves beyond +-`entry`, exit when
    CCI returns to zero."""
    name = 'cci_momentum'

    def __init__(self, **params):
        super().__init__(**params)
        self.period = int(params.get('period', 20))
        self.entry = float(params.get('entry', 100.0))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if self.period < 1 or self.entry <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return self.period * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        cci = indicator.cci(self.period)
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and cci[i - 1] > 0 >= cci[i]:
                return Decision('exit')
            if position.side == 'short' and cci[i - 1] < 0 <= cci[i]:
                return Decision('exit')
            return None
        crossed_up = cci[i - 1] <= self.entry < cci[i]
        crossed_down = cci[i - 1] >= -self.entry > cci[i]
        if crossed_up and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if crossed_down and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class RocMomentum(Strategy):
    """Catalogue 'ROC Momentum (1h)': smoothed rate-of-change turns through
    zero; exit on the opposite turn."""
    name = 'roc_momentum'

    def __init__(self, **params):
        super().__init__(**params)
        self.period = int(params.get('period', 24))
        self.smooth = int(params.get('smooth', 3))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if self.period < 1 or self.smooth < 1 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return (self.period + self.smooth) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        roc = indicator.roc(self.period, self.smooth)
        crossed_up = roc[i - 1] <= 0 < roc[i]
        crossed_down = roc[i - 1] >= 0 > roc[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and crossed_down:
                return Decision('exit')
            if position.side == 'short' and crossed_up:
                return Decision('exit')
            return None
        if crossed_up and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if crossed_down and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class WilliamsPullback(Strategy):
    """Catalogue 'Williams %R Pullback (1h)': in an uptrend (close > SMA50)
    buy dips into oversold %R (< -80), mirrored in downtrends; exit at the
    -50 midline."""
    name = 'willr_pullback'

    def __init__(self, **params):
        super().__init__(**params)
        self.r_period = int(params.get('r_period', 14))
        self.trend = int(params.get('trend', 50))
        self.oversold = float(params.get('oversold', -80.0))
        self.overbought = float(params.get('overbought', -20.0))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if not -100 < self.oversold < self.overbought < 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.r_period, self.trend) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        willr = indicator.williams_r(self.r_period)
        sma = indicator.sma(self.trend)[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and willr[i] >= -50:
                return Decision('exit')
            if position.side == 'short' and willr[i] <= -50:
                return Decision('exit')
            return None
        if close > sma and willr[i] < self.oversold and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if close < sma and willr[i] > self.overbought and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class StochCrossover(Strategy):
    """Catalogue 'Stochastic Crossover (1h)': %K/%D crosses only inside the
    oversold (< zone) or overbought (> 100-zone) areas; exit at the 50 line."""
    name = 'stoch_crossover'

    def __init__(self, **params):
        super().__init__(**params)
        self.k_period = int(params.get('k_period', 14))
        self.k_smooth = int(params.get('k_smooth', 3))
        self.d_period = int(params.get('d_period', 3))
        self.zone = float(params.get('zone', 20.0))
        self.stop_pct = float(params.get('stop_pct', 2.5))
        self.trade = params.get('trade', 'both')
        if not 0 < self.zone < 50 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return (self.k_period + self.d_period + self.k_smooth) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        k, d = indicator.stochastic(self.k_period, self.k_smooth, self.d_period)
        crossed_up = k[i - 1] <= d[i - 1] < k[i]
        crossed_down = k[i - 1] >= d[i - 1] > k[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and k[i] <= 50:
                return Decision('exit')
            if position.side == 'short' and k[i] >= 50:
                return Decision('exit')
            return None
        if crossed_up and k[i] < self.zone and d[i] < self.zone and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if crossed_down and k[i] > 100 - self.zone and d[i] > 100 - self.zone and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class StochRsiReversal(Strategy):
    """Catalogue 'Stoch RSI Reversal (1h)': stochastic of RSI; trades the %K/%D
    turns at the extremes; exit at the 50 line."""
    name = 'stoch_rsi'

    def __init__(self, **params):
        super().__init__(**params)
        self.rsi_period = int(params.get('rsi_period', 14))
        self.stoch_period = int(params.get('stoch_period', 14))
        self.k_smooth = int(params.get('k_smooth', 3))
        self.d_period = int(params.get('d_period', 3))
        self.zone = float(params.get('zone', 20.0))
        self.stop_pct = float(params.get('stop_pct', 2.5))
        self.trade = params.get('trade', 'both')
        if not 0 < self.zone < 50 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return (self.rsi_period + self.stoch_period) * 3

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        k, d = indicator.stoch_rsi(self.rsi_period, self.stoch_period, self.k_smooth, self.d_period)
        crossed_up = k[i - 1] <= d[i - 1] < k[i]
        crossed_down = k[i - 1] >= d[i - 1] > k[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and k[i] >= 50:
                return Decision('exit')
            if position.side == 'short' and k[i] <= 50:
                return Decision('exit')
            return None
        if crossed_up and k[i] < self.zone and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if crossed_down and k[i] > 100 - self.zone and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


class LiquiditySweep(Strategy):
    """Catalogue 'Liquidity Sweep Reversal (15m)': price pokes beyond the Asian
    range (or prior day range) inside a killzone, then closes back - the sweep
    is faded with the stop beyond the sweep and a 2R target.

    Interpretation: levels from the UTC 00:00-07:00 Asian window (or prior UTC
    day high/low per `range_mode`); killzones London 07:00-10:00 and NY
    12:00-15:00 UTC (platform timestamps are UTC in our data). One sweep
    decision per day."""
    name = 'liquidity_sweep'

    def __init__(self, **params):
        super().__init__(**params)
        self.range_mode = params.get('range_mode', 'asian')   # 'asian' | 'prevday'
        self.asian_end = int(params.get('asian_end', 7))
        self.rr = float(params.get('rr', 2.0))
        self.stop_pct = float(params.get('stop_pct', 2.0))
        self.trade = params.get('trade', 'both')
        self._fired = set()
        if self.range_mode not in ('asian', 'prevday') or self.rr <= 0 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return 48

    def indicators(self, candles):
        self._fired = set()
        return IndicatorFactory(candles)

    def _levels(self, i, indicator):
        bar = indicator.candle(i)
        day = bar.time.date()
        highs, lows = [], []
        j = i - 1
        while j >= 0:
            candle = indicator.candle(j)
            if self.range_mode == 'asian':
                if candle.time.date() != day or candle.time.hour >= self.asian_end:
                    break
                highs.append(candle.high)
                lows.append(candle.low)
            else:
                if candle.time.date() == day:
                    j -= 1
                    continue
                break
            j -= 1
        if self.range_mode == 'prevday':
            k = i - 1
            highs, lows = [], []
            while k >= 0 and indicator.candle(k).time.date() == day:
                k -= 1
            if k < 0:
                return None
            prev_day = indicator.candle(k).time.date()
            while k >= 0 and indicator.candle(k).time.date() == prev_day:
                highs.append(indicator.candle(k).high)
                lows.append(indicator.candle(k).low)
                k -= 1
        if len(highs) < 1:
            return None
        return max(highs), min(lows)

    def decide(self, i, indicator, position):
        if i < 2 or position is not None:
            return None
        bar = indicator.candle(i)
        day = bar.time.date()
        in_kz = (7 <= bar.time.hour < 10) or (12 <= bar.time.hour < 15)
        if not in_kz or day in self._fired:
            return None
        levels = self._levels(i, indicator)
        if levels is None:
            return None
        high, low = levels
        if high <= low:
            return None
        swept_high = bar.high > high and bar.close < high
        swept_low = bar.low < low and bar.close > low
        if swept_high and _trade_allows('short', self.trade):
            self._fired.add(day)
            stop = max(bar.high, high) + 0.1 * (high - low)   # just beyond the sweep
            risk = stop - bar.close
            return Decision('enter_short', stop, bar.close - self.rr * risk)
        if swept_low and _trade_allows('long', self.trade):
            self._fired.add(day)
            stop = min(bar.low, low) - 0.1 * (high - low)
            risk = bar.close - stop
            return Decision('enter_long', stop, bar.close + self.rr * risk)
        return None


class FvgRetest(Strategy):
    """Catalogue 'FVG Retest (15m)': a 1.5x displacement candle leaves a fair
    value gap; up to `wait_bars` later the bot enters on the retest with a 2R
    target. Interpretation: the FVG is the 3-candle imbalance (c3.low > c1.high
    bullish / mirrored bearish) formed by the displacement candle; the stop is
    the catalogue percent stop; the retest decision fills next open (engine
    native). No window or slot restriction (that is Silver Bullet's)."""
    name = 'fvg_retest'

    def __init__(self, **params):
        super().__init__(**params)
        self.displacement = float(params.get('displacement', 1.5))
        self.wait_bars = int(params.get('wait_bars', 20))
        self.stop_pct = float(params.get('stop_pct', 2.0))
        self.rr = float(params.get('rr', 2.0))
        self.atr_period = int(params.get('atr_period', 14))
        self.trade = params.get('trade', 'both')
        self._active = None
        if self.displacement <= 0 or self.wait_bars < 1 or self.stop_pct <= 0 or self.rr <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(30, self.atr_period * 2)

    def indicators(self, candles):
        self._active = None
        return IndicatorFactory(candles)

    def decide(self, i, indicator, position):
        if i < 2 or position is not None:
            return None
        atr = indicator.atr(self.atr_period)[i]
        if self._active is not None:
            gap = self._active
            if i - gap['formed'] > self.wait_bars:
                self._active = None
            else:
                c = indicator.close(i)
                low = indicator.candle(i).low
                high = indicator.candle(i).high
                if gap['direction'] == 'long' and low <= gap['level']:
                    self._active = None
                    stop = gap['level'] * (1.0 - self.stop_pct / 100.0)
                    risk = gap['level'] - stop
                    return Decision('enter_long', stop, gap['level'] + self.rr * risk)
                if gap['direction'] == 'short' and high >= gap['level']:
                    self._active = None
                    stop = gap['level'] * (1.0 + self.stop_pct / 100.0)
                    risk = stop - gap['level']
                    return Decision('enter_short', stop, gap['level'] - self.rr * risk)
        if atr <= 0 or i < 3:
            return None
        c1, c2, c3 = indicator.candle(i - 2), indicator.candle(i - 1), indicator.candle(i)
        body = abs(c2.close - c2.open)
        if body < self.displacement * atr:
            return None
        if c3.low > c1.high and _trade_allows('long', self.trade):
            self._active = {'direction': 'long', 'level': c3.low, 'low': c1.high, 'high': c3.low,
                            'formed': i}
        elif c3.high < c1.low and _trade_allows('short', self.trade):
            self._active = {'direction': 'short', 'level': c3.high, 'low': c3.high, 'high': c1.low,
                            'formed': i}
        return None


class SweepStructureFvg(Strategy):
    """Catalogue 'Sweep + Structure Shift + FVG (15m)': liquidity sweep, then a
    break of recent market structure in the reversal direction, then entry on
    the fair value gap created by that move.

    Interpretation: sweeps use fractal swings (length `swing`); the structure
    shift is the first close beyond the most recent confirmed swing point
    against the sweep direction; the entry FVG is the displacement imbalance of
    the break leg, retested within `wait_bars`; percent stop; 2R target."""
    name = 'sweep_structure_fvg'

    def __init__(self, **params):
        super().__init__(**params)
        self.swing = int(params.get('swing', 5))
        self.displacement = float(params.get('displacement', 1.5))
        self.wait_bars = int(params.get('wait_bars', 20))
        self.stop_pct = float(params.get('stop_pct', 2.0))
        self.rr = float(params.get('rr', 2.0))
        self.atr_period = int(params.get('atr_period', 14))
        self.trade = params.get('trade', 'both')
        self._state = None
        if self.swing < 2 or self.displacement <= 0 or self.wait_bars < 1 or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(30, self.swing * 2 + self.atr_period * 2)

    def indicators(self, candles):
        self._state = None
        indicator = IndicatorFactory(candles)
        self._swing_highs, self._swing_lows = _confirmed_swings(candles, self.swing)
        return indicator

    def decide(self, i, indicator, position):
        if i < 2 or position is not None:
            return None
        atr = indicator.atr(self.atr_period)[i]
        # pending FVG retest
        if self._state is not None and self._state.get('gap') is not None:
            gap = self._state['gap']
            if i - gap['formed'] > self.wait_bars:
                self._state = None
            else:
                low, high = indicator.candle(i).low, indicator.candle(i).high
                if gap['direction'] == 'long' and low <= gap['level']:
                    self._state = None
                    stop = gap['level'] * (1.0 - self.stop_pct / 100.0)
                    risk = gap['level'] - stop
                    return Decision('enter_long', stop, gap['level'] + self.rr * risk)
                if gap['direction'] == 'short' and high >= gap['level']:
                    self._state = None
                    stop = gap['level'] * (1.0 + self.stop_pct / 100.0)
                    risk = stop - gap['level']
                    return Decision('enter_short', stop, gap['level'] - self.rr * risk)
        if atr <= 0:
            return None
        bar = indicator.candle(i)
        # step 1: sweep of a confirmed swing
        if self._state is None or 'swept' not in self._state:
            for confirm, value in self._swing_lows:
                if confirm < i and bar.low < value and bar.close > value:
                    self._state = {'swept': 'low', 'at': i}
                    break
            if self._state is None or 'swept' not in self._state:
                for confirm, value in self._swing_highs:
                    if confirm < i and bar.high > value and bar.close < value:
                        self._state = {'swept': 'high', 'at': i}
                        break
        # step 2: structure shift + step 3: FVG of the break leg
        if self._state is not None and 'swept' in self._state and self._state.get('gap') is None:
            if i - self._state['at'] > self.wait_bars:
                self._state = None
            elif i >= 3:
                direction = 'long' if self._state['swept'] == 'low' else 'short'
                reference = None
                pool = self._swing_highs if direction == 'long' else self._swing_lows
                for confirm, value in reversed(pool):     # most recent confirmed swing point
                    if confirm <= self._state['at']:
                        reference = value
                        break
                breaks = reference is not None and (
                    bar.close > reference if direction == 'long' else bar.close < reference)
                if breaks:
                    c1, c2, c3 = indicator.candle(i - 2), indicator.candle(i - 1), bar
                    body = abs(c2.close - c2.open)
                    if body >= self.displacement * atr:
                        if direction == 'long' and c3.low > c1.high and _trade_allows('long', self.trade):
                            self._state = {'gap': {'direction': 'long', 'level': c3.low,
                                                   'low': c1.high, 'high': c3.low, 'formed': i}}
                        elif direction == 'short' and c3.high < c1.low and _trade_allows('short', self.trade):
                            self._state = {'gap': {'direction': 'short', 'level': c3.high,
                                                   'low': c3.high, 'high': c1.low, 'formed': i}}
                    # break without a gap: keep the swept state - the break leg may
                    # still produce the displacement FVG on the following bars
        return None


class CustomRulesExample(Strategy):
    """Catalogue 'Custom Rules (1h)' default example: EMA 9/21 cross with RSI
    above 50 for longs (below 50 for shorts). Exit on the opposite cross."""
    name = 'custom_rules'

    def __init__(self, **params):
        super().__init__(**params)
        self.fast = int(params.get('fast', 9))
        self.slow = int(params.get('slow', 21))
        self.rsi_period = int(params.get('rsi_period', 14))
        self.rsi_gate = float(params.get('rsi_gate', 50.0))
        self.stop_pct = float(params.get('stop_pct', 3.0))
        self.trade = params.get('trade', 'both')
        if not 0 < self.fast < self.slow or self.stop_pct <= 0:
            raise ValueError('Invalid strategy parameters')

    def warmup(self):
        return max(self.slow * 3, self.rsi_period * 3)

    def decide(self, i, indicator, position):
        if i < 2:
            return None
        fast, slow = indicator.ema(self.fast), indicator.ema(self.slow)
        crossed_up = fast[i - 1] <= slow[i - 1] < fast[i]
        crossed_down = fast[i - 1] >= slow[i - 1] > fast[i]
        rsi = indicator.rsi(self.rsi_period)[i]
        close = indicator.close(i)
        if position is not None:
            if position.side == 'long' and crossed_down:
                return Decision('exit')
            if position.side == 'short' and crossed_up:
                return Decision('exit')
            return None
        if crossed_up and rsi > self.rsi_gate and _trade_allows('long', self.trade):
            return Decision('enter_long', *_pct_bracket(close, self.stop_pct, 'long'))
        if crossed_down and rsi < self.rsi_gate and _trade_allows('short', self.trade):
            return Decision('enter_short', *_pct_bracket(close, self.stop_pct, 'short'))
        return None


# ---------------------------------------------------------------------------
# Multi-position templates (Grid Trader, DCA Accumulator). The engine is
# single-position and has no limit-order type, so these two get faithful
# standalone simulators producing Trade objects (pnl in basis points of
# position notional - the catalogue quotes everything in %).
# ---------------------------------------------------------------------------

def _cost_bp(costs, entry, exit_):
    if hasattr(costs, 'spread_pct'):  # PctCostModel (also inherits a zero `spread`)
        spread_pct = costs.spread_pct
        slip_pct = costs.slippage_pct
        commission_pct = costs.commission_pct
        fill_entry = entry * (1 + spread_pct / 2 + slip_pct)
        fill_exit = exit_ * (1 - spread_pct / 2 - slip_pct)
        gross = (fill_exit - fill_entry) / entry * 1e4
        fees = commission_pct * (fill_entry + fill_exit) / entry * 1e4
        return gross - fees
    spread = costs.spread
    slip = costs.slippage
    commission = costs.commission_per_lot_round_turn
    contract = costs.contract_size
    gross = (exit_ - entry - spread - 2 * slip) / entry * 1e4
    fees = commission / (entry * contract) * 1e4
    return gross - fees


def simulate_grid(candles, costs, *, anchor=None, step_pct=1.0, levels=5,
                  tp_pct=1.0, stop_pct=10.0, start=0):
    """Grid Trader: `levels` independent buy ladders `step_pct` apart below the
    anchor price; each filled level sells `tp_pct` higher and re-arms. Per the
    additive property of independent level books the total grid P&L is the sum
    of these single-level trade streams (no netting between levels)."""
    if not candles or levels < 1 or step_pct <= 0 or tp_pct <= 0 or stop_pct <= 0:
        raise ValueError('Invalid grid parameters')
    trades = []
    base = anchor if anchor is not None else candles[start].close
    for level in range(1, levels + 1):
        entry_price = base * (1 - level * step_pct / 100.0)
        target = entry_price * (1 + tp_pct / 100.0)
        stop = entry_price * (1 - stop_pct / 100.0)
        waiting, entry = True, None
        for i in range(start, len(candles)):
            candle = candles[i]
            if waiting:
                if candle.low <= entry_price:
                    fill = min(candle.open, entry_price)   # buy limit fills at the level or better
                    entry = (i, fill)
                    waiting = False
                continue
            entry_index, fill = entry
            exit_price, reason = None, ''
            if candle.open <= stop:
                exit_price, reason = candle.open, 'stop'
            elif candle.low <= stop:
                exit_price, reason = stop, 'stop'
            elif candle.open >= target:
                exit_price, reason = candle.open, 'target'
            elif candle.high >= target:
                exit_price, reason = target, 'target'
            if exit_price is not None:
                trades.append(Trade(side='long', entry_time=candles[entry_index].time,
                                    entry_mid=fill, entry_fill=fill, stop_loss=stop,
                                    take_profit=target, exit_time=candle.time,
                                    exit_mid=exit_price, exit_fill=exit_price,
                                    exit_reason=reason, pnl=_cost_bp(costs, fill, exit_price),
                                    entry_index=entry_index))
                waiting, entry = True, None
    return trades


def simulate_dca(candles, costs, *, every_bars=24, dip_pct=2.0, max_tranches=5,
                 tp_pct=2.0, stop_pct=20.0, start=0):
    """DCA Accumulator: buy the base tranche at `start`, add equal tranches on
    the schedule (`every_bars`) or `dip_pct` dips up to `max_tranches`; close
    the whole stack up `tp_pct` or down `stop_pct` from the average entry.
    Each completed stack emits one Trade (pnl in bp of total notional)."""
    if not candles or every_bars < 1 or max_tranches < 1 or tp_pct <= 0 or stop_pct <= 0:
        raise ValueError('Invalid DCA parameters')
    trades = []
    tranches, last_buy = [], None
    i = start
    while i < len(candles):
        candle = candles[i]
        price = candle.close
        if not tranches:
            tranches.append((i, price))
            last_buy = i
            i += 1
            continue
        avg = sum(p for _, p in tranches) / len(tranches)
        if price >= avg * (1 + tp_pct / 100.0) or price <= avg * (1 - stop_pct / 100.0):
            reason = 'target' if price >= avg * (1 + tp_pct / 100.0) else 'stop'
            entry_index = tranches[0][0]
            trades.append(Trade(side='long', entry_time=candles[entry_index].time,
                                entry_mid=avg, entry_fill=avg,
                                stop_loss=avg * (1 - stop_pct / 100.0),
                                take_profit=avg * (1 + tp_pct / 100.0),
                                exit_time=candle.time, exit_mid=price, exit_fill=price,
                                exit_reason=reason,
                                pnl=_cost_bp(costs, avg, price) * len(tranches),
                                entry_index=entry_index))
            tranches, last_buy = [], None
            i += 1
            continue
        if len(tranches) < max_tranches:
            scheduled = every_bars and i - last_buy >= every_bars
            dipped = price <= tranches[-1][1] * (1 - dip_pct / 100.0)
            if scheduled or dipped:
                tranches.append((i, price))
                last_buy = i
        i += 1
    return trades
