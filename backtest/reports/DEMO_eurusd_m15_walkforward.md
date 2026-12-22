# Backtest report — PipLab research harness

**Simulation only. Past performance does not predict future results. Not financial advice.**
This harness measures signal behavior under stated assumptions; it cannot guarantee profit.

## Data
- Source: `csv:backtest/data/eurusd_m15_dukascopy_2024_2025.csv`
- Instrument/timeframe: EURUSD / M15
- Rows: 48856 from 2024-01-01T22:00:00+00:00 to 2025-12-31T21:45:00+00:00
- Inferred bar interval: 900s; gap bars: 122

## Cost assumptions (verify against your broker account before trusting any result)
- spread: 8e-05
- slippage: 2e-05
- commission_per_lot_round_turn: 7.0
- swap_long_per_night: -0.5
- swap_short_per_night: -0.5
- contract_size: 100000
- lots: 0.01
- digits: 5

## Execution model
- Decisions on closed-bar close; fills at next bar open (mid ± half spread ± slippage).
- Stop-loss/take-profit checked intrabar; if both are touched in one bar the STOP fills (worst case).
- Gaps through a protective level fill at the open (adverse for stops).

## Walk-forward (4 windows, parameters chosen in-sample only)

| window | train start | test start | params | train metric | test metric | n_train | n_test |
|---|---|---|---|---|---|---|---|
| 1 | 2024-01-01T22:00:00+00:00 | 2024-06-07T02:00:00+00:00 | `{"atr_period": 14, "chop_atr_pct": 0.0004, "fast": 8, "regime": 200, "rr": 2.5, "sl_atr": 2.5, "slow": 21}` | -0.288034 | -0.258796 | 117 | 54 |
| 2 | 2024-03-20T10:00:00+00:00 | 2024-08-27T15:00:00+00:00 | `{"atr_period": 14, "chop_atr_pct": 0.0004, "fast": 12, "regime": 200, "rr": 2.5, "sl_atr": 2.5, "slow": 34}` | -0.08175 | -0.327636 | 80 | 55 |
| 3 | 2024-06-07T02:00:00+00:00 | 2024-11-19T03:45:00+00:00 | `{"atr_period": 14, "chop_atr_pct": 0.0004, "fast": 12, "regime": 200, "rr": 2.5, "sl_atr": 2.5, "slow": 34}` | -0.172337 | -0.445 | 92 | 73 |
| 4 | 2024-08-27T15:00:00+00:00 | 2025-02-17T04:00:00+00:00 | `{"atr_period": 14, "chop_atr_pct": 0.0004, "fast": 8, "regime": 200, "rr": 2.5, "sl_atr": 2.5, "slow": 21}` | -0.306579 | -0.441391 | 171 | 115 |

## Out-of-sample aggregate (all test windows pooled)
- trades: 297
- wins: 82
- losses: 215
- win_rate: 0.276094
- expectancy: -0.388013
- expectancy_r: -0.177765
- median_pnl: -0.93
- profit_factor: 0.62818
- avg_win: 2.37433
- avg_loss: -1.44156
- total_pnl: -115.24
- max_drawdown: 118.6
- max_drawdown_pct: 0.01186
- sharpe_trade_approx: -3.0931
- best: 14.135
- worst: -6.94

## Bootstrap confidence interval for expectancy (trade resampling)
- 95% CI: [-0.639394, -0.111414]

## Monte Carlo (reshuffled trade sequences)
- terminal PnL percentiles p5/p50/p95: -178.05 / -114.76 / -50.15
- max drawdown p50/p95: 125.885 / 184.245
- P(terminal PnL < 0): 0.996

## Verdict
**FAIL** — 297 OOS trades, expectancy -0.388013 per trade.
- Out-of-sample expectancy is not positive (-0.388013)
- Bootstrap CI lower bound is not above zero (-0.639394)
- Monte Carlo P(total loss >= 0) = 1.00 (need < 0.5)

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Candle data is third-party or exported; it is unverified against Exness and may differ from tradable prices.
- Backtests cannot model requotes, execution latency, changing spreads, news gaps, liquidity, or outages.
- Walk-forward reduces but does not eliminate overfitting; a PASS still requires live demo forward-testing.
- The live bot trades one armed direction at 0.01 lots with one attempt per day; this measures signal quality, not the live product.
