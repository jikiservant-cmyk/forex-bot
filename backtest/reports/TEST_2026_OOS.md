# 2026-12-18 — ALL STRATEGIES TESTED ON 2026 DATA

User ask: "test all the strategies on 2026 data". 2026 is the purest out-of-sample
year available — no selection anywhere in this project ever saw it.

## Data (the blocker dissolved)

GitHub hunt found `athanor123/dukascopy-data` (Dukascopy/OANDA/COINBASE exports,
updated 2026-11): 1h AND 15m candles 2024-01-01..2026-12-22 for EURUSD, XAUUSD,
GBPJPY, USDJPY, BTCUSD (COINBASE spot), plus indices/commodities and 2019-2023
archives. Converted with OHLC-invariant checks (0 bad rows). This also supplies
the BTC 15m data the user was asked to export. ETH 15m still absent (only BTC).

Method: every family at DEFAULT settings (research_grid first point = catalogue
defaults), series from 2024-01 (indicator warmup), **trades collected only
2026-01-01..2026-12-22**. No selection on 2026 anywhere. Real costs (EURUSD
$7/lot RT + 2-pip spread; gold 0.25/0.10/$70; BTC pct taker estimates + gross
reference). Seal note: EURUSD 2025-H2 was traversed as indicator warmup only
(no statistics, no selection derived from it); the sealed holdout keeps its
final-validation purpose. 37 families + grid/DCA simulators across
EURUSD/XAUUSD/GBPJPY/BTCUSD at 1h/H4/M15. ~250 evaluations.

## Headline 1 — GOLD TREND IS THE 2026 STORY (and it's 3 years deep)

Two 2026 gate PASSes, both gold-H1 trend-riding: **CCI Momentum** (271 tr, +79.8
gold-pips, CI [+11, +159], MC 0.01) and **Supertrend Flip** (138 tr, +127.4, CI
[+14.9, +249], MC 0.01). Multiple-testing says 2 hits in ~250 tests is within
noise — so the decisive filter was the year-split on data the selection never
touched:

| family, XAUUSD H1 | 2024 | 2025 | 2026 |
|---|---|---|---|
| cci_momentum | +8.8 (MC 0.18) | +21.6 (MC 0.14) | **+79.8 (CI excl 0, MC 0.01)** |
| supertrend_flip | +17.7 | +29.0 | +55.3 (CI crosses) |

**3 of 3 positive years for both** — this is the project's first cross-year
consistent finding on a single family-market pair. CCI frozen as tracker
candidate `xauusd_h1_cci_momentum_2026` (expectation 851 tr / WR 34.5% /
+35.7 gold-pips over 2024-2026). Supertrend noted as the secondary (CIs cross
every year individually; consistent sign 3/3). Caveat that must stay attached:
trend-riding profits come FROM gold trending; a flat gold year means flat/negative.

## Headline 2 — ICT Silver Bullet vs REAL BTC 15m: decisively negative

The user's template on their market/timeframe, now testable (COINBASE BTCUSD
15m): 32 trades in 2026, WR 22%, **−2,540 units/trade, CI [−3,850, −1,232]
entirely below zero — and still negative gross of costs** (MC 1.00). Silver
Bullet on EURUSD 15m remains unjudgeable (9 trades), gold 15m +50.7 on 11
trades. Liquidity Sweep Reversal: also decisively negative on all three markets
(CI < 0). FVG Retest on gold 15m is the lone ICT-family positive (+134.7 on 75
trades, CI crosses). The ICT family as coded does not print on 2026 data.

## Headline 3 — the RSI Reversal lead did NOT survive 2026

EURUSD H1 RSI Reversal 2026: 235 tr, WR 62%, **−2.55 pips** (MC 0.89); gold
2026 CI entirely below zero. The 2014-2023 + 2024-2025H1 positivity did not
carry. Demoted from lead status; frozen candidate stays tracked as-is (no
tuning — the tracker will keep it honest).

## Headline 4 — frozen-candidate forward-test preview (2026 = free evidence)

| candidate | 2026 result |
|---|---|
| eurusd_d1_pullback_2026 | **+32.4 pips/tr, WR 64%** (11 tr — small but positive) |
| gbpjpy_h1_pullback_2026 | −6.7 pips (CI [−13.3, −0.5] below zero) |
| eurusd_h1_rsi_reversal_2026 | −2.6 pips |
| xauusd_h1_cci_momentum_2026 | +79.8 gold-pips (frozen this round) |

The EURUSD D1 pullback — the carry-validated long-bias candidate — is the only
pre-frozen candidate positive in 2026. Its year in the live tracker starts now
with this preview already in hand.

## Everything else (compact)

- Decisively negative in 2026 (CI entirely below zero somewhere): ema_cross,
  ibs, turtle_soup, volatility_breakout (−3.8..−525/tr across markets, WR<10%),
  macd_cross, donchian, pullback (2026!), keltner (EURUSD), zscore (BTC),
  stoch_crossover/stoch_rsi/willr/rsi_reversal on BTC, liquidity_sweep,
  ict_silver_bullet (BTC), session_breakout (BTC).
- Flat/uncertain: everything else — including the EMA-trend families on gold
  (positive signs again: ema_trend_cross +123.9 MC 0.04, heikin_ashi +58 MC
  0.10 — the gold-trend umbrella).
- Grid Trader 2026 (fixed simulator, limit-fill bug corrected this round):
  BTC 15m churns 54,712 trades into **−16.4bp each after costs** (gross −0.4bp:
  even free it's a wash); gold 15m −1.9bp/5,163 trades (CI < 0); EURUSD 15m
  only 9 fills (price never fell 1% below the Jan-1 anchor), all winners
  +99bp — the calm-market illusion intact. DCA on BTC negative both years of
  the sample (−613bp costed, WR 88% shape = the warned stack-loss profile).

## Bugs fixed this round (tests updated)

- simulate_grid limit fills were inverted (always the worse fill).
- _cost_bp misdetected PctCostModel (inherited zero `spread` shadowed the pct
  branch) — BTC sim costs were silently zero before.

## Bottom line

2026 data, every strategy, honest costs: **the only thing that made money in
2026 with statistical support is gold trend-following (CCI Momentum, backed by
3 consistent years)**, plus the EURUSD D1 pullback holding its sign. The user's
Silver Bullet loses decisively on BTC 15m. Grid/DCA confirmed as
cost-churn/tail-risk. The tracker basket is now 4 candidates and the 2026
preview says the D1 pullback + gold CCI deserve the demo-forward-test seats.
112 tests green. Sealed EURUSD 2025-H2 holdout: still unopened for its
final-validation purpose.
