# Frozen-candidate validation (simulation only)

**Not financial advice. This run performs NO parameter selection: the**
**candidate was frozen before this data was touched.**

- Candidate: `{"atr_period": 14, "family": "pullback_ext", "rr": 3.0, "rsi_entry": 40.0, "rsi_exit": 75.0, "rsi_period": 7, "sl_atr": 3.5, "time_stop": 32, "trend": 100}`
- Period: 2015-01-01 to 2024-01-01
- Data: 61373 candles, 2014-01-01T17:00:00+00:00 to 2023-12-29T16:00:00+00:00 (source: csv:backtest/data/eurusd_h1_hisdata_2014_2023.csv)
- Cost assumptions: spread 2e-05, slippage 2e-05, commission 7.0/lot RT, lots 0.01

## Results
- trades: 2312
- wins: 1370
- losses: 942
- win_rate: 0.592561
- expectancy: -0.076596
- expectancy_r: -0.00983746
- profit_factor: 0.951626
- avg_win: 2.54292
- avg_loss: -3.88629
- total_pnl: -177.09
- max_drawdown: 311.91
- sharpe_trade_approx: -0.313979
- best: 13.98
- worst: -21.765
- bootstrap 95% CI for expectancy: [-0.237476, 0.085426]
- Monte Carlo terminal PnL p5/p50/p95: -487.195 / -171.48 / 136.815
- Monte Carlo P(total PnL < 0): 0.802

## Verdict
**FAIL** — 2312 trades, expectancy -0.076596.
- Out-of-sample expectancy is not positive (-0.076596)
- Bootstrap CI lower bound is not above zero (-0.237476)
- Monte Carlo P(total loss >= 0) = 0.80 (need < 0.5)

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Data is a third-party export, unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.
- A PASS here is evidence about one frozen rule on one historical block, not a promise; live demo forward-testing is still required before any real-money use.
