"""Frozen-candidate validation: run ONE fixed parameter set over a date range
with no parameter selection of any kind, then judge it with the same strict
gate (bootstrap CI, Monte Carlo, minimum trade count). This is the honest test
for a candidate chosen elsewhere: nothing is tuned here.

Usage:
  python -m backtest.validate --csv data.csv --params frozen.json \
      --from 2015-01-01 --to 2024-01-01 --out report.md [--spread ...] [--min-trades 30]
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from backtest.candles import load_csv
from backtest.costs import CostModel
from backtest.engine import run
from backtest.stats import summarize, bootstrap_expectancy_ci, monte_carlo, verdict
from backtest.strategies import strategy_for_params


def _day(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def validate(candles, meta, costs, params, *, collect_from, collect_to, seed=7,
             min_trades=30, initial_capital=10000.0):
    trades = run(candles, strategy_for_params(params), costs,
                 collect_from=collect_from, collect_to=collect_to)
    stats = summarize(trades, initial_capital=initial_capital)
    ci = bootstrap_expectancy_ci(trades, resamples=2000, seed=seed)
    mc = monte_carlo(trades, runs=2000, seed=seed, initial_capital=initial_capital)
    final = verdict(trades, ci, mc, min_trades=min_trades)
    return {'params': params, 'meta': meta, 'costs': costs, 'stats': stats,
            'ci': ci, 'mc': mc, 'verdict': final, 'trades': trades}


def render(result, period_text):
    lines = []
    add = lines.append
    add('# Frozen-candidate validation (simulation only)')
    add('')
    add('**Not financial advice. This run performs NO parameter selection: the**')
    add('**candidate was frozen before this data was touched.**')
    add('')
    add(f"- Candidate: `{json.dumps(result['params'], sort_keys=True)}`")
    add(f"- Period: {period_text}")
    add(f"- Data: {result['meta'].get('rows')} candles, {result['meta'].get('start')} to {result['meta'].get('end')} "
        f"(source: {result['meta'].get('source', '?')})")
    costs = result['costs']
    add(f"- Cost assumptions: spread {costs.spread}, slippage {costs.slippage}, "
        f"commission {costs.commission_per_lot_round_turn}/lot RT, lots {costs.lots}")
    add('')
    stats = result['stats']
    add('## Results')
    if stats.get('trades'):
        for key in ('trades', 'wins', 'losses', 'win_rate', 'expectancy', 'expectancy_r', 'profit_factor',
                    'avg_win', 'avg_loss', 'total_pnl', 'max_drawdown', 'sharpe_trade_approx', 'best', 'worst'):
            value = stats.get(key)
            if isinstance(value, float):
                add(f'- {key}: {value:.6g}')
            elif value is not None:
                add(f'- {key}: {value}')
    else:
        add('- No trades generated.')
    ci = result['ci']
    add(f"- bootstrap 95% CI for expectancy: [{ci[0]:.6g}, {ci[1]:.6g}]" if ci else '- CI: unavailable')
    mc = result['mc']
    if mc.get('runs'):
        add(f"- Monte Carlo terminal PnL p5/p50/p95: {mc['terminal_pnl_p5']:.6g} / {mc['terminal_pnl_p50']:.6g} / {mc['terminal_pnl_p95']:.6g}")
        add(f"- Monte Carlo P(total PnL < 0): {mc['prob_terminal_negative']:.3f}")
    add('')
    final = result['verdict']
    add('## Verdict')
    add(f"**{'PASS' if final['pass'] else 'FAIL'}** — {final['trades']} trades, expectancy {final['expectancy']:.6g}.")
    for reason in final['reasons']:
        add(f'- {reason}')
    add('')
    add('## Standing caveats')
    add('- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.')
    add('- Data is a third-party export, unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.')
    add('- A PASS here is evidence about one frozen rule on one historical block, not a promise; live demo forward-testing is still required before any real-money use.')
    add('')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Frozen-candidate validation with no parameter selection (simulation only)')
    parser.add_argument('--csv', required=True)
    parser.add_argument('--params', required=True, help='JSON file with the frozen parameter set')
    parser.add_argument('--from', dest='start', required=True)
    parser.add_argument('--to', dest='end', required=True)
    parser.add_argument('--out', help='markdown report path')
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--min-trades', type=int, default=30)
    parser.add_argument('--spread', type=float, default=0.00008)
    parser.add_argument('--slippage', type=float, default=0.00002)
    parser.add_argument('--commission', type=float, default=7.0)
    args = parser.parse_args(argv)
    params = json.loads(Path(args.params).read_text())
    costs = CostModel(spread=args.spread, slippage=args.slippage,
                      commission_per_lot_round_turn=args.commission).validate()
    candles, meta = load_csv(args.csv)
    meta['source'] = f'csv:{args.csv}'
    result = validate(candles, meta, costs, params, collect_from=_day(args.start),
                      collect_to=_day(args.end), seed=args.seed, min_trades=args.min_trades)
    period = f"{args.start} to {args.end}"
    report = render(result, period)
    if args.out:
        Path(args.out).write_text(report, encoding='utf-8')
    else:
        print(report)
    final = result['verdict']
    print(f"VALIDATION: {'PASS' if final['pass'] else 'FAIL'} "
          f"({final['trades']} trades, expectancy {final['expectancy']:.6g}, "
          f"CI {result['ci']})", file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
