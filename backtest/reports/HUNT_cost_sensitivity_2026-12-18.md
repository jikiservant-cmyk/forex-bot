# Cost Sensitivity & Unit Correction — 2026-12-18

Two things this note settles: (1) a **units correction** for every prior report,
(2) the cost-sensitivity and cross-pair-pooling experiments that answer "how could
this bot ever be profitable" with numbers.

## Units correction (verdicts unchanged)

The engine's `run()` executes **0.01-lot positions** (`_lots=0.01`, `_contract=100000`
→ 1,000 price units per trade). All prior report figures (phases 1–6) are therefore
P&L **per 0.01-lot (micro) position**. Multiply by 100 for per-standard-lot values.
Every sign, CI crossing, and FAIL/PASS verdict is unaffected (scaling is linear and
CIs scale with their point estimates). Where prior pair reports said "pips", true
price-pips = reported × 100. Verified by hand on individual trades
(e.g. GBPJPY stop trade: 0.39936 JPY/unit × 1,000 units = −399.36 P&L = −39.9 pips ✓).

## Experiment 1 — cost sensitivity (same walk-forward grids at 4 cost levels)

GBPJPY H1, pullback family (1,060 OOS trades per level), expectancy in true pips:

| Cost level | Round-turn cost | Expectancy | CI (B=2000) |
|---|---|---|---|
| Zero | 0 | **+4.0p gross** | [−0.2, +8.0]p — CI low ≈ 0 |
| Institutional | ~0.7p | +3.1p | [−0.7, +7.2]p |
| Raw retail | ~1.9p | +2.8p | [−1.1, +7.0]p |
| Our standard | ~2.5p | +1.0p | [−2.6, +5.4]p |

EURUSD D1 (155 OOS trades, pullback family): **costs barely matter on D1** —
expectancy stays ~+20–23 pips across all four cost levels (RT cost 0→1.3p).
Same for connors_rsi2 D1 (+6.7p gross, 385 trades) and supertrend_flip D1
(+26.6p gross, 80 trades) — all CIs cross zero at **every** cost level.

**Reading**: at H1 frequencies, costs consume 50–75% of the gross edge; at D1,
the blocker is not cost but **statistical power** (58–385 trades with 50–150-pip
stops cannot certify a +10–25 pip mean). No cost level makes any family PASS
the gate, but raw-retail costs keep most of the gross edge intact on H1.

## Experiment 2 — D1 pullback family pooled across 5 pairs (price-pips)

| Pair | OOS trades | Expectancy |
|---|---|---|
| EURUSD | 130 | +14.2p |
| XAUUSD | 51 | **−87.8p** |
| GBPJPY | 58 | **−115.3p** |
| AUDJPY | 50 | −24.7p |
| USDCAD | 40 | +2.1p |
| **Pooled** | **329** | **−31.8p, CI [−62.6, +0.6], MC P(loss) 0.97 → FAIL** |

The EURUSD-D1 pullback lead does **not** transfer: the same family loses badly on
volatile pairs (ATR-sized stops of 100–500 pips on gold/GBPJPY dwarf the take
profits). The lead is EURUSD-D1-specific at best — third independent downgrade
(after the H1 refutation and the connors twin), now best read as an artifact.

## What this means for profitability (summary for the report record)

1. Best remaining gross signals: GBPJPY-H1 pullback (+4p gross, CI low ≈ 0) and
   EURUSD-D1 pullback-family entries (+15–25p gross, wide CI). Nothing proven.
2. Levers, in order: cut all-in RT costs (target ≲1.0p EURUSD / ≲2.0p GBPJPY),
   trade only the gross-positive cells, size small, add swap/carry overlay,
   portfolio-smooth across uncorrelated cells, demo-forward-test 6–12 months.
3. The sealed 2025-H2 holdout remains unopened; nothing here authorizes real money.

## Reproduction

Scripts were scratch (`/tmp/cost_sensitivity*.py`, `/tmp/pooled_d1.py`); the engine
capabilities they used (`walk_forward`, `research_grid`, `CostModel`, stats suite)
are all committed and tested.
