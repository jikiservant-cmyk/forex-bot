"""Frozen-candidate signal tracker.

Purpose: start the live/demo forward-test evidence clock with NO tuning. A
candidate's parameters are frozen in a committed JSON file; this module replays
(or follows live-appended) candles through the exact same engine as the
backtests and logs every signal as it would have appeared live, then compares
realized statistics against the frozen backtest expectation.

Honesty rules enforced here:
- No parameter selection happens in this module. Params come from the frozen
  file only; anything else raises FrozenError.
- The comparison report is labeled as forward-test evidence, not trade advice.
- Expectancy is reported in price pips per trade (0.01-lot positions).

For live use: keep one CSV per pair updated with new candles and re-run the
CLI; the signal log (JSONL) is the growing record of live signals.
"""
import json
from dataclasses import dataclass, field, asdict

from backtest.costs import CostModel
from backtest.engine import run
from backtest.strategies import build_strategy

PIP_SIZES = {
    'eurusd': 0.0001, 'gbpusd': 0.0001, 'audusd': 0.0001, 'nzdusd': 0.0001,
    'usdcad': 0.0001, 'usdchf': 0.0001,
    'usdjpy': 0.01, 'gbpjpy': 0.01, 'audjpy': 0.01, 'eurjpy': 0.01, 'nzdjpy': 0.01,
    'xauusd': 0.1,
}


class FrozenError(Exception):
    pass


@dataclass(frozen=True)
class FrozenCandidate:
    candidate_id: str
    pair: str
    timeframe: str
    family: str
    params: dict
    costs: dict
    provenance: str
    expected: dict = field(default_factory=dict)

    def strategy(self):
        return build_strategy(self.family, dict(self.params))

    def cost_model(self):
        return CostModel(**self.costs).validate()

    def pip(self):
        key = self.pair.lower().replace('/', '')
        if key not in PIP_SIZES:
            raise FrozenError(f'Unknown pair for pip size: {self.pair}')
        return PIP_SIZES[key]


def load_frozen(path, candidate_id=None):
    """Load frozen candidates; optionally a single one by id."""
    with open(path) as handle:
        raw = json.load(handle)
    candidates = []
    for item in raw.get('candidates', []):
        missing = [k for k in ('candidate_id', 'pair', 'timeframe', 'family', 'params', 'costs', 'provenance')
                   if k not in item]
        if missing:
            raise FrozenError(f'Frozen candidate missing keys: {missing}')
        candidates.append(FrozenCandidate(
            candidate_id=item['candidate_id'], pair=item['pair'], timeframe=item['timeframe'],
            family=item['family'], params=dict(item['params']), costs=dict(item['costs']),
            provenance=item['provenance'], expected=dict(item.get('expected', {}))))
    if not candidates:
        raise FrozenError('No candidates in frozen file')
    if candidate_id is not None:
        candidates = [c for c in candidates if c.candidate_id == candidate_id]
        if not candidates:
            raise FrozenError(f'Unknown candidate_id: {candidate_id}')
    return candidates


def track(candles, candidate):
    """Run the frozen candidate on candles and return its trades. No tuning."""
    if not candles:
        raise FrozenError('No candles to track')
    return run(candles, candidate.strategy(), candidate.cost_model())


def trade_records(trades, candidate):
    """One JSONL-able record per trade, expectancy in price pips."""
    pip = candidate.pip()
    records = []
    for trade in trades:
        pips = trade.pnl / (candidate.cost_model().lots * candidate.cost_model().contract_size) / pip
        records.append({
            'candidate_id': candidate.candidate_id,
            'pair': candidate.pair,
            'timeframe': candidate.timeframe,
            'side': trade.side,
            'entry_time': trade.entry_time.isoformat() if trade.entry_time else None,
            'entry_fill': trade.entry_fill,
            'stop_loss': trade.stop_loss,
            'take_profit': trade.take_profit,
            'exit_time': trade.exit_time.isoformat() if trade.exit_time else None,
            'exit_fill': trade.exit_fill,
            'exit_reason': trade.exit_reason,
            'pnl': trade.pnl,
            'pnl_pips': round(pips, 3),
            'r_multiple': round(trade.r_multiple, 3) if trade.r_multiple is not None else None,
            'nights': (trade.exit_time - trade.entry_time).days if trade.exit_time else None,
        })
    return records


def realized_stats(trades, candidate):
    """Realized summary in the same units as the frozen expectation (pips)."""
    pip = candidate.pip()
    scale = candidate.cost_model().lots * candidate.cost_model().contract_size
    pnls = [t.pnl / scale / pip for t in trades]
    wins = [p for p in pnls if p > 0]
    return {
        'trades': len(pnls),
        'win_rate': round(len(wins) / len(pnls), 3) if pnls else 0.0,
        'expectancy_pips': round(sum(pnls) / len(pnls), 3) if pnls else 0.0,
    }


def compare(realized, expected):
    """Forward-vs-backtest comparison table rows (no pass/fail: tracking is evidence)."""
    rows = []
    for key in ('trades', 'win_rate', 'expectancy_pips'):
        rows.append((key, realized.get(key), expected.get(key)))
    return rows


def write_log(records, path):
    with open(path, 'a') as handle:
        for record in records:
            handle.write(json.dumps(record) + '\n')
    return path
