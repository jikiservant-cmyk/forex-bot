"""Durable, fail-closed demo submission orchestration (not a web endpoint).

Migration 002 must be installed first. The caller must establish that trading
is explicitly enabled and authorize the configured operator. Never use for live
accounts. Unknown/reserved records require manual broker reconciliation and are
not reset automatically. There is no retry on ambiguous submission.
"""
import re
from decimal import Decimal, InvalidOperation
from uuid import UUID
import psycopg
from psycopg.types.json import Jsonb
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import UnknownOutcome


# Conservative PipLab-only request cap; not an account-wide broker risk limit.
MAX_DEMO_ENTRIES_PER_UTC_DAY = 10


class JournalError(Exception):
    pass


def _canonical_uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
        return value
    except (ValueError, TypeError, AttributeError):
        raise JournalError('Invalid identifier') from None


def reserve(connect, owner_id, account_id, request_id, order):
    owner_id, request_id = _canonical_uuid(owner_id), _canonical_uuid(request_id)
    if not isinstance(account_id, str) or not re.fullmatch(r'[0-9]{1,20}', account_id) or int(account_id) > 2**64 - 1:
        raise JournalError('Invalid account')
    if not isinstance(order, dict) or any(not isinstance(v, str) or len(v) > 64 for v in order.values()):
        raise JournalError('Invalid order')
    shapes = ({'instrument','side','volume','stop_loss_price','take_profit_price'},
              {'kind','instrument','side','volume','stop_loss_price','take_profit_price','price','order_type'},
              {'kind','order_id'}, {'kind','position_id'})
    if set(order) not in shapes or ('kind' in order and order['kind'] not in ('pending','cancel','close')):
        raise JournalError('Invalid order')
    if 'kind' in order and ((order['kind'] == 'pending') != ('order_type' in order) or (order['kind'] == 'cancel') != ('order_id' in order) or (order['kind'] == 'close') != ('position_id' in order)):
        raise JournalError('Invalid order')
    try:
        with connect() as conn:
            # Row lock serializes entry reservation with pause/resume changes.
            conn.execute('INSERT INTO bot.demo_entry_controls(account_id, owner_id) VALUES (%s,%s) ON CONFLICT DO NOTHING', (account_id, owner_id))
            control = conn.execute('SELECT owner_id, entries_paused, max_volume, daily_entry_limit FROM bot.demo_entry_controls WHERE account_id=%s FOR UPDATE', (account_id,)).fetchone()
            if control is None or str(control[0]) != owner_id:
                raise JournalError('Account control unavailable')
            is_entry = order.get('kind', 'market') in ('market', 'pending')
            if control[1] and is_entry:
                raise JournalError('Demo entries are paused')
            if is_entry:
                volume = order.get('volume')
                if not isinstance(volume,str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,10})?', volume):
                    raise JournalError('Invalid demo volume')
                try:
                    if not 0 < Decimal(volume) <= control[2]:
                        raise JournalError('PipLab demo volume cap exceeded')
                except InvalidOperation:
                    raise JournalError('Invalid demo volume') from None
                count = conn.execute("""SELECT count(*) FROM bot.demo_order_intents
                    WHERE account_id=%s AND created_at >= (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
                    AND COALESCE(payload->>'kind', 'market') IN ('market', 'pending')""", (account_id,)).fetchone()[0]
                if count >= min(MAX_DEMO_ENTRIES_PER_UTC_DAY, control[3]):
                    raise JournalError('Daily demo entry request cap reached')
            conn.execute('INSERT INTO bot.demo_order_intents(request_id, owner_id, account_id, payload, state) VALUES (%s,%s,%s,%s,%s)',
                         (request_id, owner_id, account_id, Jsonb(order), 'reserved'))
    except psycopg.errors.UniqueViolation:
        raise JournalError('Duplicate request or unresolved demo operation; reconcile first') from None


def _transition(connect, owner_id, account_id, request_id, old_states, state, operation_id=None):
    with connect() as conn:
        row = conn.execute('''UPDATE bot.demo_order_intents SET state=%s, operation_id=COALESCE(%s,operation_id), updated_at=now()
            WHERE owner_id=%s AND account_id=%s AND request_id=%s AND state=ANY(%s) RETURNING state''',
            (state, operation_id, owner_id, account_id, request_id, old_states)).fetchone()
        if row is None:
            raise JournalError('Operation state changed or not found')


def submit(connect, client, owner_id, request_id, order):
    """Reserve and commit first. A crash keeps the account blocked, not retried."""
    owner_id, request_id = _canonical_uuid(owner_id), _canonical_uuid(request_id)
    account_id = client.account_id
    reserve(connect, owner_id, account_id, request_id, order)
    try:
        kind = order.get('kind', 'market')
        fields = {key: value for key, value in order.items() if key != 'kind'}
        method = {'market': client.open_market, 'pending': client.place_pending, 'cancel': client.cancel_order, 'close': client.close_position}[kind]
        ack = method(request_id=request_id, **fields)
    except UnknownOutcome:
        _transition(connect, owner_id, account_id, request_id, ['reserved'], 'unknown')
        return {'request_id': request_id, 'state': 'unknown'}
    except ExnessError:
        # Only pre-submission errors from this client have the base ExnessError.
        _transition(connect, owner_id, account_id, request_id, ['reserved'], 'preflight_failed')
        return {'request_id': request_id, 'state': 'preflight_failed'}
    _transition(connect, owner_id, account_id, request_id, ['reserved'], 'acknowledged', ack['operation_id'])
    return {'request_id': request_id, 'state': 'acknowledged', 'operation_id': ack['operation_id']}


def get(connect, owner_id, account_id, request_id):
    owner_id, request_id = _canonical_uuid(owner_id), _canonical_uuid(request_id)
    with connect() as conn:
        row = conn.execute('''SELECT state, operation_id, payload FROM bot.demo_order_intents
            WHERE owner_id=%s AND account_id=%s AND request_id=%s''', (owner_id, account_id, request_id)).fetchone()
    if row is None:
        raise JournalError('Operation not found')
    return {'request_id': request_id, 'state': row[0], 'operation_id': row[1], 'order': row[2]}


def refresh(connect, client, owner_id, request_id):
    entry = get(connect, owner_id, client.account_id, request_id)
    if entry['state'] not in ('acknowledged', 'pending') or not entry['operation_id']:
        return entry
    status = client.operation_status(entry['operation_id'])
    expected = {'market':'open_position','pending':'create_order','cancel':'cancel_order','close':'close_position'}.get(entry['order'].get('kind','market'))
    if (not isinstance(status,dict) or expected is None or status.get('operation_id') != entry['operation_id']
        or status.get('status') not in ('pending','confirmed','rejected','failed')
        or (status.get('client_request_id') is not None and status['client_request_id'] != request_id)
        or (status.get('request_type') is not None and status['request_type'] != expected)):
        raise JournalError('Broker correlation could not be verified')
    _transition(connect, owner_id, client.account_id, request_id, ['acknowledged','pending'], status['status'])
    return get(connect, owner_id, client.account_id, request_id)


def recent(connect, owner_id, account_id):
    owner_id = _canonical_uuid(owner_id)
    with connect() as conn:
        rows = conn.execute("""SELECT i.request_id, i.state, i.operation_id, i.payload, i.created_at, s.status, s.attempts, s.next_check
            FROM bot.demo_order_intents i LEFT JOIN bot.demo_reconcile_schedule s ON s.owner_id=i.owner_id AND s.request_id=i.request_id
            WHERE i.owner_id=%s AND i.account_id=%s ORDER BY i.created_at DESC LIMIT 30""", (owner_id, account_id)).fetchall()
    return [{'request_id': str(row[0]), 'state': row[1], 'operation_id': row[2], 'order': row[3], 'created_at': row[4].isoformat(), 'reconciliation': None if row[5] is None else {'status':row[5], 'attempts':row[6], 'next_check':row[7].isoformat()}} for row in rows]


def recover_with_operation_id(connect, client, owner_id, request_id, operation_id):
    """Resolve an UNKNOWN intent only with an exact broker correlation.

    An operator supplies an operation ID obtained from Exness. The broker must
    confirm both the original client request ID and the expected request type.
    Missing/mismatched evidence is never interpreted as no execution.
    """
    entry = get(connect, owner_id, client.account_id, request_id)
    if entry['state'] != 'unknown':
        raise JournalError('Operation is not in unknown state')
    kind = entry['order'].get('kind', 'market')
    expected = {'market': 'open_position', 'pending': 'create_order', 'cancel': 'cancel_order', 'close': 'close_position'}.get(kind)
    if expected is None:
        raise JournalError('Invalid operation type')
    result = client.operation_status(operation_id)
    if (not isinstance(result,dict) or result.get('client_request_id') != request_id or result.get('request_type') != expected
        or result.get('operation_id') != operation_id or result.get('status') not in ('pending','confirmed','rejected','failed')):
        raise JournalError('Broker correlation could not be verified')
    _transition(connect, owner_id, client.account_id, request_id, ['unknown'], result['status'], operation_id)
    return get(connect, owner_id, client.account_id, request_id)


def set_entry_pause(connect, owner_id, account_id, paused):
    """Pause new demo entries; does NOT cancel an in-flight request or exposure."""
    owner_id = _canonical_uuid(owner_id)
    if not isinstance(account_id, str) or not re.fullmatch(r'[0-9]{1,20}', account_id) or int(account_id) > 2**64 - 1 or type(paused) is not bool:
        raise JournalError('Invalid account control')
    with connect() as conn:
        conn.execute('INSERT INTO bot.demo_entry_controls(account_id, owner_id) VALUES (%s,%s) ON CONFLICT DO NOTHING', (account_id, owner_id))
        row = conn.execute('SELECT owner_id, entries_paused FROM bot.demo_entry_controls WHERE account_id=%s FOR UPDATE', (account_id,)).fetchone()
        if row is None or str(row[0]) != owner_id:
            raise JournalError('Account control unavailable')
        if row[1] != paused:
            conn.execute('UPDATE bot.demo_entry_controls SET entries_paused=%s, updated_at=now() WHERE account_id=%s', (paused, account_id))
            conn.execute('INSERT INTO bot.demo_entry_control_events(account_id, owner_id, entries_paused) VALUES (%s,%s,%s)', (account_id, owner_id, paused))
    return {'entries_paused': paused}


def get_entry_pause(connect, owner_id, account_id):
    owner_id = _canonical_uuid(owner_id)
    with connect() as conn:
        row = conn.execute('SELECT owner_id, entries_paused FROM bot.demo_entry_controls WHERE account_id=%s', (account_id,)).fetchone()
        if row is None:
            return {'entries_paused': False}
        if str(row[0]) != owner_id:
            raise JournalError('Account control unavailable')
        return {'entries_paused': row[1]}


def set_entry_limits(connect, owner_id, account_id, max_volume, daily_entry_limit):
    """Set audited PipLab-only demo entry caps; does not constrain external activity."""
    owner_id = _canonical_uuid(owner_id)
    if (not isinstance(account_id, str) or not re.fullmatch(r'[0-9]{1,20}', account_id)
            or int(account_id) > 2**64 - 1 or not isinstance(max_volume, str)
            or not re.fullmatch(r'(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,10})?', max_volume)
            or type(daily_entry_limit) is not int or not 1 <= daily_entry_limit <= 10):
        raise JournalError('Invalid demo entry limits')
    try:
        volume = Decimal(max_volume)
        if not 0 < volume <= Decimal('0.10'):
            raise JournalError('Invalid demo entry limits')
    except InvalidOperation:
        raise JournalError('Invalid demo entry limits') from None
    with connect() as conn:
        conn.execute('INSERT INTO bot.demo_entry_controls(account_id, owner_id) VALUES (%s,%s) ON CONFLICT DO NOTHING', (account_id,owner_id))
        row = conn.execute('SELECT owner_id,max_volume,daily_entry_limit FROM bot.demo_entry_controls WHERE account_id=%s FOR UPDATE', (account_id,)).fetchone()
        if row is None or str(row[0]) != owner_id:
            raise JournalError('Account control unavailable')
        if row[1] != volume or row[2] != daily_entry_limit:
            conn.execute('UPDATE bot.demo_entry_controls SET max_volume=%s,daily_entry_limit=%s,updated_at=now() WHERE account_id=%s', (volume,daily_entry_limit,account_id))
            conn.execute('INSERT INTO bot.demo_entry_limit_events(account_id,owner_id,max_volume,daily_entry_limit) VALUES (%s,%s,%s,%s)', (account_id,owner_id,volume,daily_entry_limit))
    return {'max_volume':format(volume,'f'),'daily_entry_limit':daily_entry_limit,'scope':'piplab_demo_entries_only'}


def get_entry_limits(connect, owner_id, account_id):
    owner_id = _canonical_uuid(owner_id)
    with connect() as conn:
        row = conn.execute('SELECT owner_id,max_volume,daily_entry_limit FROM bot.demo_entry_controls WHERE account_id=%s', (account_id,)).fetchone()
    if row is None:
        return {'max_volume':'0.10','daily_entry_limit':10,'scope':'piplab_demo_entries_only'}
    if str(row[0]) != owner_id:
        raise JournalError('Account control unavailable')
    return {'max_volume':format(row[1],'f'),'daily_entry_limit':row[2],'scope':'piplab_demo_entries_only'}
