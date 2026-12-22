# 2026-12-18 — DESK STRATEGY PORTS: ICT Silver Bullet + EMA Trend Cross

Scope: the two strategies with full settings panels (user asked for these first, the
remaining ~28 "net time"). Full research grids per the documented ranges, multiple
datasets, the standard gate (walk-forward OOS + bootstrap CI B=2,000 + Monte Carlo
2,000 runs), plus frozen-params validation on untouched data per protocol. Honesty
constraints: EURUSD M15 data used only through 2025-06-30; **sealed 2025-H2 holdout
stays unopened** (see verdict below — it was NOT earned).

## What was built (78 tests green at commit)

- `backtest/strategies.py`: **`EmaTrendCross`** (`ema_trend_cross`) — fast/slow EMA cross
  entries, optional 200-EMA trend filter, **percent-based stop** (`stop_pct` % of close,
  the MQL panel's "Stop Loss %"), percent TP or a far no-op target (exits on opposite
  cross). **`IctSilverBullet`** (`ict_silver_bullet`) — NY killzone windows (am/pm/london/
  all, manual EST/EDT math documented), FVG detection with displacement + min-gap ATR
  gates, first-gap-per-window-per-day slot, edge/middle entry, retest-within-N-bars
  trigger (decision at touch bar → fills next open, engine-native semantics), stop =
  pattern extreme ∓ stop_buffer×ATR, liquidity (nearest confirmed swing ≥1R) or RR
  target, optional 16:00-NY session close. Bias filters: last_sweep / trend_ema / both.
- `backtest/costs.py`: **`PctCostModel`** — percentage-of-price spread/slippage and
  notional-based commission (for crypto, where fixed-pip costs are wrong across a
  4k→60k price regime).
- `backtest/data/`: `btcusdt_d1_2017_2021.csv`, `ethusdt_d1_2017_2021.csv`
  (CyberPunkMetalHead/crypto-performance-tracker, 1,445 bars each 2017-08..2021-07;
  header mislabeled — verified true column order open,high,low,close by OHLC
  invariants before use), and `eurusd_d1_2024_2025h1_from_m15.csv` (resampled from
  the Dukascopy M15, sealed slice excluded).

## Methodology note discovered during forensics (affects ALL past reports)

`walk_forward` allocates `test_len = n // (2·n_splits+1)` with windows starting at
bar 0, so each run's OOS pool covers only the FRONT `(n_splits+2)/(2·n_splits+1)` of
the dataset (~64% for 5 splits; e.g. "EURUSD D1 2000-2023" 5-split OOS trades are
really 2004-12..2015-07). Every experiment to date used the same allocator, so
cross-experiment comparisons hold, but earlier report ranges overstated OOS date
coverage. Correction logged here; allocator unchanged (changing it would break
comparability). Silver lining: the untouched TAILS are genuine frozen-validation data.

## Results — EMA Trend Cross (grid 12 pts: (12,26)/(21,55)/(50,200) × trend {0,200}
× stop_pct {0.5, 2.0}, 5-split WF, standard costs unless noted)

| Dataset | OOS trades | WR | exp (price pips) | CI (95%) | MC P(loss) | Gate |
|---|---|---|---|---|---|---|
| EURUSD D1 2000-2023 (OOS 2004-15) | 48 | 37.5% | **+151.6** | **[+20.8, +315.2]** | 0.01 | **PASS** |
| EURUSD H1 2014-2023 | 330 | 29.4% | −3.2 | [−9.2, +3.4] | 0.83 | fail |
| EURUSD M15 2024-01..2025-06 | 195 | 30.8% | +0.5 | [−3.4, +4.6] | 0.42 | fail |
| XAUUSD D1 2012-2022 | 30 | 16.7% | −2.1 | [−52, +58] | 0.56 | fail |
| XAUUSD H1 2012-2022 | 172 | 26.7% | −5.6 | [−30.2, +22.6] | 0.69 | fail |
| BTCUSDT D1 (PctCostModel) | 9 | 11% | +27.3 | [−204, +459] | 0.35 | fail |
| ETHUSDT D1 (PctCostModel) | 0 | — | — | — | — | no trades |

**This is the project's first research-gate PASS at standard costs** (CI excluding
zero on walk-forward OOS). Forensics before celebration:

- Payoff is classic trend-following fat-right-tail: 30 losses avg −102p, 18 wins avg
  +574p, biggest +2,599p/+1,446p; top-3 trades = 69% of total; **leave-one-out means
  stay +99..+161p** (not one lucky trade).
- Params chosen per window drifted ((21,55,200,2.0) → (12,26,200,0.5)); modal set
  (12, 26, trend_ema 200, stop_pct 0.5) frozen for validation.

### Frozen validation on untouched data (per protocol — no selection ever touched these)

| Dataset | trades | WR | exp | CI | MC P(loss) | Verdict |
|---|---|---|---|---|---|---|
| EURUSD D1 TAIL 2015-07..2023-12 | 33 | 27% | +19.8 | [−26.1, +74.2] | 0.25 | positive but unconfirmed |
| EURUSD D1 2024-2025H1 (Dukascopy) | — | — | — | — | — | 620-bar warmup > 463 bars: untestable |
| GBPJPY D1 2012-2022 | 34 | 12% | −36.2 | wide | 0.93 | negative |
| AUDJPY D1 2012-2022 | 34 | 12% | −17.9 | wide | 0.93 | negative |
| USDCAD D1 2012-2022 | 31 | 16% | −6.1 | [−55.8, +62.3] | 0.62 | negative |

**Frozen validation FAILED**: the untouched EURUSD tail keeps the direction (+19.8p)
but at 1/7 the magnitude with a CI crossing zero, and all three cross-pairs are
negative at 12-16% WR. Interpretation: an EURUSD-D1 2004-2015 era trend-riding
phenomenon (the 2014-15 USD bull is in-window), NOT a portable edge. Per protocol
**the sealed 2025-H2 holdout was NOT opened** — the candidate didn't survive
validation, and the holdout is the last bullet for a stronger future candidate.

## Results — ICT Silver Bullet (grid 6 pts: bias {last_sweep, trend_ema, both} ×
entry {edge, middle}, window am, 5-split WF, standard costs)

| Dataset | OOS trades | WR | exp | CI | MC P(loss) | Gate |
|---|---|---|---|---|---|---|
| EURUSD H1 2014-2023 | 3 | 33% | +0.2 | [−5.5, +10.1] | 0.40 | fail (3 trades) |
| EURUSD M15 2024-01..2025-06 | 6 | 50% | −5.1 | [−13.0, +2.5] | 0.88 | fail |
| XAUUSD H1 2012-2022 | 31 | 45% | −9.0 | [−23.6, +3.3] | 0.91 | fail |

**FAIL everywhere.** Structural note: on H1 the AM window is one bar/day and the
16:00-NY close forces same-day retests, so signals are near-zero (3-6 trades); at M15
the setup is also very restrictive (first gap per window per day + retest ≤20 bars).
Gold H1 — where the sample was largest — is decisively negative. The strategy as
specified is (a) too rare at our timeframes to certify and (b) negative where
measurable. XAUUSD H1 carries the broker-server-time caveat (±2-3h window shift).

## Bugs/decisions locked (tests cover each)

- Displacement gate uses the MIDDLE candle (c2) of the 3-candle pattern (docs say
  "impulse leg"); FVG = c3.low > c1.high (bull). Stop level is NOT defined by the
  panel docs — interpretation: pattern extreme ∓ stop_buffer×ATR (grid-tested).
- retest → Decision at the touch bar → fills at next open (engine-native; matches the
  platform's "FVGs initiate when price revisits").
- 16:00-NY session close fills one bar late (engine stop semantics) — documented.
- 'last_sweep' bias: latest sweep of lows→bullish-only; no sweep→no trade.
- Commission math: engine calls `commission()` once per closed trade; `PctCostModel`
  accrues notional both sides and resets per call.

## Bottom line (honest)

- **EMA Trend Cross: strongest candidate in the project so far — and still NOT
  confirmed.** First-ever gate PASS, but the frozen validation shows an era-bound
  EURUSD-D1 phenomenon. Not tradeable as-is. If EURUSD-D1-trend is a real persistent
  bias (consistent with the long-only finding), the honest next step is 12+ months of
  live tracker evidence on it, not more grids.
- **ICT Silver Bullet: dead at our data/timeframes** — too rare to certify, negative
  where measurable. If the platform runs it at 15m on BTC/ETH/XAUUSD, the fastest path
  to a real evaluation is a Vembit MT5 export of those 15m candles (we have none
  intraday; GitHub hunt exhausted).
- No holdout opened. 78 tests green.
