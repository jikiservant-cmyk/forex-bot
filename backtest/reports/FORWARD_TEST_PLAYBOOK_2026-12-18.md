# 2026-12-18 — FORWARD-TEST PLAYBOOK (START HERE)

Status: all 28 tested templates closed out at the research gate (0 passes, leads
documented in HUNT reports). The next phase is NOT more backtests and NOT real
money — it is the demo forward test. This is the evidence clock: the tracker
turns "a lead" into "months of real signals matching a frozen expectation".

## What is frozen for tracking (backtest/configs/frozen_candidates.json)

| Candidate | Market | Settings (frozen, do not touch) | Frozen expectation |
|---|---|---|---|
| eurusd_h1_rsi_reversal_2026 | EURUSD 1h | RSI(14), buy <30 / sell >70, exit at 50, no confirm, hard stop 3% | 2433 tr, WR 63.5%, +0.37 pips/tr |
| eurusd_d1_pullback_2026 | EURUSD 1d | trend EMA100, RSI(7) pullback 40→75, ATR stop 2.5, RR 3 | 303 tr, WR 61.1%, +11.05 pips/tr |
| gbpjpy_h1_pullback_2026 | GBPJPY 1h | modal WF train-window selection (2012-2022) | see file |
| xauusd_h1_cci_momentum_2026 | XAUUSD 1h | CCI(20) beyond ±100, exit at 0, stop 3% | 851 tr, WR 34.5%, +35.7 gold-pips/tr |

2026 preview (free evidence, TEST_2026_OOS.md): D1 pullback **+32.4 pips (positive)**,
gold CCI +79.8 gold-pips (3/3 positive years 2024-2026), GBPJPY pullback and RSI
Reversal negative in 2026 — they stay tracked as-is; the log is the judge.

Lead warnings (why these and only these): RSI Reversal is the only catalogue
template positive in BOTH EURUSD eras (thin and cost-sensitive — expect months
with ~0); the D1 pullback is the carry-validated long-bias candidate; GBPJPY is
in as a control. NOTHING here is trade advice; this is an evidence instrument.

## The weekly routine (30 minutes, every weekend)

1. Export candles from Vembit MT5 (each pair/timeframe above):
   History Center (F2) → export CSV, or chart → right-click → Save As.
2. Append them to the pair's tracking CSV (one CSV per pair, e.g.
   backtest/data/eurusd_h1.csv kept current; loader format:
   timestamp,open,high,low,close[,volume]).
3. Run the tracker (from the repo root):

   PYTHONPATH=. python -m backtest.track_cli \
       --csv backtest/data/eurusd_h1.csv \
       --frozen backtest/configs/frozen_candidates.json \
       --candidate eurusd_h1_rsi_reversal_2026 \
       --from 2026-12-18 \
       --log backtest/tracker_logs/signals_2026.jsonl \
       --out backtest/tracker_logs/weekly_rsi_reversal.md

4. Optionally mirror the same candidates as DEMO bots on Vembit (settings in
   the table) so you can watch signals fire live. Demo only.
5. Log anything unusual (news spikes, broker gaps, missed entries) next to the
   week's record. Observations are data.

## Rules (non-negotiable)

- NO real money until this log holds 3 months of forward signals (6 is better —
  that is the bar quoted for "80-85% evidence certainty").
- NO tuning. If a candidate disappoints, we retire it or keep tracking it as-is.
  Changing a frozen parameter restarts the evidence clock at zero.
- Expectancy is reported in price pips per 0.01-lot trade. Compare realized vs
  frozen expectation monthly with track_cli's report; divergence beyond noise
  (e.g. realized exp < -2 pips over 30+ trades vs +0.4 expected) triggers a
  review meeting with the data — not a retune.
- The sealed EURUSD 2025-H2 holdout stays sealed.

## Still pending (blocked on user input)

- BTC/ETH (and XAUUSD) 15m candle export from Vembit + exact crypto fees —
  required to test the crypto-facing templates (VWAP Reversion, ICT family,
  Grid/DCA on BTC) at the user's real market. One sitting once provided.

## What success looks like

Month 3: realized expectancy of the basket near-or-above frozen expectations
with the same win-rate shape → certainty rises (see the tracker evidence
ladder). Month 6: enough signal to discuss a MINIMAL real-money pilot (risk
capital the user can lose entirely), still capped at the disciplined playbook
(broker with negative-balance protection, fixed fractional risk, low costs).
Anything else — more templates, more pairs, bigger size — waits its turn.
