# Strategy hunt — consolidated research summary (2026-12-18)

**Simulation only. Not financial advice. No strategy passed the gate. Nothing here
approves real-money use.** All runs used `backtest/` (seed 7), real third-party
Dukascopy/HistData EURUSD exports (unverified against Exness), and assumed costs
(raw: 0.2 pip spread + $7/lot RT; standard: 1.0 pip spread; slippage 0.2 pip/side).

## Data
- Dukascopy M15 2024-01..2025-12 (48,856 bars) — development period 2024-01..2025-06; sealed holdout 2025-07..2025-12 (never opened: nothing earned it)
- HistData M1 2000..2023 → aggregated H1 (61,373 bars) and D1 (7,264 bars; 1 corrupt minute row dropped and counted)

## Everything tested (nothing omitted)
| # | Experiment | Candidates | Result |
|---|---|---|---|
| 1 | Walk-forward 2024-01..2025-06 (M15+H1): EMA 8/21 baseline + regime/chop variants | 16 grid points | FAIL — expectancy negative, CI below zero (see DEMO_eurusd_m15_walkforward.md) |
| 2 | Hunt iteration 1 (M15+H1): Donchian breakout, RSI trend-pullback, squeeze breakout | 40 grid points | FAIL — all CIs below zero except pullback H1 (CI straddles zero) |
| 3 | Hunt iteration 2 (H1, raw + standard costs): pullback, pullback_ext | 32 grid points | FAIL — best `pullback_ext H1` +0.15 expectancy, CI [-0.27,+0.53] (inconclusive) |
| 4 | FROZEN `pullback_ext H1` params on untouched 2001-2023 H1 | 1 param set, 2,312 trades | **REFUTED** — expectancy -0.08, CI [-0.24,+0.09]; the iteration-2 near-miss was selection noise |
| 5 | Family walk-forward on untouched 2014-2023 H1 (pullback, pullback_ext, donchian) | 24 grid points | FAIL — pullback_ext expectancy -0.01 on 1,160 OOS trades (CI centered on zero); donchian decisively negative |
| 6 | Family walk-forward on D1 2014-2023 | 24 grid points | FAIL — pullback family positive point estimates (+1.8, +3.1) but 59-71 trades, CIs cross zero |
| 7 | FROZEN D1 params on untouched 2001-2013 D1 | 2 param sets, 138/162 trades | FAIL — `pullback_ext D1` dev star refuted (-0.45); `pullback D1` +0.80, CI [-3.2,+4.9] |
| 8 | Family walk-forward full 2000-2023 D1 (pullback, pullback_ext) | 16 grid points | FAIL — `pullback D1` +0.93, WR 58.9%, CI [-2.7,+4.7], MC P(loss) 0.32 |

Total: **>150 grid/parameter evaluations** across 5 strategy families, 3 timeframes,
2 instruments-or-less, 3 cost profiles, ~110,000 real candles of evaluation data.

## What the evidence says
1. **No demonstrated edge.** EMA cross, Donchian breakout and squeeze breakout are
   refuted (negative with CIs below zero). The RSI trend-pullback family on H1 is
   refuted (~3,800 pooled trades around zero).
2. **The only open question**: the pullback family on **D1** has positive pooled point
   estimates (~622 pooled trades, WR ~60%, MC P(loss) ~0.2-0.3) but no evaluation's CI
   has cleared zero. At D1 trade rates (~15/yr) decisive evidence needs either decades
   more data or years of live forward-testing. Honest status: **inconclusive, likely a
   coin flip with positive-skew noise**. Phase 4 produced a twin lead (connors_rsi2 D1,
   +0.54/385 trades) that was **refuted at higher frequency** (H1, 3,237 trades, −0.08,
   CI excluding zero on the negative side) — the same disconfirmation pattern, which
   strongly suggests the D1 pullback lead is the same small-sample artifact.
3. Selection noise is real: the "best" candidates repeatedly failed untouched-data
   validation. This is why the gate and the sealed holdout exist.

## Phase 4 — GitHub strategy sweep (2026-12-18, full detail: HUNT_repo_strategies_2026-12-18.md)

Five new families ported with provenance from real public repos (Abu-Ishak
systematic-regime-backtesting, rkohli3/TSMOM + Moskowitz 2011 spec, ConnorsRSI-2 and
Asian-session-breakout documented rule sets; quantgalore cross-sectional momentum
rejected as unportable), plus new engine skills (Wilder ADX, momentum). Every family
hit the same walk-forward gate on the long data:

| Family | TF | OOS trades | WR | Exp | CI (B=2000) | Verdict |
|---|---|---|---|---|---|---|
| connors_rsi2 | D1 | 385 | 68% | +0.54 | [−1.12,+1.99] | FAIL (CI crosses 0) |
| connors_rsi2 | H1 | 3,237 | 61% | −0.08 | [−0.15,−0.02] | FAIL (significantly negative) |
| tsmom | D1 | 187 | 47% | +0.22 | [−4.17,+4.55] | FAIL (CI crosses 0) |
| tsmom | H1 | 1,199 | 40% | −0.15 | [−0.36,+0.06] | FAIL (negative) |
| session_breakout | H1 | 261 | 47% | +0.10 | [−0.40,+0.60] | FAIL (CI crosses 0) |
| adx_donchian | H1 | 782 | 36% | −0.49 | [−0.73,−0.24] | FAIL (reproduces source's own cost finding) |
| bb_rsi_reversion | H1 | 53 | 49% | −0.45 | [−1.14,+0.23] | FAIL (negative) |
| bb_rsi_reversion | D1 | 2 | — | — | — | FAIL (min trades) |

Research-gate PASS: 0 of 8. **Grand total after phase 4: >155 evaluations. 0 passed.**
Sealed 2025-H2 holdout remains unopened.

### Phase 6 — Repo sweep round 2 (2026-12-18, full detail: HUNT_repo_sweep2_2026-12-18.md)

Six more families ported with provenance (QuantifiedStrategies IBS; Street Smarts
Turtle Soup; Williams volatility breakout; Appel MACD cross; Hosoda Ichimoku
tenkan/kijun; published SuperTrend flip). 24 evaluations incl. a 4-pair confirmation
round for every EURUSD-D1-positive: **0 passed**. Decisive: the published IBS equity
edge is significantly negative on EURUSD (clean cross-market disconfirmation); the
close-confirmed volatility-breakout is structurally not Williams' system (6% WR);
trend families (macd/ichimoku/supertrend) reproduce the recurring D1 noise signature —
positive on 58–124-trade D1 samples, zero/negative at H1 scale, scattered across pairs.
Grand total >230 evaluations, 0 passed.

### Phase 5 — Multi-pair sweep ("easier pairs than EURUSD", 2026-12-18, full detail: HUNT_multipair_2026-12-18.md)

Tested the folklore-easy pairs XAUUSD (gold), GBPJPY, AUDJPY, USDCAD (komo135
forex-historical-data, 2012–2022, D1+H1, pair-appropriate conservative costs) with the
same gate: **0 of 56 evaluations passed**. Decisive readings: (1) the pullback family at
scale is zero — GBPJPY H1 1,158 OOS trades land at +0.02p CI [−0.02,+0.06], resolving
the EURUSD-D1 pullback lead as small-sample noise; (2) gold is the hardest pair, not the
easiest — every family significantly negative at real gold costs; (3) connors_rsi2 wins
53–67% of trades everywhere and loses money almost everywhere (win rate ≠ edge);
(4) adx_donchian significantly negative on all four pairs. Grand total >210 evaluations,
0 passed.

## If the user wants to continue (not a recommendation to trade)
- Demo forward-track a frozen `pullback D1` candidate (params: trend 100, rsi 7/40/75,
  atr 14, sl_atr 1.5, rr 3.0, no time stop) for 6-12 months and compare live vs backtest.
- Gather longer/independent D1 data (pre-2000, other brokers) before any re-test.
- Never fund this with real money on the strength of this document.

## Standing caveats
Cost assumptions are unverified; data is third-party; backtests cannot model requotes,
latency, changing spreads, news gaps or execution quality; multiple-testing pressure
across >150 evaluations inflates false positives; a future PASS still requires the
sealed holdout and months of demo forward-testing.
