"""CLI: track frozen candidates on candle data (replay or live-appended CSV).

  python -m backtest.track_cli --csv backtest/data/eurusd_d1.csv \
      --frozen backtest/configs/frozen_candidates.json \
      [--candidate eurusd_d1_pullback_2026] [--from 2024-01-01] [--to 2025-06-30] \
      [--out report.md] [--log signals.jsonl]

This is a forward-testing instrument, not trade advice. Parameters come from
the frozen file only; nothing here is optimized on the tracked data.
"""
import argparse
import json
import sys
from datetime import datetime

from backtest.candles import load_csv
from backtest.tracker import (load_frozen, track, trade_records, realized_stats,
                              compare, write_log, FrozenError)


def _parse_date(text):
    return datetime.fromisoformat(text).replace(tzinfo=None) if text else None


def main(argv=None):
    parser = argparse.ArgumentParser(description='Track frozen candidates (no tuning).')
    parser.add_argument('--csv', required=True)
    parser.add_argument('--frozen', required=True)
    parser.add_argument('--candidate', default=None)
    parser.add_argument('--from', dest='date_from', default=None)
    parser.add_argument('--to', dest='date_to', default=None)
    parser.add_argument('--out', default=None)
    parser.add_argument('--log', default=None)
    args = parser.parse_args(argv)

    try:
        candidates = load_frozen(args.frozen, args.candidate)
    except FrozenError as error:
        print(f'frozen error: {error}', file=sys.stderr)
        return 2

    candles, meta = load_csv(args.csv)
    start = _parse_date(args.date_from)
    end = _parse_date(args.date_to)
    if start:
        candles = [c for c in candles if c.time.replace(tzinfo=None) >= start]
    if end:
        candles = [c for c in candles if c.time.replace(tzinfo=None) <= end]
    if not candles:
        print('no candles in range', file=sys.stderr)
        return 2

    lines = [f'# Signal tracking report — {meta.get("symbol", "unknown")} '
             f'({candles[0].time.date()}..{candles[-1].time.date()})',
             '',
             '**Forward-testing evidence, not trade advice.** Parameters are frozen;',
             'nothing here is tuned on the tracked data. Expectancy in price pips/trade.',
             '']
    total_signals = 0
    for candidate in candidates:
        trades = track(candles, candidate)
        records = trade_records(trades, candidate)
        realized = realized_stats(trades, candidate)
        rows = compare(realized, candidate.expected)
        total_signals += len(records)
        lines.append(f'## {candidate.candidate_id} — {candidate.pair} {candidate.timeframe} {candidate.family}')
        lines.append('')
        lines.append(f'- params: `{json.dumps(candidate.params, sort_keys=True)}`')
        lines.append(f'- provenance: {candidate.provenance}')
        lines.append('')
        lines.append('| metric | realized (this window) | frozen expectation |')
        lines.append('|---|---|---|')
        for key, live, expected in rows:
            lines.append(f'| {key} | {live} | {expected} |')
        lines.append('')
        if args.log and records:
            write_log(records, args.log)
            lines.append(f'- {len(records)} signals appended to `{args.log}`')
            lines.append('')
    report = '\n'.join(lines)
    if args.out:
        with open(args.out, 'w') as handle:
            handle.write(report)
    print(report)
    print(f'\n{total_signals} signals total')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
