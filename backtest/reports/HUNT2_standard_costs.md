# Strategy hunt — research log (simulation only)

**Not financial advice. Candidates were selected over many tested variants;**
**selection inflates false positives. Only the sealed holdout and later live demo**
**forward-testing carry real evidential weight.**

- Data: 48856 base candles, 2024-01-01T22:00:00+00:00 to 2025-12-31T21:45:00+00:00
- Research period: start to 2025-07-01T00:00:00+00:00; SEALED holdout: 2025-07-01T00:00:00+00:00 to end
- Families: pullback, pullback_ext; timeframes: H1
- Candidate grid points tested: **16** (walk-forward, 3 splits, in-sample selection only)
- Seed: 7 (fully reproducible)

## Research-period results (every candidate family tried is listed)

| family | TF | grid points | OOS trades | win rate | expectancy | CI 95% | MC P(loss) | research gate | best params |
|---|---|---|---|---|---|---|---|---|---|
| pullback | H1 | 8 | 186 | 0.527 | -0.0593 | [-0.4579, 0.3514] | 0.65 | FAIL | `{'family': 'pullback', 'trend': 100, 'rsi_period': 7, 'rsi_entry': 40.0, 'rsi_exit': 75.0, 'atr_period': 14, 'sl_atr': 2.5, 'rr': 3.0, 'time_stop': 32}` |
| pullback_ext | H1 | 8 | 177 | 0.559 | 0.1379 | [-0.2769, 0.5176] | 0.24 | FAIL | `{'family': 'pullback_ext', 'trend': 100, 'rsi_period': 7, 'rsi_entry': 40.0, 'rsi_exit': 75.0, 'atr_period': 14, 'sl_atr': 3.5, 'rr': 3.0, 'time_stop': 32}` |

## Sealed holdout — run ONCE per research-passing candidate (final verdict)

No candidate passed the research gate; the sealed holdout stays unopened.
**FINAL VERDICT: no tradable candidate found in this hunt.**

## Standing caveats
- Cost, spread, slippage and swap values are assumptions, not measured broker conditions.
- Data is third-party (Dukascopy export), unverified against Exness; backtests cannot model requotes, latency, changing spreads or news gaps.
- Candidates were chosen over many tested variants (see the grid-point count); expect some to look good by luck.
- Even a holdout PASS requires months of live demo forward-testing before any real-money use.
