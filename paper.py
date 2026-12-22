"""Paper replay engine using explicitly supplied candles, never seeded market data."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Candle:
    time: str
    open: float
    high: float
    low: float
    close: float


def empty_dashboard():
    """No market data or balances are invented for a new workspace."""
    return {'available': False, 'status': 'no_data', 'history': [], 'trades': []}


class PaperReplay:
    WARMUP = 24
    HALF_SPREAD = 0.00006
    SLIPPAGE = 0.00002
    STOP = 0.0013
    TARGET = 0.0026

    def __init__(self, candles, starting_balance):
        # No HTTP endpoint currently supplies market data to this engine.
        # Callers must explicitly provide a sufficiently long data set and
        # starting balance; neither is derived from a broker account.
        if not isinstance(candles, list) or len(candles) <= self.WARMUP or not all(isinstance(c, Candle) for c in candles):
            raise ValueError('Provide closed candles for replay')
        if type(starting_balance) not in (int, float) or not 0 < starting_balance < 1e15:
            raise ValueError('Provide a valid starting balance')
        self.candles = list(candles)
        self.START = float(starting_balance)
        self.risk_pct = 0.5
        self.daily_limit = 2.0
        self.reset()

    def reset(self):
        self.index = -1
        self.balance = self.START
        self.equity = self.START
        self.peak = self.START
        self.max_drawdown = 0.0
        self.day = None
        self.day_start = self.START
        self.position = None
        self.trades = []
        self.history = []
        self.fast = self.slow = None
        self.signal = 0
        self.running = False
        self.halted = False
        self.halt_reason = ''
        for _ in range(self.WARMUP):
            self.step()

    @property
    def finished(self):
        return self.index == len(self.candles) - 1

    def fill(self, mid, direction):
        return mid + direction * (self.HALF_SPREAD + self.SLIPPAGE)

    def close(self, mid, candle, reason):
        p = self.position
        exit_price = self.fill(mid, -p['side'])
        pnl = (exit_price - p['entry']) * p['side'] * p['units']
        self.balance += pnl
        self.trades.append({**p, 'exit': exit_price, 'pnl': pnl, 'closed': candle.time, 'reason': reason})
        self.position = None

    def step(self):
        if self.halted or self.finished:
            return False
        self.index += 1
        candle = self.candles[self.index]
        day = candle.time[:10]
        if day != self.day:
            self.day, self.day_start = day, self.equity
        if self.position and self.signal and self.signal != self.position['side']:
            self.close(candle.open, candle, 'Trend flip')
        if self.signal and not self.position and self.index >= self.WARMUP and not self.finished:
            entry = self.fill(candle.open, self.signal)
            stop_cost = self.STOP + 2 * (self.HALF_SPREAD + self.SLIPPAGE)
            units = min(int(max(0, self.balance) * self.risk_pct / 100 / stop_cost),
                        int(max(0, self.balance) * 10 / entry))
            if units:
                self.position = {'side': self.signal, 'entry': entry, 'units': units, 'opened': candle.time,
                                 'stop': candle.open - self.signal * self.STOP,
                                 'target': candle.open + self.signal * self.TARGET}
        p = self.position
        if p:
            long = p['side'] == 1
            stop_hit = candle.low <= p['stop'] if long else candle.high >= p['stop']
            target_hit = candle.high >= p['target'] if long else candle.low <= p['target']
            if stop_hit:  # Conservative if both levels occur within a candle.
                self.close(min(candle.open, p['stop']) if long else max(candle.open, p['stop']), candle, 'Stop loss')
            elif target_hit:
                self.close(p['target'], candle, 'Take profit')
        if self.finished and self.position:
            self.close(candle.close, candle, 'End of replay')
        self.equity = self.balance
        if self.position:
            p = self.position
            self.equity += (self.fill(candle.close, -p['side']) - p['entry']) * p['side'] * p['units']
        if not self.finished and self.equity <= self.day_start * (1 - self.daily_limit / 100):
            if self.position:
                self.close(candle.close, candle, 'Daily loss limit')
            self.equity = self.balance
            self.halt('Daily loss limit reached')
        self.fast = candle.close if self.fast is None else self.fast + (candle.close - self.fast) * 2 / 9
        self.slow = candle.close if self.slow is None else self.slow + (candle.close - self.slow) * 2 / 22
        self.signal = (self.fast > self.slow) - (self.fast < self.slow)
        self.peak = max(self.peak, self.equity)
        self.max_drawdown = max(self.max_drawdown, (1 - self.equity / self.peak) * 100)
        self.history.append({'time': candle.time, 'equity': self.equity, 'price': candle.close})
        if self.finished:
            self.running = False
        return True

    def halt(self, reason):
        self.running = False
        self.halted = True
        self.halt_reason = reason

    def kill(self):
        if self.position:
            candle = self.candles[self.index]
            self.close(candle.close, candle, 'Emergency stop')
            self.equity = self.balance
            self.history[-1]['equity'] = self.equity
        self.halt('Emergency stop activated')

    def snapshot(self):
        return {'start': self.START, 'equity': self.equity, 'balance': self.balance,
                'max_drawdown': self.max_drawdown, 'daily_pnl': self.equity - self.day_start,
                'risk_pct': self.risk_pct, 'daily_limit': self.daily_limit, 'daily_budget': self.day_start * self.daily_limit / 100,
                'position': self.position, 'trades': self.trades[::-1], 'history': self.history,
                'index': self.index + 1, 'total': len(self.candles), 'signal': self.signal,
                'status': 'halted' if self.halted else 'complete' if self.finished else 'running' if self.running else 'paused',
                'halt_reason': self.halt_reason}
