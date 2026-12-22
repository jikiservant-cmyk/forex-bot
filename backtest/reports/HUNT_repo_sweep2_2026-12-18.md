# Repo Strategy Sweep, Round 2 — 2026-12-18

Continuation of "find more strategies in GitHub repos": six more portable families mined
from real sources, ported with provenance, thrown at the identical honest gate.
**0 passed** — including a confirmation round on the four non-EURUSD pairs for every
family that showed a positive EURUSD point estimate. Sealed 2025-H2 holdout unopened.

## Sources and ported rule sets

| Family | Source / provenance | Rules as ported |
|---|---|---|
| `ibs` | [QuantifiedStrategies.com IBS](https://www.quantifiedstrategies.com/ibs-internal-bar-strength/) + IBS+RSI variant | IBS=(C−L)/(H−L) < 0.2 → long; exit first close > previous close; optional SMA200 filter (Loomi variant) and RSI(21)<45 confirm; time stop 3. Published fills at signal-bar close; we fill at next open (the sources themselves flag this fill gap) |
| `turtle_soup` | *Street Smarts*, Connors & Raschke 1995 (documented summaries: proea.app, captain-trading.com, forexmt4systems) | New 20-bar low, prior low ≥4 bars old (approximated by rolling-extreme stability), reclaim close above the old low → long; stop beyond raid wick; exit 3–6 bars (documented edge window) |
| `volatility_breakout` | Larry Williams, *Long-Term Secrets to Short-Term Trading* (1999; trigger 1982) | Close > open + k×prev-range → long (close-confirmed variant; original fills intraday at a stop order), k ∈ {0.25, 0.5}; stop 0.5×range; hold 1–3 bars |
| `macd_cross` | Appel MACD(12,26,9); repo staple (freqtrade/freqtrade-strategies `UniversalMACD`, keithorange collection `AwesomeMacd`/`ADXMomentum` + ~dozens of MACD variants) | Enter on MACD/signal cross with optional EMA200 trend filter; exit on opposite cross; wide ATR crash-stop |
| `ichimoku_cross` | Hosoda Ichimoku standard (tenkan 9 / kijun 26 / senkou B 52); heavily ported in the surveyed collections | Tenkan/Kijun cross with kumo filter (price above/below the span cloud); exit on opposite cross or 30-bar time stop; forward senkou shift NOT applied (documented deviation) |
| `supertrend_flip` | Published SuperTrend formula (Investopedia/TradingView; default ATR 10 × mult 3); repo staple (freqtrade `Supertrend.py` + dozens of variants) | Flip −1→+1 → long at next open, mirrored; exit on opposite flip; line = trailing stop; engine-required take-profit is a documented no-op (100×ATR) |

New engine skills: `macd(fast, slow, signal)`, `supertrend(period, mult)` (both tested).
4-point research grids each; every grid point builds (tested).

## Results — EURUSD (standard costs; D1 2000–2023, H1 2014–2023; $/lot per trade)

| Family | D1: trades / WR / exp / CI | H1: trades / WR / exp / CI | Verdict |
|---|---|---|---|
| ibs | 593 / 43% / **−1.44 / [−2.03,−0.81]** | 4,051 / 39% / **−0.254 / [−0.286,−0.223]** | FAIL — significantly negative on both |
| turtle_soup | 56 / 45% / −0.82 / [−4.18,+2.64] | 559 / 43% / **−0.228 / [−0.386,−0.076]** | FAIL (H1 significantly negative) |
| volatility_breakout | 1,398 / 6% / **−2.28 / [−2.45,−2.13]** | 16,176 / 6% / **−0.445 / [−0.451,−0.437]** | FAIL — catastrophic (see below) |
| macd_cross | 124 / 38% / **+1.74** / [−2.35,+6.25] | 1,174 / 30% / **−0.452 / [−0.608,−0.293]** | FAIL (CI crosses 0 on D1; H1 negative) |
| ichimoku_cross | 58 / 48% / **+2.68** / [−3.17,+8.62] | 632 / 41% / **−0.942 / [−1.26,−0.622]** | FAIL (same pattern) |
| supertrend_flip | 80 / 38% / **+2.53** / [−4.59,+10.9] | 449 / 37% / +0.045 / [−0.479,+0.604] | FAIL (CI crosses 0 both TFs) |

## Confirmation round — D1-positive families on the four other pairs (2012–2022, pair costs, expectancy in price-pips)

| Family | XAUUSD | GBPJPY | AUDJPY | USDCAD |
|---|---|---|---|---|
| macd_cross | 47 tr, +0.51p, CI [−0.29,+1.34] | 46 tr, +0.26p, CI [−0.45,+1.01] | 48 tr, **−0.52p**, MC .97 | 42 tr, −0.30p |
| ichimoku_cross | 33 tr, −0.09p | 31 tr, −0.30p | 42 tr, **−0.48p CI[−0.91,−0.02]** | 29 tr, **−0.58p CI[−1.04,−0.05]** |
| supertrend_flip | 21 tr (min-trades fail) | 28 tr (fail) | 20 tr, −0.79p (fail) | 23 tr, +0.20p (fail) |

No confirmation. The trend-family D1 positives scatter (macd: + on 2 pairs, − on 2) with
every CI crossing zero — the same noise signature as every prior "lead".

## Honest readings

1. **The documented IBS edge does not transfer to FX.** IBS is a published equity-index
   mean-reversion edge (SPY/NQ); on EURUSD it is *significantly negative* on both
   timeframes with thousands of trades. Market structure differs (FX mean-reverts less
   at daily/hourly closes), and our next-open fill is a handicap the sources themselves
   flag. This is a clean, informative disconfirmation of a real published strategy.
2. **The close-confirmed volatility-breakout variant is not Williams' strategy.**
   A 6% win rate means the close-confirmation + short-hold structure only keeps trades
   that also blew through the wide stop; the intraday-stop original cannot be modeled
   faithfully in a next-open-fill engine. Reported as tested — do not read it as a
   verdict on Williams' actual system.
3. **Trend-following families (MACD/Ichimoku/SuperTrend) show the recurring D1
   signature**: positive point estimates on small D1 samples (58–124 trades), zero or
   negative at H1 scale (450–1,200 trades), and scatter across other pairs. After the
   pullback and connors twins, this is the third family class to produce that exact
   pattern — strong evidence the pattern itself is what small-sample noise looks like.
4. **Turtle Soup's failure is informative too**: its published edge window (2–6 bars)
   does not survive next-open fills + conservative costs on H1 FX.

## Counting honestly

24 evaluations this round (>230 across the project). Sealed EURUSD 2025-H2 holdout
remains unopened. No result authorizes real money.

## Reproduction

```bash
# tests: .venv/bin/python -m unittest tests.test_backtest_hunt   # 28 tests
# grids: research_grid('ibs'|'turtle_soup'|'volatility_breakout'|'macd_cross'|'ichimoku_cross'|'supertrend_flip')
# data: same sets as HUNT_multipair (EURUSD hisdata + 4 komo pairs)
```
