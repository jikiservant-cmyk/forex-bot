"""Candidate strategy hunting with research hygiene.

Develops candidates on a RESEARCH period only and keeps a sealed HOLDOUT period
that is run exactly once for the final verdict. Every candidate tried is
reported — successes and failures alike — because picking the lucky one out of
many silently inflates false positives. A research PASS is still only a
candidate; the sealed holdout is the honest test, and live demo forward-testing
is required after that.

Usage:
  python -m backtest.hunt --csv candles.csv --holdout-from 2025-07-01 \
      --out backtest/reports/HUNT.md [--timeframes M15,H1] [--final]
"""
import argparse
import sys
from datetime import datetime, timezone

from backtest.candles import load_csv, resample
from backtest.costs import CostModel
from backtest.engine import run
from backtest.stats import summarize, bootstrap_expectancy_ci, monte_carlo, verdict
from backtest.strategies import research_grid, strategy_for_params
from backtest.walkforward import walk_forward

FAMILIES = ('donchian', 'pullback', 'squeeze')


def _day(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def _evaluate(trades, seed, min_trades, initial_capital):
    stats = summarize(trades, initial_capital=initial_capital)
    ci = bootstrap_expectancy_ci(trades, resamples=500, seed=seed)
    mc = monte_carlo(trades, runs=500, seed=seed, initial_capital=initial_capital)
    final = verdict(trades, ci, mc, min_trades=min_trades)
    return {'stats': stats, 'ci': ci, 'mc': mc, 'verdict': final}


def hunt(candles, meta, costs, *, holdout_from, timeframes=('M15',), families=FAMILIES,
         seed=7, min_oos_trades=30, initial_capital=10000.0, do_final=True):
    research = [c for c in candles if c.time < holdout_from]
    holdout = [c for c in candles if c.time >= holdout_from]
    if len(research) < 2000 or len(holdout) < 500:
        raise ValueError('Research/holdout split is too small')
    results = []
    candidates_tested = 0
    base_minutes = int((candles[1].time - candles[0].time).total_seconds() // 60)
    for timeframe in timeframes:
        minutes = {'M15': 15, 'H1': 60, 'H4': 240}[timeframe]
        series = resample(candles, minutes) if minutes != base_minutes else candles
        research_series = [c for c in series if c.time < holdout_from]
        for family in families:
            grid = research_grid(family)
            candidates_tested += len(grid)
            wf = walk_forward(research_series, grid, costs, n_splits=3, min_train_trades=6)
            oos = wf.pop('oos_trades')
            evaluation = _evaluate(oos, seed, min_oos_trades, initial_capital)
            best_window = max((w for w in wf['windows'] if w['params'] is not None and w['test_metric'] is not None),
                              key=lambda w: w['test_metric'], default=None)
            results.append({'family': family, 'timeframe': timeframe, 'grid_points': len(grid),
                            'research': evaluation, 'oos_trades': len(oos),
                            'best_params': best_window['params'] if best_window else None,
                            'windows': len(wf['windows'])})
    final_sections = []
    if do_final:
        for result in results:
            if not result['research']['verdict']['pass'] or result['best_params'] is None:
                continue
            minutes = {'M15': 15, 'H1': 60, 'H4': 240}[result['timeframe']]
            series = resample(candles, minutes) if minutes != base_minutes else candles
            trades = run(series, strategy_for_params(result['best_params']), costs,
                         collect_from=holdout_from, collect_to=None)
            evaluation = _evaluate(trades, seed + 1, min_oos_trades, initial_capital)
            final_sections.append({'family': result['family'], 'timeframe': result['timeframe'],
                                   'params': result['best_params'], 'holdout': evaluation,
                                   'trades': len(trades)})
    return {'meta': meta, 'holdout_from': holdout_from.isoformat(), 'results': results,
            'final_sections': final_sections, 'candidates_tested': candidates_tested,
            'timeframes': list(timeframes), 'families': list(families), 'seed': seed}


def render(hunt_result):
    lines = []
    add = lines.append
    add('# Strategy hunt — research log (simulation only)')
    add('')
    add('**Not financial advice. Candidates were selected over many tested variants;**')
    add('**selection inflates false positives. Only the sealed holdout and later live demo**')
    add('**forward-testing carry real evidential weight.**')
    add('')
    add(f"- Data: {hunt_result['meta'].get('rows')} base candles, {hunt_result['meta'].get('start')} to {hunt_result['meta'].get('end')}")
    add(f"- Research period: start to {hunt_result['holdout_from']}; SEALED holdout: {hunt_result['holdout_from']} to end")
    add(f"- Families: {', '.join(hunt_result['families'])}; timeframes: {', '.join(hunt_result['timeframes'])}")
    add(f"- Candidate grid points tested: **{hunt_result['candidates_tested']}** (walk-forward, 3 splits, in-sample selection only)")
    add(f"- Seed: {hunt_result['seed']} (fully reproducible)")
    add('')
    add('## Research-period results (every candidate family tried is listed)')
    add('')
    add('| family | TF | grid points | OOS trades | win rate | expectancy | CI 95% | MC P(loss) | research gate | best params |')
    add('|---|---|---|---|---|---|---|---|---|---|')
    for result in hunt_result['results']:
        stats = result['research']['stats']
        ci = result['research']['ci']
        mc = result['research']['mc']
        gate = 'PASS' if result['research']['verdict']['pass'] else 'FAIL'
        ci_text = f"[{ci[0]:.4g}, {ci[1]:.4g}]" if ci else '—'
        add(f"| {result['family']} | {result['timeframe']} | {result['grid_points']} | "
            f"{stats.get('trades', 0)} | {stats.get('win_rate', 0):.3f} | {stats.get('expectancy', 0):.4g} | "
            f"{ci_text} | {mc.get('prob_terminal_negative', 0):.2f} | {gate} | `{result['best_params']}` |")
    add('')
    add('## Sealed holdout — run ONCE per research-passing candidate (final verdict)')
    if not hunt_result['final_sections']:
        add('')
        add('No candidate passed the research gate; the sealed holdout stays unopened.')
        add('**FINAL VERDICT: no tradable candidate found in this hunt.**')
    for section in hunt_result['final_sections']:
        evaluation = section['holdout']
        stats = evaluation['stats']
        ci = evaluation['ci']
        final = evaluation['verdict']
        add('')
        add(f"### {section['family']} / {section['timeframe']} — `{section['params']}`")
        add(f"- trades: {section['trades']}, win rate {stats.get('win_rate', 0):.3f}, "
            f"expectancy {stats.get('expectancy', 0):.4g}, PF {stats.get('profit_factor')}")
        add(f"- bootstrap 95% CI: [{ci[0]:.4g}, {ci[1]:.4g}]" if ci else '- CI: unavailable')
        add(f"- Monte Carlo P(loss): {evaluation['mc'].get('prob_terminal_negative', 0):.2f}")
        add(f"- **FINAL VERDICT: {'PASS' if final['pass'] else 'FAIL'}**")
        for reason in final['reasons']:
            add(f'  - {reason}')
    add('')
    add('## Standing caveats')
    add('- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.')
    add('- Data is third-party (Dukascopy export), unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.')
    add('- Candidates were chosen over many tested variants (see the grid-point count); expect some to look good by luck.')
    add('- Even a holdout PASS requires months of live demo forward-testing before any real-money use.')
    add('')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Strategy candidate hunting with a sealed holdout (simulation only)')
    parser.add_argument('--csv', required=True)
    parser.add_argument('--holdout-from', required=True, help='YYYY-MM-DD; earlier data is research, later is sealed')
    parser.add_argument('--timeframes', default='M15,H1')
    parser.add_argument('--families', default=','.join(FAMILIES))
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--min-oos-trades', type=int, default=30)
    parser.add_argument('--out', help='markdown report path')
    parser.add_argument('--spread', type=float, default=0.00008, help='cost assumption: full spread')
    parser.add_argument('--slippage', type=float, default=0.00002, help='cost assumption: per side')
    parser.add_argument('--commission', type=float, default=7.0, help='cost assumption: per lot round turn')
    args = parser.parse_args(argv)
    costs = CostModel(spread=args.spread, slippage=args.slippage,
                      commission_per_lot_round_turn=args.commission).validate()
    candles, meta = load_csv(args.csv)
    meta['source'] = f'csv:{args.csv}'
    result = hunt(candles, meta, costs, holdout_from=_day(args.holdout_from),
                  timeframes=tuple(t.strip().upper() for t in args.timeframes.split(',') if t.strip()),
                  families=tuple(f.strip() for f in args.families.split(',') if f.strip()),
                  seed=args.seed, min_oos_trades=args.min_oos_trades)
    report = render(result)
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(report, encoding='utf-8')
    else:
        print(report)
    passing = [r for r in result['results'] if r['research']['verdict']['pass']]
    print(f"hunt done: {result['candidates_tested']} grid points, "
          f"{len(passing)} research-passing candidates, "
          f"{len(result['final_sections'])} sealed-holdout verdicts", file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
