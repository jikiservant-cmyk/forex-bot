# Strategy hunt — research log (simulation only)

**Not financial advice. Candidates were selected over many tested variants;**
**selection inflates false positives. Only the sealed holdout and later live demo**
**forward-testing carry real evidential weight.**

- Data: 48856 base candles, 2024-01-01T22:00:00+00:00 to 2025-12-31T21:45:00+00:00
- Research period: start to 2025-07-01T00:00:00+00:00; SEALED holdout: 2025-07-01T00:00:00+00:00 to end
- Families: donchian, pullback, squeeze; timeframes: M15, H1
- Candidate grid points tested: **40** (walk-forward, 3 splits, in-sample selection only)
- Seed: 7 (fully reproducible)

## Research-period results (every candidate family tried is listed)

| family | TF | grid points | OOS trades | win rate | expectancy | CI 95% | MC P(loss) | research gate | best params |
|---|---|---|---|---|---|---|---|---|---|
| donchian | M15 | 8 | 568 | 0.299 | -0.4225 | [-0.559, -0.3038] | 1.00 | FAIL | `{'family': 'donchian', 'entry_n': 20, 'exit_n': 10, 'atr_period': 14, 'sl_atr': 3.0, 'trend': 0, 'time_stop': 0}` |
| pullback | M15 | 8 | 802 | 0.425 | -0.2214 | [-0.2978, -0.1433] | 1.00 | FAIL | `{'family': 'pullback', 'trend': 100, 'rsi_period': 7, 'rsi_entry': 40.0, 'rsi_exit': 75.0, 'atr_period': 14, 'sl_atr': 1.5, 'rr': 3.0, 'time_stop': 0}` |
| squeeze | M15 | 4 | 418 | 0.258 | -0.3794 | [-0.5401, -0.2449] | 1.00 | FAIL | `{'family': 'squeeze', 'bb_period': 20, 'bb_mult': 2.0, 'kc_mult': 1.5, 'kc_atr': 10, 'atr_period': 14, 'sl_atr': 2.5, 'rr': 3.0, 'time_stop': 40}` |
| donchian | H1 | 8 | 100 | 0.370 | -0.9811 | [-1.63, -0.3087] | 1.00 | FAIL | `{'family': 'donchian', 'entry_n': 20, 'exit_n': 10, 'atr_period': 14, 'sl_atr': 3.0, 'trend': 200, 'time_stop': 0}` |
| pullback | H1 | 8 | 186 | 0.522 | -0.1093 | [-0.5079, 0.3014] | 0.72 | FAIL | `{'family': 'pullback', 'trend': 100, 'rsi_period': 7, 'rsi_entry': 40.0, 'rsi_exit': 75.0, 'atr_period': 14, 'sl_atr': 2.5, 'rr': 3.0, 'time_stop': 32}` |
| squeeze | H1 | 4 | 95 | 0.274 | -0.9424 | [-1.58, -0.3262] | 1.00 | FAIL | `{'family': 'squeeze', 'bb_period': 20, 'bb_mult': 2.0, 'kc_mult': 1.5, 'kc_atr': 10, 'atr_period': 14, 'sl_atr': 2.5, 'rr': 3.0, 'time_stop': 40}` |

## Sealed holdout — run ONCE per research-passing candidate (final verdict)

No candidate passed the research gate; the sealed holdout stays unopened.
**FINAL VERDICT: no tradable candidate found in this hunt.**

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Data is third-party (Dukascopy export), unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.
- Candidates were chosen over many tested variants (see the grid-point count); expect some to look good by luck.
- Even a holdout PASS requires months of live demo forward-testing before any real-money use.
