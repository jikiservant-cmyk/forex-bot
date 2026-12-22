# Repo Strategy Sweep — 2026-12-18

Phase 4 push: mine real, public GitHub strategy implementations for portable rule sets,
port them faithfully into the engine (with provenance), and throw **every one** at the same
honest walk-forward gate. Same costs as every experiment since HUNT2 (spread 0.2 pip,
slippage 0.2 pip/side, $7/lot round turn), mid-bar fill, next-bar-open entry,
stop-wins-both-touched, gaps at open included. Sealed holdout untouched.

## Sources and what was taken from each

| Repo / source | What it is | Taken |
|---|---|---|
| [Abu-Ishak/systematic-regime-backtesting](https://github.com/Abu-Ishak/systematic-regime-backtesting) | Rule-based regime-gated strategies with documented rules | Donchian-20 breakout + ADX>25 regime gate (`adx_donchian`); BB 2.2σ + RSI(2) exhaustion + range gate + 32-bar time stop (`bb_rsi_reversion`, partially — exit confluence kept simple) |
| [Viprasol-Tech/freqtrade-strategy](https://github.com/Viprasol-Tech/freqtrade-strategy) | EMA cross + RSI band + ADX + BB filter | Confirms the ADX-gating skill; exact rule set already covered by `ema_cross`/`adx_donchian` combos |
| [darkvolg/Trading](https://github.com/darkvolg/Trading) (TrendRider) | Confluence scoring + walk-forward ship-gate | Documentation-only: its ship-gate mirrors our gate; scoring engine not portable |
| [rkohli3/TSMOM](https://github.com/rkohli3/TSMOM) (~80★) | Moskowitz-Ooi-Pedersen 2011 time-series momentum | `tsmom`: sign of trailing return (12m, with short variants), threshold dead-zone, fixed-hold exit |
| [quantgalore/Time-Series-Momentum](https://github.com/quantgalore/Time-Series-Momentum) | Cross-sectional equity momentum | **Not portable** to single-pair FX (needs a cross-section) |
| ConnorsRSI-2 literature (publicly documented rule set; mirrored in repos) | RSI(2) dip-buy in uptrend | `connors_rsi2`: RSI(2) ≤ 10 entry, close > SMA200, exit RSI ≥ 65 / close > SMA5 / 10-bar stop |
| Session-breakout rule set (Asian-range breakout, publicly documented; mirrored in repos) | One decision/day at 07:00 UTC | `session_breakout`: Asian range [00:00, 07:00) UTC, break entry, opposite-edge stop, RR target |

New indicator skills added to the engine: Wilder **ADX**, **momentum**, single-candle accessor
(`backtest/indicators.py`), all covered by tests. Five new strategy classes in
`backtest/strategies.py` (`connors_rsi2`, `tsmom`, `session_breakout`, `adx_donchian`,
`bb_rsi_reversion`), each with a provenance docstring and a 4-point research grid.

## Evaluation (walk-forward, research gate: ≥30 OOS trades, expectancy > 0, CI low > 0)

| Family | Timeframe / sample | OOS trades | WR | Exp | CI (B=2000) | MC P(loss) | Verdict |
|---|---|---|---|---|---|---|---|
| connors_rsi2 | D1 2000–2023 | 385 | 68% | +0.54 | [−1.12, +1.99] | 0.23 | **FAIL** (CI crosses 0) |
| connors_rsi2 | H1 2014–2023 | 3,237 | 61% | −0.08 | [−0.15, −0.02] | 0.99 | **FAIL** (significantly negative) |
| tsmom | D1 2000–2023 | 187 | 47% | +0.22 | [−4.17, +4.55] | 0.48 | **FAIL** (CI crosses 0) |
| tsmom | H1 2014–2023 | 1,199 | 40% | −0.15 | [−0.36, +0.06] | 0.92 | **FAIL** (negative) |
| session_breakout | H1 2014–2023 | 261 | 47% | +0.10 | [−0.40, +0.60] | 0.36 | **FAIL** (CI crosses 0) |
| adx_donchian | H1 2014–2023 | 782 | 36% | −0.49 | [−0.73, −0.24] | 1.00 | **FAIL** (significantly negative — reproduces the source's own finding that costs kill this edge) |
| bb_rsi_reversion | H1 2014–2023 | 53 | 49% | −0.45 | [−1.14, +0.23] | 0.90 | **FAIL** (negative) |
| bb_rsi_reversion | D1 2000–2023 | 2 | — | — | — | — | **FAIL** (min trades) |

**Research-gate PASS: 0 of 8.** Frozen re-validation and the sealed holdout remain unopened.

## What the results say (honestly)

1. **The D1 connors_rsi2 lead (385 trades, 68% WR, +0.54) does not survive a bigger sample.**
   The same rules on H1 produce 3,237 OOS trades with expectancy −0.08 and a CI that
   excludes zero on the negative side. This is the same disconfirmation pattern as the
   D1 pullback family: small positive samples on D1, zero-to-negative at higher frequency.
   The D1 price point ($/point is 100× the H1 point) inflates small-sample expectancies.

2. **The ADX-gated Donchian breakout is genuinely negative at these costs** — CI
   [−0.73, −0.24] — independently reproducing the source project's own finding that
   cost levels destroy the strategy's edge. The rules "work" in their published low-cost
   setting and not in ours.

3. **Session breakout is marginal-positive and statistically indistinguishable from zero**
   at 261 trades. Nothing about it suggests a hidden edge at this cost level.

4. **TSMOM in single-pair FX form is a coin flip** at these horizons/costs; the published
   edge comes from long-only multi-asset portfolios with volatility scaling and cost-free
   monthly rebalancing assumptions, none of which map to one EURUSD position.

Nothing here authorizes trading real money. The sealed 2025-H2 holdout stays sealed.

## Reproduction

```bash
# grids: research_grid('connors_rsi2'|'tsmom'|'session_breakout'|'adx_donchian'|'bb_rsi_reversion')
# suites: .venv/bin/python -m unittest tests.test_backtest_hunt   # 21 tests incl. ResearchSkillsTests
# data: backtest/data/eurusd_d1_hisdata_2000_2023.csv, backtest/data/eurusd_h1_hisdata_2014_2023.csv
```

Cost profiles: spread 0.2 pip, slippage 0.2 pip/side, commission $7/lot round turn
(same as HUNT2). Every assumption in costs.py remains unverified against live broker fills.
