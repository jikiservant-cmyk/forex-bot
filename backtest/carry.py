"""Carry/swap modeling from central-bank policy-rate differentials (BIS data).

Why this exists: the carry (interest-rate differential) is the one documented,
persistent, retail-accessible FX profit source. Holding a high-yield currency
against a low-yield one earns the differential every night the position is held.
This module turns the BIS monthly policy-rate series (see
`backtest/datasets/README.md`) into per-night swap accrual so backtests can
measure how much of a strategy's expectancy is actually carry.

Honest caveats (read before quoting any number from this module):
- Policy rates are a PROXY for broker swap. Real swap adds a broker markup,
  uses the broker's day-count (often 360) and rollover conventions (e.g. the
  triple Wednesday on USD pairs), tracks money-market rates rather than policy
  rates, and is fixed at the broker's discretion. The pure differential is an
  upper bound; use `markup_per_lot_night` to haircut it toward reality.
- The rate at the position's ENTRY date is applied to all held nights (a
  simplification; brokers revalue swap when rates change).
- Before a series starts (JPY begins 2000-08), the earliest known rate is used.
"""
import csv
from dataclasses import dataclass, field
from datetime import datetime

from backtest.costs import CostModel, CostError


class CarryError(Exception):
    pass


def load_policy_rates(path):
    """Load `currency,month,rate_pct` CSV -> {currency: [(date, rate_pct), ...]}."""
    rates = {}
    with open(path, newline='') as handle:
        for row in csv.DictReader(handle):
            month = row['month']
            date = datetime(int(month[:4]), int(month[5:7]), 1)
            rates.setdefault(row['currency'], []).append((date, float(row['rate_pct'])))
    for currency in rates:
        rates[currency].sort()
    if not rates:
        raise CarryError('Empty rates file')
    return rates


def rate_at(rates, currency, date):
    """Policy rate (% p.a.) at `date`: step function over the monthly series.

    Before the series starts the earliest known rate is used (documented
    fallback, e.g. JPY starts 2000-08). Accepts naive or timezone-aware
    datetimes (and date objects): comparison is month-granular.
    """
    series = rates.get(currency)
    if not series:
        raise CarryError(f'No rates for currency {currency}')
    target = date.year * 12 + date.month
    value = series[0][1]
    for point_date, rate in series:
        if point_date.year * 12 + point_date.month > target:
            break
        value = rate
    return value


def differential(rates, base, quote, date):
    """Annual carry fraction for holding long BASE/QUOTE: (base - quote)/100."""
    return (rate_at(rates, base, date) - rate_at(rates, quote, date)) / 100.0


@dataclass(frozen=True)
class CarryCostModel(CostModel):
    """CostModel whose swap accrues from policy-rate differentials at entry.

    swap(side, nights, entry_time): per-night swap per 1.0 lot =
      sign * diff/360 * contract_size + markup_per_lot_night   (quote currency)
    with sign +1 for long, -1 for short. Falls back to the static
    swap_long/short_per_night when no entry_time or no rates are provided.
    """
    base_currency: str = 'EUR'
    quote_currency: str = 'USD'
    rates: dict = field(default_factory=dict)
    markup_per_lot_night: float = 0.0   # quote currency per 1.0 lot per night (haircut)
    day_count: int = 360

    def validate(self):
        super().validate()
        if not self.rates:
            raise CarryError('CarryCostModel requires rates')
        if self.day_count <= 0:
            raise CostError('day_count must be positive')
        return self

    def swap(self, side, nights, entry_time=None):
        if entry_time is None or not self.rates:
            return super().swap(side, nights)
        diff = differential(self.rates, self.base_currency, self.quote_currency, entry_time)
        sign = 1.0 if side == 'long' else -1.0
        per_night = sign * diff / self.day_count * self.contract_size + self.markup_per_lot_night
        return per_night * self.lots * max(0, nights)


def carry_for_pair(rates, pair, markup_per_lot_night=0.0, **overrides):
    """Build a CarryCostModel for a pair string like 'EURUSD' or 'USD/JPY'."""
    key = pair.upper().replace('/', '')
    quote = 'JPY' if key.endswith('JPY') else key[-3:]
    base = key[:-3]
    quote_cur = quote
    return CarryCostModel(base_currency=base, quote_currency=quote_cur,
                          rates=rates, markup_per_lot_night=markup_per_lot_night,
                          **overrides)
