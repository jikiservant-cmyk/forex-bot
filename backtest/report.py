"""Backtest report rendering. Every report repeats the assumptions and the
non-advice disclaimer; a passing verdict is evidence about a simulation, never
a promise of future profit.
"""
import json
from dataclasses import asdict, is_dataclass


def _trade_dict(trade):
    data = asdict(trade) if is_dataclass(trade) else dict(trade)
    data['entry_time'] = trade.entry_time.isoformat()
    data['exit_time'] = trade.exit_time.isoformat() if trade.exit_time else None
    data['r_multiple'] = trade.r_multiple
    return data


def to_jsonable(result):
    out = dict(result)
    out['oos_trades'] = [_trade_dict(t) for t in result.get('oos_trades', [])]
    return out


def render_markdown(result):
    lines = []
    add = lines.append
    add('# Backtest report — PipLab research harness')
    add('')
    add('**Simulation only. Past performance does not predict future results. Not financial advice.**')
    add('This harness measures signal behavior under stated assumptions; it cannot guarantee profit.')
    add('')
    data = result.get('data', {})
    add('## Data')
    add(f"- Source: `{data.get('source', 'unknown')}`")
    add(f"- Instrument/timeframe: {result.get('instrument', '?')} / {result.get('timeframe', '?')}")
    add(f"- Rows: {data.get('rows', '?')} from {data.get('start', '?')} to {data.get('end', '?')}")
    add(f"- Inferred bar interval: {data.get('interval_seconds', '?')}s; gap bars: {data.get('gap_bars', '?')}")
    add('')
    add('## Cost assumptions (verify against your broker account before trusting any result)')
    costs = result.get('costs', {})
    for key in ('spread', 'slippage', 'commission_per_lot_round_turn', 'swap_long_per_night',
                'swap_short_per_night', 'contract_size', 'lots', 'digits'):
        add(f'- {key}: {costs.get(key)}')
    add('')
    add('## Execution model')
    add('- Decisions on closed-bar close; fills at next bar open (mid ± half spread ± slippage).')
    add('- Stop-loss/take-profit checked intrabar; if both are touched in one bar the STOP fills (worst case).')
    add('- Gaps through a protective level fill at the open (adverse for stops).')
    add('')
    wf = result.get('walk_forward', {})
    add(f"## Walk-forward ({wf.get('n_splits', '?')} windows, parameters chosen in-sample only)")
    add('')
    add('| window | train start | test start | params | train metric | test metric | n_train | n_test |')
    add('|---|---|---|---|---|---|---|---|')
    for w in wf.get('windows', []):
        params = json.dumps(w.get('params'), sort_keys=True) if w.get('params') else '—'
        train_metric = f"{w['train_metric']:.6g}" if w.get('train_metric') is not None else '—'
        test_metric = f"{w['test_metric']:.6g}" if w.get('test_metric') is not None else '—'
        add(f"| {w['window']} | {w.get('train_start', '—')} | {w.get('test_start', '—')} | "
            f"`{params}` | {train_metric} | {test_metric} | {w.get('n_train', 0)} | {w.get('n_test', 0)} |")
    add('')
    stats = result.get('oos_stats', {})
    add('## Out-of-sample aggregate (all test windows pooled)')
    if stats.get('trades'):
        for key in ('trades', 'wins', 'losses', 'win_rate', 'expectancy', 'expectancy_r', 'median_pnl',
                    'profit_factor', 'avg_win', 'avg_loss', 'total_pnl', 'max_drawdown',
                    'max_drawdown_pct', 'sharpe_trade_approx', 'best', 'worst'):
            value = stats.get(key)
            if isinstance(value, float):
                add(f'- {key}: {value:.6g}')
            elif value is not None:
                add(f'- {key}: {value}')
    else:
        add('- No out-of-sample trades were generated.')
    add('')
    ci = result.get('bootstrap_ci')
    add('## Bootstrap confidence interval for expectancy (trade resampling)')
    add(f'- 95% CI: [{ci[0]:.6g}, {ci[1]:.6g}]' if ci else '- unavailable (too few trades)')
    add('')
    mc = result.get('monte_carlo', {})
    add('## Monte Carlo (reshuffled trade sequences)')
    if mc.get('runs'):
        add(f"- terminal PnL percentiles p5/p50/p95: {mc['terminal_pnl_p5']:.6g} / "
            f"{mc['terminal_pnl_p50']:.6g} / {mc['terminal_pnl_p95']:.6g}")
        add(f"- max drawdown p50/p95: {mc['max_drawdown_p50']:.6g} / {mc['max_drawdown_p95']:.6g}")
        add(f"- P(terminal PnL < 0): {mc['prob_terminal_negative']:.3f}")
    else:
        add('- unavailable (no trades)')
    add('')
    final = result.get('verdict', {})
    add('## Verdict')
    add(f"**{'PASS' if final.get('pass') else 'FAIL'}** — "
        f"{final.get('trades', 0)} OOS trades, expectancy {final.get('expectancy', 0):.6g} per trade.")
    for reason in final.get('reasons', []):
        add(f'- {reason}')
    add('')
    add('## Standing caveats')
    add('- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.')
    add('- Candle data is third-party or exported; it is unverified against Exness and may differ from tradable prices.')
    add('- Backtests cannot model requotes, execution latency, changing spreads, news gaps, liquidity, or outages.')
    add('- Walk-forward reduces but does not eliminate overfitting; a PASS still requires live demo forward-testing.')
    add('- The live bot trades one armed direction at 0.01 lots with one attempt per day; this measures signal quality, not the live product.')
    add('')
    return '\n'.join(lines)
