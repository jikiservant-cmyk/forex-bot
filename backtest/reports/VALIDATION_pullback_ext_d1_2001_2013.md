# Frozen-candidate validation (simulation only)

**Not financial advice. This run performs NO parameter selection: the**
**candidate was frozen before this data was touched.**

- Candidate: `{"atr_period": 14, "family": "pullback_ext", "rr": 2.0, "rsi_entry": 40.0, "rsi_exit": 75.0, "rsi_period": 7, "sl_atr": 3.5, "time_stop": 32, "trend": 50}`
- Period: 2001-06-01 to 2014-01-01
- Data: 7264 candles, 2000-05-30T00:00:00+00:00 to 2023-12-29T00:00:00+00:00 (source: csv:backtest/data/eurusd_d1_hisdata_2000_2023.csv)
- Cost assumptions: spread 2e-05, slippage 2e-05, commission 7.0/lot RT, lots 0.01

## Results
- trades: 138
- wins: 84
- losses: 54
- win_rate: 0.608696
- expectancy: -0.450181
- expectancy_r: -0.038469
- profit_factor: 0.961737
- avg_win: 18.5894
- avg_loss: -30.0673
- total_pnl: -62.125
- max_drawdown: 211.22
- sharpe_trade_approx: -0.0528292
- best: 77.1
- worst: -80.75
- bootstrap 95% CI for expectancy: [-5.0392, 4.37022]
- Monte Carlo terminal PnL p5/p50/p95: -595.885 / -61.44 / 480.26
- Monte Carlo P(total PnL < 0): 0.570

## Verdict
**FAIL** — 138 trades, expectancy -0.450181.
- Out-of-sample expectancy is not positive (-0.450181)
- Bootstrap CI lower bound is not above zero (-5.0392)
- Monte Carlo P(total loss >= 0) = 0.57 (need < 0.5)

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Data is a third-party export, unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.
- A PASS here is evidence about one frozen rule on one historical block, not a promise; live demo forward-testing is still required before any real-money use.
