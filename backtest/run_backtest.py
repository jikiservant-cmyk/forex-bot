"""Backtest CLI: run the walk-forward + out-of-sample + bootstrap + Monte Carlo
pipeline over a CSV file (or the signed Exness source) and write a report.

Examples:
  python -m backtest.run_backtest --csv data/eurusd_m15.csv --config backtest/config.example.json --out report.md
  python -m backtest.run_backtest --exness --instrument EURUSD --timeframe M15 --start 2024-01-01 --end 2025-01-01 ...
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from backtest.candles import load_csv, DataError
from backtest.costs import CostModel
from backtest.engine import run, EngineError
from backtest.report import render_markdown, to_jsonable
from backtest.stats import summarize, bootstrap_expectancy_ci, monte_carlo, verdict
from backtest.strategies import default_grid, baseline_grid, strategy_for_params
from backtest.walkforward import walk_forward


def _parse_day(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def build_result(candles, meta, costs, config):
    grid = default_grid() if config.get('grid', 'default') == 'default' else baseline_grid()
    wf = walk_forward(candles, grid, costs,
                      n_splits=int(config.get('walk_forward', {}).get('n_splits', 4)),
                      min_train_trades=int(config.get('walk_forward', {}).get('min_train_trades', 8)))
    oos = wf.pop('oos_trades')
    stats = summarize(oos, initial_capital=float(config.get('initial_capital', 10000.0)))
    ci = bootstrap_expectancy_ci(oos,
                                 resamples=int(config.get('bootstrap', {}).get('resamples', 2000)),
                                 alpha=float(config.get('bootstrap', {}).get('alpha', 0.05)),
                                 seed=int(config.get('seed', 0)))
    mc = monte_carlo(oos, runs=int(config.get('monte_carlo', {}).get('runs', 2000)),
                     seed=int(config.get('seed', 0)),
                     initial_capital=float(config.get('initial_capital', 10000.0)))
    final = verdict(oos, ci, mc,
                    min_trades=int(config.get('walk_forward', {}).get('min_oos_trades', 30)))
    return {'instrument': config.get('instrument', '?'), 'timeframe': config.get('timeframe', '?'),
            'data': meta, 'costs': config.get('costs', {}), 'walk_forward': wf,
            'oos_stats': stats, 'bootstrap_ci': ci, 'monte_carlo': mc,
            'verdict': final, 'oos_trades': oos}


def main(argv=None):
    parser = argparse.ArgumentParser(description='PipLab real-candle backtest harness (simulation only)')
    parser.add_argument('--csv', help='candle CSV (time,open,high,low,close)')
    parser.add_argument('--exness', action='store_true', help='pull candles via the signed Exness API (untested)')
    parser.add_argument('--config', help='JSON config with costs and pipeline settings')
    parser.add_argument('--instrument', default='EURUSD')
    parser.add_argument('--timeframe', default='M15')
    parser.add_argument('--start', help='YYYY-MM-DD for the Exness source')
    parser.add_argument('--end', help='YYYY-MM-DD for the Exness source')
    parser.add_argument('--out', help='write the markdown report here')
    parser.add_argument('--json', help='write the machine-readable result here')
    args = parser.parse_args(argv)
    config = json.loads(Path(args.config).read_text()) if args.config else {}
    config.setdefault('costs', {})
    config.setdefault('instrument', args.instrument)
    config.setdefault('timeframe', args.timeframe)
    costs = CostModel(**{k: v for k, v in config['costs'].items() if k in CostModel.__dataclass_fields__}).validate()
    if args.exness:
        if not (args.start and args.end):
            parser.error('--exness requires --start and --end')
        creds = config.get('exness', {})
        from backtest.exness_source import ExnessCandleSource
        source = ExnessCandleSource(creds['gateway'], creds['account_id'], creds['api_key'], creds['private_key'])
        candles = source.fetch(args.instrument, args.timeframe, _parse_day(args.start), _parse_day(args.end))
        meta = {'source': f"exness:{creds['account_id']} (UNTESTED pull)", 'rows': len(candles),
                'start': candles[0].time.isoformat(), 'end': candles[-1].time.isoformat(),
                'interval_seconds': None, 'gap_bars': None}
    elif args.csv:
        candles, meta = load_csv(args.csv)
        meta['source'] = f'csv:{args.csv}'
    else:
        parser.error('provide --csv or --exness')
        return 2
    try:
        result = build_result(candles, meta, costs, config)
    except (EngineError, DataError, ValueError) as error:
        print(f'backtest failed: {error}', file=sys.stderr)
        return 1
    report = render_markdown(result)
    if args.out:
        Path(args.out).write_text(report, encoding='utf-8')
    else:
        print(report)
    if args.json:
        Path(args.json).write_text(json.dumps(to_jsonable(result), indent=2, default=str), encoding='utf-8')
    final = result['verdict']
    print(f"VERDICT: {'PASS' if final['pass'] else 'FAIL'} "
          f"({final['trades']} OOS trades, expectancy {final['expectancy']:.6g})",
          file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
