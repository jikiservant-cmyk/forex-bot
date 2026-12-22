# Carry Module + Live Signal Tracker — 2026-12-18

Deliverables from "go on with what u recommend" (tracker + carry module):

## 1. Live signal tracker (`backtest/tracker.py`, `backtest/track_cli.py`)

Frozen-params governance for forward testing. Candidates are frozen in the
committed `backtest/configs/frozen_candidates.json`; the tracker NEVER tunes —
it replays (or follows live-appended) candles through the same engine and logs
every signal as it would have appeared live, comparing realized statistics
against the frozen expectation.

Frozen candidates (both `pullback` family — the modal train-window selection on
GBPJPY converged to the exact same parameters as the EURUSD candidate):

| id | params | frozen expectation (full-history run) | provenance |
|---|---|---|---|
| `eurusd_d1_pullback_2026` | trend 100, rsi 7/40/75, atr 14, sl_atr 2.5, rr 3.0, no time stop | 303 trades, WR 61.1%, **+11.05 pips/trade** | params selected 2000–2013 dev; expectation = 2000–2023 run |
| `gbpjpy_h1_pullback_2026` | identical parameter values | 2,511 trades, WR 57.6%, **−0.06 pips/trade** | modal walk-forward TRAIN selections on 2012–2022 (no lookahead); forward tracking is the OOS test |

Usage (replay today, then keep the CSV updated for live tracking):

```bash
python -m backtest.track_cli --csv backtest/data/eurusd_d1.csv \
  --frozen backtest/configs/frozen_candidates.json \
  --candidate eurusd_d1_pullback_2026 --log signals.jsonl --out tracking.md
```

The JSONL signal log is the growing forward-test record. Reports are labeled
"forward-testing evidence, not trade advice". 7 governance/tracking tests.

## 2. Carry/swap module (`backtest/carry.py` + `backtest/datasets/`)

Real historical data: BIS monthly policy rates 2000–2025 for USD/EUR/GBP/JPY/
AUD/CAD/CHF (2,078 rows, credited to BIS in `backtest/datasets/README.md`),
`CarryCostModel` accrues per-night swap from the pair's policy-rate differential
at entry date; `CostModel.swap` and the engine now pass entry time (base
behavior unchanged). 7 tests including engine integration (verified:
long USDJPY in 2023 accrues the USD−JPY differential nightly).

### Carry-aware evaluation of the frozen candidates (price pips/trade)

| candidate | no swap | static default (−0.5/lot/night) | carry (pure BIS differential) |
|---|---|---|---|
| eurusd_d1_pullback (303 tr, ~12-night avg holds) | +11.67p | +11.05p | **+12.08p (swap +0.42p/trade)** |
| gbpjpy_h1_pullback (2,511 tr, ~1-night holds) | −0.058p | −0.058p | −0.058p (swap +0.000p) |

Honest readings:

1. **Carry is real but it lives in long holds.** The D1 pullback's ~12-night holds
   capture +0.42 pips/trade of pure differential (a +1.0 pips/trade swing versus
   the pessimistic static swap assumption we had been using). Real broker swap
   would haircut this (markup, day-count, rollover conventions) — treat as an
   upper bound. **H1 holds accrue ≈ nothing** — carry cannot rescue H1 strategies.
2. Carry does not flip any verdict: the D1 candidate was already +11p gross of
   swap and its CI still crosses zero; carry widens the point estimate, not the
   certainty.
3. Side asymmetry worth noting (NOT acted on — selection would need its own
   validation): EURUSD D1 pullback longs earned +29.2p/trade (171) while shorts
   lost −11.0p/trade (132) over 2000–2023.
4. A dedicated carry STRATEGY (hold positive-carry pairs for weeks/months, TA
   only for timing) is the natural next research question: our infrastructure
   can now test it honestly.

## Reproduction

```bash
.venv/bin/python -m unittest tests.test_backtest_tracker tests.test_backtest_carry
python -m backtest.track_cli --csv ... --frozen backtest/configs/frozen_candidates.json
# carry evaluation used run() with carry_for_pair(RATES, pair, **frozen costs)
```
