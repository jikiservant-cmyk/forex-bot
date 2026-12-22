# Frozen-candidate validation (simulation only)

**Not financial advice. This run performs NO parameter selection: the**
**candidate was frozen before this data was touched.**

- Candidate: `{"atr_period": 14, "family": "pullback_ext", "rr": 3.0, "rsi_entry": 40.0, "rsi_exit": 75.0, "rsi_period": 7, "sl_atr": 3.5, "time_stop": 32, "trend": 100}`
- Period: 2015-01-01 to 2024-01-01
- Data: 61373 candles, 2014-01-01T17:00:00+00:00 to 2023-12-29T16:00:00+00:00 (source: csv:backtest/data/eurusd_h1_hisdata_2014_2023.csv)
- Cost assumptions: spread 0.0001, slippage 2e-05, commission 0.0/lot RT, lots 0.01

## Results
- trades: 2312
- wins: 1368
- losses: 944
- win_rate: 0.591696
- expectancy: -0.0866696
- expectancy_r: -0.0120033
- profit_factor: 0.945408
- avg_win: 2.53662
- avg_loss: -3.88822
- total_pnl: -200.38
- max_drawdown: 333.73
- sharpe_trade_approx: -0.355261
- best: 13.97
- worst: -21.775
- bootstrap 95% CI for expectancy: [-0.24755, 0.0753482]
- Monte Carlo terminal PnL p5/p50/p95: -510.445 / -194.785 / 113.535
- Monte Carlo P(total PnL < 0): 0.835

## Verdict
**FAIL** — 2312 trades, expectancy -0.0866696.
- Out-of-sample expectancy is not positive (-0.0866696)
- Bootstrap CI lower bound is not above zero (-0.24755)
- Monte Carlo P(total loss >= 0) = 0.83 (need < 0.5)

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Data is a third-party export, unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.
- A PASS here is evidence about one frozen rule on one historical block, not a promise; live demo forward-testing is still required before any real-money use.
