"""Cost and execution assumptions. Every value here is an assumption that must
be verified against the real broker account; defaults are placeholders, not
measured Exness conditions.
"""
from dataclasses import dataclass


class CostError(Exception):
    pass


@dataclass(frozen=True)
class CostModel:
    spread: float = 0.00008            # full round-trip spread in price units (0.8 pip EURUSD)
    slippage: float = 0.00002          # per side, in price units
    commission_per_lot_round_turn: float = 7.0   # account currency per 1.0 lot round turn
    swap_long_per_night: float = -0.5  # account currency per 1.0 lot per night; negative = pay
    swap_short_per_night: float = -0.5
    contract_size: float = 100000.0
    lots: float = 0.01
    digits: int = 5

    def validate(self):
        if self.spread < 0 or self.slippage < 0:
            raise CostError('Spread and slippage must be non-negative')
        if self.commission_per_lot_round_turn < 0:
            raise CostError('Commission must be non-negative')
        if self.contract_size <= 0 or self.lots <= 0:
            raise CostError('Contract size and lots must be positive')
        if type(self.digits) is not int or not 0 <= self.digits <= 10:
            raise CostError('Invalid digits')
        return self

    def round(self, price):
        return round(price, self.digits)

    def buy_fill(self, mid):
        """Buy executes at the ask: mid + half spread + slippage."""
        return self.round(mid + self.spread / 2 + self.slippage)

    def sell_fill(self, mid):
        """Sell executes at the bid: mid - half spread - slippage."""
        return self.round(mid - self.spread / 2 - self.slippage)

    def money(self, price_difference):
        return price_difference * self.lots * self.contract_size

    def commission(self):
        return self.commission_per_lot_round_turn * self.lots

    def swap(self, side, nights, entry_time=None):
        per_night = self.swap_long_per_night if side == 'long' else self.swap_short_per_night
        return per_night * self.lots * max(0, nights)


@dataclass(frozen=True)
class PctCostModel(CostModel):
    """Percentage-of-price costs for instruments whose fees are quoted in bps
    (crypto venues: taker fee bps, fractional spreads). Prices move through
    large regimes (BTC $4k->$60k), so constant absolute spreads would be wrong
    by an order of magnitude across the sample; every fill is charged
    `spread_pct + slippage_pct` of the fill price and commission is
    `commission_pct` of both notionals (round turn).

    The accumulator for commission is mutated via object.__setattr__ (frozen
    dataclass); it resets every time commission() is called, which the engine
    does exactly once per closed trade after both fills.
    """
    spread_pct: float = 0.0002      # round-turn fraction of price (0.02%)
    slippage_pct: float = 0.0002    # per side, fraction of price
    commission_pct: float = 0.0005  # round turn, fraction of notional (0.05%)

    def validate(self):
        if self.spread_pct < 0 or self.slippage_pct < 0 or self.commission_pct < 0:
            raise CostError('Percentage costs must be non-negative')
        return self

    def _track(self, price):
        acc = getattr(self, '_notional_acc', 0.0)
        object.__setattr__(self, '_notional_acc',
                           acc + price * self.lots * self.contract_size)

    def buy_fill(self, mid):
        fill = self.round(mid * (1 + self.spread_pct / 2 + self.slippage_pct))
        self._track(mid)
        return fill

    def sell_fill(self, mid):
        fill = self.round(mid * (1 - self.spread_pct / 2 - self.slippage_pct))
        self._track(mid)
        return fill

    def commission(self):
        acc = getattr(self, '_notional_acc', 0.0)
        object.__setattr__(self, '_notional_acc', 0.0)
        return self.commission_pct * acc
