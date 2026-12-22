# Multi-Pair Sweep — "easier pairs than EURUSD" — 2026-12-18

Question from the user: *can we test on a pair which isn't so hard to get money from?*
Answer: tested the folklore "easier" pairs — **XAUUSD (gold), GBPJPY (the beast), AUDJPY,
USDCAD** — with the identical honest gate. **Nothing passed. 0 of 56 evaluations.**
Sealed 2025-H2 holdout (EURUSD) remains unopened.

## Data

Source: [komo135/forex-historical-data](https://github.com/komo135/forex-historical-data)
(third-party compiled MT5 history, `Date,open,high,low,close,tick_volume`, prices in MT5
points normalized per pair: JPY-quoted ÷1000, XAUUSD ÷100, others ÷100000 — verified
against known 2012 price levels). Coverage per pair: **D1 2,400 bars (2012-11→2022-03),
H1 57,600 bars (2012-05→2022-03)**. Converter dropped 0 corrupt rows; strict loader
accepts all files. Caveats: timestamps are broker-server time (assumed UTC; likely EET,
which shifts `session_breakout` hours by 2–3h — no effect on other families); data
provenance is not Dukascopy-grade; P&L for non-USD-quoted pairs is in quote currency.

## Costs (per pair, ECN-style, in quote currency; conservative vs EURUSD defaults)

| Pair | spread | slippage/side | commission/lot RT | note |
|---|---|---|---|---|
| XAUUSD | 0.25 USD/oz | 0.10 | 7,000 (=$7 per 100oz lot) | engine unit = 100k oz = 1,000 gold lots |
| GBPJPY | 0.010 (1.0 pip) | 0.002 | 1,050 JPY (≈$7) | FX standard lot = 100k base |
| AUDJPY | 0.008 (0.8 pip) | 0.002 | 1,050 JPY (≈$7) | |
| USDCAD | 0.00015 (1.5 pip) | 0.00002 | 9.5 CAD (≈$7) | |

Expectancies below are **price-pips per trade** (net of costs). Gate: ≥30 OOS trades AND
expectancy>0 AND bootstrap CI (B=2000) low>0 AND MC P(terminal loss)<0.5. Walk-forward,
5 splits, min_train_trades=6, mid-bar fills, next-bar-open entry, gaps included.

## Results — D1 (2,400 bars, 5 splits)

| Family | XAUUSD | GBPJPY | AUDJPY | USDCAD |
|---|---|---|---|---|
| ema_cross | 30 tr, −0.49p | 31 tr, −0.88p | 32 tr, −0.36p | 24 tr, +0.20p |
| ema_cross_regime | 7 tr, +0.61p | 14 tr, −1.08p | 14 tr, −0.57p | 8 tr, +0.52p |
| donchian | 32 tr, −0.59p | 31 tr, −0.54p | 31 tr, −0.07p | 36 tr, −0.38p |
| squeeze | 23 tr, **−1.61p CI[−2.68,−0.36]** | 22 tr, −0.89p | 27 tr, −0.23p | 18 tr, +1.39p MC(.05) |
| pullback | 57 tr, **−1.08p CI[−1.70,−0.41]** | 62 tr, −0.49p | 57 tr, −0.14p | 52 tr, −0.27p |
| pullback_ext | 47 tr, −0.83p | 49 tr, −1.23p | 45 tr, −0.53p | 40 tr, +0.02p |
| connors_rsi2 | 100 tr, WR 64%, −0.25p | 95 tr, WR 60%, +0.12p | 100 tr, WR 64%, +0.01p | 93 tr, WR 67%, −0.02p |
| tsmom | 66 tr, −0.06p | 55 tr, +0.46p | 82 tr, −0.33p | 59 tr, +0.24p |
| bb_rsi_reversion | 0 tr | 0 tr | 0 tr | 0 tr |

All FAIL. Near-misses: USDCAD squeeze (18 trades — under the 30-trade minimum despite
MC P(loss) 0.05; the squeeze family was refuted on EURUSD H1 with 87 trades, so the prior
is bad), GBPJPY tsmom (+0.46p, CI crosses zero).

## Results — H1 (57,600 bars, 5 splits; ~1,000–3,000 OOS trades per cell)

| Family | XAUUSD | GBPJPY | AUDJPY | USDCAD |
|---|---|---|---|---|
| pullback | 1,230 tr, WR 53%, **−0.05p CI[−0.08,−0.02]** | 1,158 tr, WR 59%, **+0.02p CI[−0.02,+0.06]** | 1,211 tr, **−0.03p CI[−0.06,−0.01]** | 1,215 tr, −0.00p CI[−0.03,+0.02] |
| pullback_ext | 1,091 tr, **−0.06p CI[−0.10,−0.02]** | 1,069 tr, +0.01p | 1,025 tr, **−0.03p CI[−0.06,−0.00]** | 1,143 tr, −0.01p |
| adx_donchian | 569 tr, **−0.10p CI[−0.17,−0.04]** | 609 tr, **−0.11p CI[−0.18,−0.05]** | 650 tr, **−0.08p CI[−0.12,−0.03]** | 641 tr, **−0.08p CI[−0.12,−0.04]** |
| session_breakout | 165 tr, **−0.13p CI[−0.20,−0.04]** | 122 tr, −0.04p | 88 tr, −0.02p | 91 tr, −0.05p |
| connors_rsi2 | 2,984 tr, WR 53%, **−0.04p CI[−0.05,−0.03]** | 3,031 tr, WR 63%, −0.01p | 2,997 tr, **−0.01p CI[−0.02,−0.01]** | 3,020 tr, **−0.02p CI[−0.03,−0.01]** |

All FAIL. Key readings:

1. **The pullback family at scale is zero.** GBPJPY H1 — 1,158 OOS trades, the largest
   sample the family has ever had — lands at +0.02 pips with CI [−0.02,+0.06]. That is
   the direct answer to the lingering EURUSD-D1 pullback lead: at high frequency the
   family is a coin flip minus costs, exactly as the EURUSD H1 pooled sample showed.
2. **Gold is the hardest pair of all, not the easiest.** Every family is significantly
   negative on XAUUSD H1 at conservative gold costs (spread+slippage ≈ $35/100oz lot RT).
   "Gold trends more" is true and *still* doesn't pay: the trends cost more to trade
   than they deliver at these rules' win rates.
3. **connors_rsi2 wins 53–67% of trades on every pair and loses money on almost all of
   them** — a textbook demonstration that win rate without payoff ratio is meaningless.
4. **adx_donchian is significantly negative on all four pairs** (its second independent
   refutation after EURUSD).

## Counting honestly

That is **56 evaluations here, >210 across the whole project**. At a 5% false-positive
rate, ~10 "significant" results would be expected by chance across that many tests —
which is precisely why every result above is judged by the gate, why the EURUSD 2025-H2
holdout is sealed, and why no result here authorizes real money.

## Reproduction

```bash
# converted data (gitignored): backtest/data/{xauusd,gbpjpy,audjpy,usdcad}_{d1,h1}_komo_2012_2022.csv
# grids: research_grid(family) for all 10 families (ema_cross/ema_cross_regime grids added in this phase)
# tests: .venv/bin/python -m unittest tests.test_backtest_hunt
```
