"""Causal indicators. EMA seeding/smoothing matches the live bot's ema_preview
(first close seeds the value; multiplier 2/(period+1)) so backtest signals are
computed the same way. Every series at index i depends only on bars <= i.
"""
from statistics import mean


class IndicatorFactory:
    def __init__(self, candles):
        self._closes = [c.close for c in candles]
        self._candles = candles
        self._ema = {}
        self._atr = {}

    def close(self, i):
        return self._closes[i]

    def candle(self, i):
        return self._candles[i]

    def momentum(self, period):
        """Trailing return close[i]/close[i-period] - 1; None-equivalent 0 before history."""
        if type(period) is not int or period < 1:
            raise ValueError('Invalid momentum period')
        key = ('mom', period)
        if key not in self._ema:
            values = []
            for i in range(len(self._closes)):
                if i < period:
                    values.append(0.0)
                else:
                    base = self._closes[i - period]
                    values.append((self._closes[i] / base - 1.0) if base > 0 else 0.0)
            self._ema[key] = values
        return self._ema[key]

    def adx(self, period):
        """Wilder ADX (trend strength, 0-100). Seeding uses running means for the
        first `period` bars; values are meaningful from ~2*period onward."""
        if type(period) is not int or period < 1:
            raise ValueError('Invalid ADX period')
        key = ('adx', period)
        if key not in self._ema:
            true_ranges, plus_dm, minus_dm = [], [], []
            for i, candle in enumerate(self._candles):
                if i == 0:
                    true_ranges.append(candle.high - candle.low)
                    plus_dm.append(0.0)
                    minus_dm.append(0.0)
                    continue
                previous = self._candles[i - 1]
                up = candle.high - previous.high
                down = previous.low - candle.low
                plus_dm.append(up if up > down and up > 0 else 0.0)
                minus_dm.append(down if down > up and down > 0 else 0.0)
                true_ranges.append(max(candle.high - candle.low, abs(candle.high - previous.close),
                                       abs(candle.low - previous.close)))
            smoothed_tr = smoothed_plus = smoothed_minus = 0.0
            dx_values, adx_values = [], []
            for i in range(len(self._candles)):
                if i < period:
                    smoothed_tr += true_ranges[i]
                    smoothed_plus += plus_dm[i]
                    smoothed_minus += minus_dm[i]
                    dx_values.append(50.0)
                    adx_values.append(50.0)
                    continue
                if i == period:
                    smoothed_tr = max(smoothed_tr, 1e-12)
                smoothed_tr = smoothed_tr - smoothed_tr / period + true_ranges[i]
                smoothed_plus = smoothed_plus - smoothed_plus / period + plus_dm[i]
                smoothed_minus = smoothed_minus - smoothed_minus / period + minus_dm[i]
                di_plus = 100.0 * smoothed_plus / max(smoothed_tr, 1e-12)
                di_minus = 100.0 * smoothed_minus / max(smoothed_tr, 1e-12)
                denominator = di_plus + di_minus
                dx = 100.0 * abs(di_plus - di_minus) / denominator if denominator > 0 else 0.0
                dx_values.append(dx)
                previous_adx = adx_values[-1]
                count = min(i, period)
                adx_values.append((previous_adx * (count - 1) + dx) / count)
            self._ema[key] = adx_values
        return self._ema[key]

    def sma(self, period):
        if type(period) is not int or period < 1:
            raise ValueError('Invalid SMA period')
        key = ('sma', period)
        if key not in self._ema:
            values = []
            window = []
            total = 0.0
            for close in self._closes:
                window.append(close)
                total += close
                if len(window) > period:
                    total -= window.pop(0)
                values.append(total / len(window))
            self._ema[key] = values
        return self._ema[key]

    def rsi(self, period):
        """Simple (SMA-smoothed) RSI in [0, 100]; seeded flat at 50."""
        if type(period) is not int or period < 1:
            raise ValueError('Invalid RSI period')
        key = ('rsi', period)
        if key not in self._ema:
            gains, losses, values = [], [], []
            for index, close in enumerate(self._closes):
                if index == 0:
                    values.append(50.0)
                    continue
                change = close - self._closes[index - 1]
                gains.append(max(0.0, change))
                losses.append(max(0.0, -change))
                gains = gains[-period:]
                losses = losses[-period:]
                average_loss = sum(losses) / len(losses)
                average_gain = sum(gains) / len(gains)
                if average_loss == 0:
                    values.append(100.0 if average_gain > 0 else 50.0)
                else:
                    values.append(100.0 - 100.0 / (1.0 + average_gain / average_loss))
            self._ema[key] = values
        return self._ema[key]

    def rolling_high(self, period):
        """Inclusive rolling maximum of highs; element i covers bars [i-period+1, i]."""
        key = ('high', period)
        if key not in self._atr:
            values = []
            window = []
            for candle in self._candles:
                window.append(candle.high)
                if len(window) > period:
                    window.pop(0)
                values.append(max(window))
            self._atr[key] = values
        return self._atr[key]

    def rolling_low(self, period):
        key = ('low', period)
        if key not in self._atr:
            values = []
            window = []
            for candle in self._candles:
                window.append(candle.low)
                if len(window) > period:
                    window.pop(0)
                values.append(min(window))
            self._atr[key] = values
        return self._atr[key]

    def bollinger(self, period=20, mult=2.0):
        """SMA basis +/- mult * population standard deviation of closes."""
        key = ('bb', period, mult)
        if key not in self._ema:
            basis = self.sma(period)
            upper, lower = [], []
            for i in range(len(self._closes)):
                window = self._closes[max(0, i - period + 1):i + 1]
                average = basis[i]
                variance = sum((value - average) ** 2 for value in window) / len(window)
                deviation = variance ** 0.5
                upper.append(average + mult * deviation)
                lower.append(average - mult * deviation)
            self._ema[key] = (upper, lower)
        return self._ema[key]

    def ema(self, period):
        if type(period) is not int or period < 1:
            raise ValueError('Invalid EMA period')
        if period not in self._ema:
            values = []
            current = None
            multiplier = 2 / (period + 1)
            for close in self._closes:
                current = close if current is None else current + (close - current) * multiplier
                values.append(current)
            self._ema[period] = values
        return self._ema[period]

    def atr(self, period):
        if type(period) is not int or period < 1:
            raise ValueError('Invalid ATR period')
        if period not in self._atr:
            values = []
            true_ranges = []
            previous_close = None
            for candle in self._candles:
                if previous_close is None:
                    true_range = candle.high - candle.low
                else:
                    true_range = max(candle.high - candle.low, abs(candle.high - previous_close),
                                    abs(candle.low - previous_close))
                true_ranges.append(true_range)
                values.append(mean(true_ranges[-period:]))
                previous_close = candle.close
            self._atr[period] = values
        return self._atr[period]

    def macd(self, fast=12, slow=26, signal=9):
        """MACD line and signal line (Appel): EMA(fast)-EMA(slow), signal = EMA(signal) of the line."""
        key = ('macd', fast, slow, signal)
        if key in self._ema:
            return self._ema[key]
        if fast >= slow or signal < 2:
            raise ValueError('MACD needs fast < slow and signal >= 2')
        fast_line, slow_line = self.ema(fast), self.ema(slow)
        n = len(self._candles)
        macd_line = [fast_line[i] - slow_line[i] for i in range(n)]
        signal_line = [0.0] * n
        alpha = 2.0 / (signal + 1)
        for i in range(n):
            signal_line[i] = macd_line[i] if i == 0 else signal_line[i - 1] + alpha * (macd_line[i] - signal_line[i - 1])
        self._ema[key] = (macd_line, signal_line)
        return macd_line, signal_line

    def supertrend(self, period=10, mult=3.0):
        """SuperTrend direction (+1/-1) and active line value (published formula).

        Bands = (High+Low)/2 +- mult * ATR(period) with the standard ratchet;
        direction flips when close crosses the opposite band; the active band is
        the trailing stop line. Uses the engine's rolling-mean ATR (platforms
        typically use Wilder smoothing - flips differ negligibly).
        """
        key = ('supertrend', period, mult)
        if key in self._ema:
            return self._ema[key]
        if period < 2 or mult <= 0:
            raise ValueError('Supertrend needs period >= 2 and mult > 0')
        atr = self.atr(period)
        n = len(self._candles)
        final_up = [0.0] * n
        final_dn = [0.0] * n
        direction = [1] * n
        line = [0.0] * n
        for i in range(n):
            bar = self._candles[i]
            hl2 = (bar.high + bar.low) / 2.0
            basic_up = hl2 + mult * atr[i]
            basic_dn = hl2 - mult * atr[i]
            if i == 0:
                final_up[i], final_dn[i] = basic_up, basic_dn
            else:
                prev_close = self._candles[i - 1].close
                final_up[i] = basic_up if (basic_up < final_up[i - 1] or prev_close > final_up[i - 1]) else final_up[i - 1]
                final_dn[i] = basic_dn if (basic_dn > final_dn[i - 1] or prev_close < final_dn[i - 1]) else final_dn[i - 1]
            if bar.close > final_up[i]:
                direction[i] = 1
            elif bar.close < final_dn[i]:
                direction[i] = -1
            else:
                direction[i] = direction[i - 1] if i else 1
            line[i] = final_dn[i] if direction[i] == 1 else final_up[i]
        self._ema[key] = (direction, line)
        return direction, line
