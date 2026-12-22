# Datasets

## policy_rates_bis_monthly_2000_2025.csv

Monthly central-bank policy rates (% per year) for USD, EUR, GBP, JPY, AUD, CAD,
CHF, January 2000 – December 2025, extracted from the **Bank for International
Settlements** central bank policy rates series (dataflow WS_CBPOL) via the
[datasets/central-bank-policy-rates](https://github.com/datasets/central-bank-policy-rates)
mirror (Euro area reported by BIS as `XM`).

Please credit the Bank for International Settlements when using this data.

Used by `backtest/carry.py` to approximate FX swap (carry) accrual from policy-rate
differentials. **This is a proxy**: real broker swap adds a markup, uses the broker's
own day-count and rollover conventions (e.g. triple Wednesday on USD pairs), and is
fixed at the broker's discretion. Treat carry results as directional evidence, not
broker-accurate swap forecasts.
