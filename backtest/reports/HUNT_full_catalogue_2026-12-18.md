# 2026-12-18 — FULL CATALOGUE PORT & TEST (26 templates)

Scope: the user's complete bot catalogue — the remaining templates after ICT Silver
Bullet + EMA Trend Cross (reported in HUNT_desk_strategies_2026-12-18.md). All 24 new
templates ported to their documented defaults, catalogue-mapped onto existing families
where the rule matched (Channel Breakout = donchian 20/10, Bollinger Squeeze = squeeze
+ 'tightest' mode, Session Range Breakout = session_breakout(2h UTC window), MACD
Momentum/Confluence = macd_cross + zero_filter/rsi_gate, EMA 9/21 + Golden Cross =
ema_trend_cross grid points), Supertrend Flip put through the same gate for the first
time. Multi-position templates (Grid Trader, DCA Accumulator) got faithful standalone
simulators (the engine is single-position with no limit orders); their P&L is in basis
points of position notional. Standard gate everywhere: 5-split walk-forward OOS,
bootstrap CI (B=2,000), Monte Carlo (2,000 runs), min 30 trades. 112 tests green.

Interpretation flags (catalogue text is underspecified; each is a documented reading,
covered by tests in tests/test_backtest_templates.py): Triple EMA exits when the stack
breaks; PSAR flips are direction changes; Ichimoku exits when close returns inside the
cloud; Heikin Ashi streak default 3, exit on opposite colour; ATR Volatility Breakout
uses a chandelier trail; RSI Reversal exits through the 50 line; Williams %R trend =
close vs SMA50, exit at -50; Stoch/StochRSI exit at the 50 line; FVG Retest uses the
3-candle imbalance (same gap definition as Silver Bullet) with the catalogue percent
stop; Sweep+Structure+FVG breaks the MOST RECENT confirmed swing; killzones for
Liquidity Sweep = London 07:00-10:00 / NY 12:00-15:00 UTC. Grid = fixed ladder anchored
at the first close, levels re-arm after each fill; DCA = equal tranches on schedule/dip,
stack closed at +2%/-20% of average entry.

Data: EURUSD H1 2014-2023 + H1/H4 2024-01..2025-06 (resampled from the Dukascopy M15,
sealed 2025-H2 excluded), XAUUSD H1/H4 2012-2022 (server-time caveat), EURUSD M15
2024-01..2025-06 for the 15m templates. Costs: EURUSD {2 pips spread, 2 slippage, $7
RT/lot}; XAUUSD {0.25/0.10/$70}. Crypto 15m still unavailable (Vembit export pending).

## Results — NOTHING PASSES. 0 of 26 templates through the gate.

### Group summaries (OOS pooled per dataset; exp in price pips/trade)

Trend following (1h): Triple EMA −1.0/−4.8/−4.1 (EURUSD'14/24, gold) | ADX Filter
−1.9/−11.7/−4.7 | Custom Rules example −1.7/−5.0/−5.1 | EMA Cross/Golden Cross
(catalogue defaults 9/21+50/200, stops 2-5%) −7.0/−10.1/−3.2 | Supertrend Flip
+0.5/−3.2/−2.1 | Parabolic SAR (4h) −2.9/−10.7/−6.7 | Ichimoku Cloud Breakout (4h)
−3.8/−17.6/+11.4 (gold CI [−16,+40], MC 0.22 — weak) | Heikin Ashi (4h) −2.0/−6.0/−6.0.

Breakouts/volatility (1h): Keltner −1.8/−2.2/−5.3 (CI < 0 on two) | ATR Volatility
Breakout −2.5/−2.1/−3.5 | Bollinger Squeeze −4.9/−6.3/−11.9 (CI < 0 everywhere) |
Channel Breakout −4.6/−6.0/−12.1 (CI < 0 everywhere) | Session Range Breakout (15m)
−0.5 (39 trades).

Mean reversion (1h/15m): **RSI Reversal +1.5/+4.3** (WR 63%/69%, MC 0.11/0.03 —
CIs cross zero; gold −4.2) | Z-Score Reversion −1.3/−0.6/−5.2 (CI < 0) | Bollinger
Mean Reversion (15m) −0.8 (WR 65%, 905 trades — high-WR-negative shape) | VWAP
Reversion (15m, FX proxy) −1.7 (93 trades).

Momentum (1h): CCI −2.7/−4.6/−3.3 (CI < 0) | ROC +0.9/−3.0/−2.8 | Williams %R
Pullback **+1.5** (WR 67%, MC 0.11, 2014 era; −0.9 in 2024) | Stochastic Crossover
−1.0/−0.7/−5.0 (CI < 0) | Stoch RSI −0.1/−0.3/−3.6 | MACD Momentum/Confluence
−4.5/−3.0/−5.7 (CI < 0).

ICT style (15m): Liquidity Sweep Reversal −0.5 (95 OOS trades) | FVG Retest — 7-8
signals in 18 MONTHS full-sample (0 OOS after WF trade minimums) | Sweep+Structure+FVG
— 11 signals in 18 months. Both structurally too rare to certify on our data.

High risk (multi-position simulators, bp of notional): **Grid Trader +86 bp/trade on
EURUSD M15 2024-2025H1 — 22 trades, 100% WR, CI [78,+92]** but this is the classic
grid short-volatility profile: steady range income booked while the 10%-per-level tail
(a sustained fall) never triggered in the window. NOT an edge; range-market income with
unrealized tail risk. | DCA Accumulator EURUSD H1: 18 stacks, 89% WR, **−188 bp mean**
(the −2035 bp losing stack is exactly the catalogue's own warning); XAUUSD +358 bp CI
crossing; 2024 EURUSD +1096 bp on 4 stacks.

### Leads (no pass, ranked)

1. **RSI Reversal on EURUSD H1** — positive on both EURUSD eras (2014-23: +1.48p,
   894 trades; 2024-25H1: +4.30p, 138 trades, MC P(neg) 0.03), high WR, fails on gold.
   Consistent with the standing EURUSD-mean-reversion finding. CIs cross zero — a
   lead, not proof. Cost-sensitive (spread 2 pips on a ~2-pip edge).
2. Williams %R Pullback EURUSD H1 2014 era (+1.54p, WR 67%) but negative in 2024 —
   not consistent across eras.
3. Ichimoku Cloud Breakout gold H4 (+11.4p, 217 trades) — CI crosses, one market only.

### Answer to "can they make dollars"

Not proven for any of the 26 at catalogue defaults with real costs. The grid's
"100% win rate" is the illusion the catalogue itself labels high risk. The honest
positive remains: EURUSD mean reversion (now with RSI Reversal as a second data point),
which the tracker exists to validate live. Crypto 15m (the user's actual market for
the ICT family) remains untested pending the Vembit export — several templates
(VWAP Reversion is crypto-only, ICT family defaults 5m/15m) are aimed there.

Sealed 2025-H2 holdout: unopened. 112 tests green.
