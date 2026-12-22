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
