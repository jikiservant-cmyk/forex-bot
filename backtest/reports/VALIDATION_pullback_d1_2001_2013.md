# Frozen-candidate validation (simulation only)

**Not financial advice. This run performs NO parameter selection: the**
**candidate was frozen before this data was touched.**

- Candidate: `{"atr_period": 14, "family": "pullback", "rr": 3.0, "rsi_entry": 40.0, "rsi_exit": 75.0, "rsi_period": 7, "sl_atr": 2.5, "time_stop": 0, "trend": 100}`
- Period: 2001-06-01 to 2014-01-01
- Data: 7264 candles, 2000-05-30T00:00:00+00:00 to 2023-12-29T00:00:00+00:00 (source: csv:backtest/data/eurusd_d1_hisdata_2000_2023.csv)
- Cost assumptions: spread 2e-05, slippage 2e-05, commission 7.0/lot RT, lots 0.01

## Results
- trades: 162
- wins: 98
- losses: 64
- win_rate: 0.604938
- expectancy: 0.797685
- expectancy_r: 0.0249834
- profit_factor: 1.0762
- avg_win: 18.6226
- avg_loss: -26.4966
- total_pnl: 129.225
- max_drawdown: 203.95
- sharpe_trade_approx: 0.112433
- best: 77.1
- worst: -62.065
- bootstrap 95% CI for expectancy: [-3.1534, 4.92352]
- Monte Carlo terminal PnL p5/p50/p95: -399.725 / 132.515 / 694.57
- Monte Carlo P(total PnL < 0): 0.332

## Verdict
**FAIL** — 162 trades, expectancy 0.797685.
- Bootstrap CI lower bound is not above zero (-3.1534)

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Data is a third-party export, unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.
- A PASS here is evidence about one frozen rule on one historical block, not a promise; live demo forward-testing is still required before any real-money use.
