"""Walk-forward analysis: parameters are chosen on a training window and then
evaluated strictly out-of-sample on the following unseen window. Indicator
warmup may reach into bars before the test window (that is normal history, not
look-ahead); parameter selection never sees test-window data.
"""
from backtest.engine import run, EngineError
from backtest.stats import summarize
from backtest.strategies import strategy_for_params


def _metric(trades, min_trades, key='expectancy'):
    if len(trades) < min_trades:
        return float('-inf')
    stats = summarize(trades)
    value = stats.get(key)
    return value if value is not None else float('-inf')


def walk_forward(candles, grid, costs, *, n_splits=4, train_test_ratio=2,
                 min_train_trades=8, metric='expectancy'):
    if type(n_splits) is not int or n_splits < 1:
        raise ValueError('Invalid split count')
    if not grid:
        raise ValueError('Empty parameter grid')
    n = len(candles)
    test_len = n // (train_test_ratio * n_splits + 1)
    train_len = test_len * train_test_ratio
    if test_len < 100:
        raise ValueError('Not enough candles for the requested walk-forward splits')
    windows, oos_trades = [], []
    for k in range(n_splits):
        train_start = k * test_len
        train_end = train_start + train_len
        test_start, test_end = train_end, train_end + test_len
        if test_end > n:
            break
        best_params, best_score = None, float('-inf')
        for params in grid:
            try:
                trades = run(candles[:train_end], strategy_for_params(params), costs,
                             collect_from=candles[train_start].time, collect_to=candles[train_end].time)
            except (ValueError, EngineError):
                continue  # invalid parameter combination or too little data
            score = _metric(trades, min_train_trades, metric)
            if score > best_score:
                best_params, best_score = params, score
        if best_params is None:
            windows.append({'window': k + 1, 'train_start': candles[train_start].time.isoformat(),
                            'test_start': candles[test_start].time.isoformat(), 'params': None,
                            'train_metric': None, 'test_metric': None, 'n_train': 0, 'n_test': 0,
                            'note': 'no parameter set met the training trade minimum'})
            continue
        train_trades = run(candles[:train_end], strategy_for_params(best_params), costs,
                           collect_from=candles[train_start].time, collect_to=candles[train_end].time)
        test_trades = run(candles[:test_end], strategy_for_params(best_params), costs,
                          collect_from=candles[test_start].time, collect_to=candles[test_end].time)
        oos_trades.extend(test_trades)
        test_metric = summarize(test_trades).get(metric) if test_trades else None
        windows.append({'window': k + 1,
                        'train_start': candles[train_start].time.isoformat(),
                        'train_end': candles[train_end].time.isoformat(),
                        'test_start': candles[test_start].time.isoformat(),
                        'test_end': candles[test_end].time.isoformat(),
                        'params': dict(best_params),
                        'train_metric': best_score if best_score != float('-inf') else None,
                        'test_metric': test_metric,
                        'n_train': len(train_trades), 'n_test': len(test_trades)})
    oos_trades.sort(key=lambda t: t.entry_time)
    return {'n_splits': n_splits, 'windows': windows, 'oos_trades': oos_trades}
