"""Event-driven backtest engine with next-open fills and pessimistic intrabar
protective exits.

Execution semantics (kept honest and conservative):
- Decisions are made on the CLOSE of bar i and fill at the OPEN of bar i+1.
- Candle prices are MID; buys fill at ask (mid + half spread + slippage) and
  sells at bid (mid - half spread - slippage), so a flat round trip costs
  spread + 2x slippage before commission and swap.
- Stop-loss/take-profit are checked intrabar against the MID range. If a bar
  touches both, the STOP is assumed to fill first (worst case). Gaps through a
  protective level fill at the open, which is worse than the level.
- A trade open at the end of data is closed at the final bar close.
"""
from dataclasses import dataclass, field
from datetime import datetime

from backtest.costs import CostModel


class EngineError(Exception):
    pass


@dataclass
class Decision:
    kind: str            # 'enter_long' | 'enter_short' | 'exit'
    stop_loss: float = 0.0
    take_profit: float = 0.0


@dataclass
class Trade:
    side: str
    entry_time: datetime
    entry_mid: float
    entry_fill: float
    stop_loss: float
    take_profit: float
    exit_time: datetime = None
    exit_mid: float = 0.0
    exit_fill: float = 0.0
    exit_reason: str = ''
    pnl: float = 0.0
    costs: dict = field(default_factory=dict)
    entry_index: int = -1

    @property
    def r_multiple(self):
        risk = abs(self.entry_mid - self.stop_loss) * self._lots * self._contract
        return self.pnl / risk if risk > 0 else None

    _lots: float = 0.0
    _contract: float = 0.0


def _validate_decision(decision, position):
    if decision.kind == 'exit':
        return position is not None
    if decision.kind in ('enter_long', 'enter_short'):
        return position is None
    return False


def _intrabar_exit(position, bar):
    """Return (fill_level_mid, reason) for a protective exit in this bar, or None.

    Worst-case ordering: when both the stop and the target are touched, the
    stop fills. Gaps fill at the open, which is adverse for stops and capped at
    the target for targets.
    """
    long = position.side == 'long'
    stop, target = position.stop_loss, position.take_profit
    if long:
        stop_hit = bar.low <= stop
        target_hit = bar.high >= target
        if stop_hit:
            return (min(stop, bar.open), 'stop')
        if target_hit:
            return (min(target, bar.open), 'target')
    else:
        stop_hit = bar.high >= stop
        target_hit = bar.low <= target
        if stop_hit:
            return (max(stop, bar.open), 'stop')
        if target_hit:
            return (max(target, bar.open), 'target')
    return None


def run(candles, strategy, costs, *, collect_from=None, collect_to=None):
    """Run `strategy` over `candles` (a list of Candle) and return trades.

    collect_from/collect_to bound the trade ENTRY times that are collected;
    warmup trades from a history prefix are simulated but not collected, which
    lets walk-forward test windows see indicator history without look-ahead.
    """
    if not isinstance(costs, CostModel):
        raise EngineError('Invalid cost model')
    costs.validate()
    n = len(candles)
    warmup = max(1, strategy.warmup())
    if n < warmup + 3:
        raise EngineError('Not enough candles to backtest')
    indicator = strategy.indicators(candles)
    trades = []
    position = None
    pending = None

    def close_position(level_mid, bar_time, reason):
        nonlocal position
        side = position.side
        fill = costs.sell_fill(level_mid) if side == 'long' else costs.buy_fill(level_mid)
        nights = max(0, (bar_time.date() - position.entry_time.date()).days)
        swap = costs.swap(side, nights, entry_time=position.entry_time)
        commission = costs.commission()
        if side == 'long':
            mids_pnl = costs.money(level_mid - position.entry_mid)
            fill_pnl = costs.money(fill - position.entry_fill)
        else:
            mids_pnl = costs.money(position.entry_mid - level_mid)
            fill_pnl = costs.money(position.entry_fill - fill)
        spread_cost = mids_pnl - fill_pnl  # positive: lost to spread and slippage
        pnl = fill_pnl - commission + swap
        trade = Trade(side=side, entry_time=position.entry_time, entry_mid=position.entry_mid,
                      entry_fill=position.entry_fill, stop_loss=position.stop_loss,
                      take_profit=position.take_profit, exit_time=bar_time, exit_mid=level_mid,
                      exit_fill=fill, exit_reason=reason, pnl=round(pnl, 10),
                      costs={'spread_and_slippage': round(spread_cost, 10),
                             'commission': commission, 'swap': swap},
                      entry_index=position.entry_index,
                      _lots=costs.lots, _contract=costs.contract_size)
        trades.append(trade)
        position = None

    for b in range(warmup, n):
        bar = candles[b]
        # 1. Execute the pending decision from the previous bar's close at this open.
        if pending is not None:
            if pending.kind == 'exit' and position is not None:
                close_position(bar.open, bar.time, 'signal')
            elif pending.kind in ('enter_long', 'enter_short') and position is None:
                side = 'long' if pending.kind == 'enter_long' else 'short'
                fill = costs.buy_fill(bar.open) if side == 'long' else costs.sell_fill(bar.open)
                if not (side == 'long' and pending.stop_loss < bar.open < pending.take_profit
                        or side == 'short' and pending.take_profit < bar.open < pending.stop_loss):
                    pending = None
                    continue  # entry no longer valid at the fill price; skip
                position = Trade(side=side, entry_time=bar.time, entry_mid=bar.open,
                                 entry_fill=fill, stop_loss=pending.stop_loss,
                                 take_profit=pending.take_profit, entry_index=b,
                                 _lots=costs.lots, _contract=costs.contract_size)
            pending = None
        # 2. Protective exits run intrabar on this bar, including the entry bar.
        if position is not None:
            exit_point = _intrabar_exit(position, bar)
            if exit_point is not None:
                close_position(exit_point[0], bar.time, exit_point[1])
        # 3. Strategy decides at this bar's close; it fills at the NEXT open.
        if pending is None:
            decision = strategy.decide(b, indicator, position)
            if decision is not None and _validate_decision(decision, position):
                pending = decision
    if position is not None:
        last = candles[-1]
        close_position(last.close, last.time, 'end_of_data')
    collected = [t for t in trades
                 if (collect_from is None or t.entry_time >= collect_from)
                 and (collect_to is None or t.entry_time < collect_to)]
    return collected
