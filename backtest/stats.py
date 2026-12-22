"""Performance statistics, bootstrap confidence intervals, Monte Carlo and the
honest verdict gate. All randomness is seeded for reproducibility.
"""
import math
import random
from statistics import mean, pstdev, median


def summarize(trades, initial_capital=10000.0):
    if not trades:
        return {'trades': 0}
    pnls = [t.pnl for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    span_days = max(1.0, (trades[-1].exit_time - trades[0].entry_time).total_seconds() / 86400.0)
    trades_per_year = len(pnls) / (span_days / 365.25)
    std = pstdev(pnls) if len(pnls) > 1 else 0.0
    r_multiples = [t.r_multiple for t in trades if t.r_multiple is not None]
    return {
        'trades': len(pnls),
        'wins': len(wins), 'losses': len(losses),
        'win_rate': len(wins) / len(pnls),
        'expectancy': mean(pnls),
        'expectancy_r': mean(r_multiples) if r_multiples else None,
        'median_pnl': median(pnls),
        'profit_factor': (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
        'avg_win': mean(wins) if wins else 0.0,
        'avg_loss': mean(losses) if losses else 0.0,
        'total_pnl': sum(pnls),
        'max_drawdown': max_dd,
        'max_drawdown_pct': max_dd / initial_capital,
        'sharpe_trade_approx': (mean(pnls) / std * math.sqrt(trades_per_year)) if std > 0 else None,
        'best': max(pnls), 'worst': min(pnls),
        'first_entry': trades[0].entry_time.isoformat(), 'last_exit': trades[-1].exit_time.isoformat(),
    }


def bootstrap_expectancy_ci(trades, resamples=2000, alpha=0.05, seed=0):
    """Percentile bootstrap CI for expectancy (mean trade PnL), resampling
    trades with replacement. Returns (low, high) or None with <2 trades."""
    if len(trades) < 2:
        return None
    rng = random.Random(seed)
    pnls = [t.pnl for t in trades]
    size = len(pnls)
    means = []
    for _ in range(resamples):
        means.append(sum(pnls[rng.randrange(size)] for _ in range(size)) / size)
    means.sort()
    low_index = int((alpha / 2) * resamples)
    high_index = min(resamples - 1, int((1 - alpha / 2) * resamples))
    return means[low_index], means[high_index]


def monte_carlo(trades, runs=2000, seed=0, initial_capital=10000.0):
    """Resample trade sequences with replacement to describe the distribution
    of terminal PnL and maximum drawdown under re-ordering luck."""
    if not trades:
        return {'runs': 0}
    rng = random.Random(seed)
    pnls = [t.pnl for t in trades]
    size = len(pnls)
    terminals, drawdowns = [], []
    for _ in range(runs):
        equity = peak = initial_capital
        worst_dd = 0.0
        for _ in range(size):
            equity += pnls[rng.randrange(size)]
            peak = max(peak, equity)
            worst_dd = max(worst_dd, peak - equity)
        terminals.append(equity - initial_capital)
        drawdowns.append(worst_dd)
    terminals.sort()
    drawdowns.sort()

    def percentile(values, fraction):
        return values[min(len(values) - 1, int(fraction * len(values)))]

    return {
        'runs': runs,
        'terminal_pnl_p5': percentile(terminals, 0.05),
        'terminal_pnl_p50': percentile(terminals, 0.50),
        'terminal_pnl_p95': percentile(terminals, 0.95),
        'max_drawdown_p50': percentile(drawdowns, 0.50),
        'max_drawdown_p95': percentile(drawdowns, 0.95),
        'prob_terminal_negative': sum(1 for t in terminals if t < 0) / runs,
    }


def verdict(oos_trades, ci, mc, min_trades=30):
    """Strict gate: enough out-of-sample trades, positive expectancy whose
    bootstrap CI lower bound is above zero, and median Monte Carlo outcome
    positive. Anything less is a FAIL with explicit reasons."""
    reasons = []
    count = len(oos_trades)
    expectancy = mean([t.pnl for t in oos_trades]) if oos_trades else 0.0
    if count < min_trades:
        reasons.append(f'Only {count} out-of-sample trades (need >= {min_trades})')
    if expectancy <= 0:
        reasons.append(f'Out-of-sample expectancy is not positive ({expectancy:.6g})')
    if ci is None:
        reasons.append('Bootstrap CI unavailable (too few trades)')
    elif ci[0] <= 0:
        reasons.append(f'Bootstrap CI lower bound is not above zero ({ci[0]:.6g})')
    if mc.get('runs') and mc['prob_terminal_negative'] >= 0.5:
        reasons.append(f'Monte Carlo P(total loss >= 0) = {mc["prob_terminal_negative"]:.2f} (need < 0.5)')
    return {'pass': not reasons, 'expectancy': expectancy, 'trades': count, 'reasons': reasons}
