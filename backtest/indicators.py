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
