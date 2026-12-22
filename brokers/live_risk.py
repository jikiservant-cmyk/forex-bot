"""Fail-closed real entry snapshot checks, NOT an account-wide loss guarantee."""
import os
import re
from decimal import Decimal, InvalidOperation
from brokers.exness_demo import ExnessError


def number(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,20}(?:\.[0-9]{1,10})?', value):
        raise ExnessError('Invalid risk input')
    try:
        result = Decimal(value)
        if not result.is_finite(): raise ValueError
        return result
    except (InvalidOperation, ValueError):
        raise ExnessError('Invalid risk input') from None


def check_account_snapshot(snapshot, settings=None):
    """Check observed account equity and margin against explicit policy."""
    cfg = os.environ if settings is None else settings
    try:
        floor = number(cfg.get('LIVE_MIN_EQUITY'))
        free_floor = number(cfg.get('LIVE_MIN_FREE_MARGIN'))
        max_margin = number(cfg.get('LIVE_MAX_MARGIN_PERCENT'))
        if floor <= 0 or free_floor <= 0 or not Decimal('0') < max_margin <= Decimal('100'):
            raise ExnessError('Invalid risk policy')
        if not isinstance(snapshot, dict): raise ExnessError('Snapshot unavailable')
        state = snapshot['account_state']
        if not isinstance(state, dict): raise ExnessError('Account state unavailable')
        equity, free, used = (number(state[k]) for k in ('equity', 'free_margin', 'used_margin'))
        if equity < floor or free < free_floor or equity <= 0 or used / equity * 100 > max_margin:
            raise ExnessError('Risk policy blocked entry')
    except (KeyError, TypeError):
        raise ExnessError('Risk policy or account state unavailable') from None


def check_entry_snapshot(snapshot, settings=None):
    """Require valid account state and flat exposure for a new entry."""
    check_account_snapshot(snapshot, settings)
    try:
        positions, orders = snapshot['positions'], snapshot['orders']
        if not isinstance(positions, list) or not isinstance(orders, list) or positions or orders:
            raise ExnessError('Existing or unknown exposure')
    except (KeyError, TypeError):
        raise ExnessError('Snapshot unavailable') from None


def check_observed_drawdown(connect, owner, account, snapshot, settings=None):
    """Block entry on drawdown from the highest equity observed today.

    Only snapshots processed by this function count; this is not UTC opening
    equity, continuous monitoring, broker-wide loss tracking, or cash-flow
    adjusted P&L. Deposit/withdrawal and unobserved highs/losses distort it.
    """
    cfg = os.environ if settings is None else settings
    cap = number(cfg.get('LIVE_MAX_OBSERVED_DRAWDOWN_PERCENT'))
    if not Decimal('0') < cap <= Decimal('100'):
        raise ExnessError('Invalid observed drawdown policy')
    try:
        equity = number(snapshot['account_state']['equity'])
        if equity <= 0: raise ExnessError('Invalid equity')
    except (TypeError,KeyError):
        raise ExnessError('Equity unavailable') from None
    with connect() as conn:
        # The upsert atomically tracks observations from multiple processes.
        row=conn.execute('''INSERT INTO bot.live_equity_observations(account_id,utc_day,owner_id,high_water,last_equity)
            VALUES (%s,(now() AT TIME ZONE 'UTC')::date,%s,%s,%s)
            ON CONFLICT(account_id,utc_day) DO UPDATE SET
            high_water=GREATEST(bot.live_equity_observations.high_water,EXCLUDED.last_equity),
            last_equity=EXCLUDED.last_equity,updated_at=now()
            WHERE bot.live_equity_observations.owner_id=EXCLUDED.owner_id RETURNING high_water''',
            (account,owner,equity,equity)).fetchone()
        if row is None:raise ExnessError('Equity observation unavailable')
        high=row[0]
    if (high-equity)*100/high >= cap:
        raise ExnessError('Observed drawdown limit reached')
