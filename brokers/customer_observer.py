"""Experimental scheduled demo signal observations. No broker mutations.

The owner lock serializes stop/draft changes/disconnect with bounded network
reads. Stopping waits for any in-flight observation; it never affects orders.
"""
from brokers.customer_connections import _lock
from brokers.customer_vault import unseal, VaultError
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import DemoTradingClient
from strategy_preview import ema_preview, PreviewError

INTERVAL_SECONDS = 900  # per customer, independent of bar timeframe


class ObserverError(Exception):
    pass


def set_enabled(connect, owner, enabled):
    if type(enabled) is not bool:
        raise ObserverError('Invalid state')
    with connect() as conn:
        _lock(conn, owner, 'demo')
        if enabled:
            row = conn.execute('''SELECT d.connection_revision FROM bot.customer_strategy_drafts d
                JOIN bot.customer_exness_connections c ON c.owner_id=d.owner_id
                  AND c.environment='demo' AND c.connection_revision=d.connection_revision
                WHERE d.owner_id=%s''', (owner,)).fetchone()
            if row is None:
                raise ObserverError('Current demo draft required')
            conn.execute('''INSERT INTO bot.customer_demo_observers(owner_id,connection_revision,enabled)
                VALUES (%s,%s,true) ON CONFLICT(owner_id) DO UPDATE SET
                connection_revision=EXCLUDED.connection_revision, enabled=true,
                next_run=GREATEST(clock_timestamp(), COALESCE(bot.customer_demo_observers.last_run + interval '15 minutes', clock_timestamp())),
                last_signal=NULL, last_candle=NULL, last_status='not_run',updated_at=now()''', (owner, row[0]))
        else:
            conn.execute('UPDATE bot.customer_demo_observers SET enabled=false,updated_at=now() WHERE owner_id=%s', (owner,))
    return {'enabled':enabled, 'mode':'demo_observation_only', 'orders_enabled':False}


def status(connect, owner):
    with connect() as conn:
        row = conn.execute('''SELECT o.enabled,o.next_run,o.last_run,o.last_status,o.last_signal,o.last_candle,
              (c.connection_revision=o.connection_revision AND d.connection_revision=o.connection_revision)
            FROM bot.customer_demo_observers o
            LEFT JOIN bot.customer_exness_connections c ON c.owner_id=o.owner_id AND c.environment='demo'
            LEFT JOIN bot.customer_strategy_drafts d ON d.owner_id=o.owner_id
            WHERE o.owner_id=%s''', (owner,)).fetchone()
    if row is None:
        return {'enabled':False, 'mode':'demo_observation_only', 'orders_enabled':False}
    current = row[6] is True
    return {'enabled': bool(row[0]) and current, 'mode':'demo_observation_only', 'orders_enabled':False,
            'status':row[3] if current else 'connection_changed',
            'next_run':row[1].isoformat(), 'last_run':row[2].isoformat() if row[2] else None,
            'last_signal':row[4] if current else None, 'last_candle':row[5].isoformat() if current and row[5] else None}


def run_one(connect, key, owner, *, client_factory=DemoTradingClient):
    """At most one bounded observation; serialized with all owner controls."""
    with connect() as conn:
        _lock(conn, owner, 'demo')
        row = conn.execute('''SELECT o.connection_revision, d.connection_revision, d.instrument, d.timeframe,
               c.connection_revision, c.gateway, c.account_id, c.credential_ciphertext, c.key_version
            FROM bot.customer_demo_observers o
            LEFT JOIN bot.customer_strategy_drafts d ON d.owner_id=o.owner_id
            LEFT JOIN bot.customer_exness_connections c ON c.owner_id=o.owner_id AND c.environment='demo'
            WHERE o.owner_id=%s AND o.enabled AND o.next_run<=now() FOR UPDATE OF o''', (owner,)).fetchone()
        if row is None:
            return 'not_due'
        if row[0] != row[1] or row[0] != row[4] or row[8] != 1:
            conn.execute('''UPDATE bot.customer_demo_observers SET enabled=false, last_status='connection_changed',
                last_signal=NULL,last_candle=NULL,updated_at=now() WHERE owner_id=%s''', (owner,))
            return 'connection_changed'
        try:
            creds = unseal(key, owner, 'demo', row[6], row[5], bytes(row[7]))
            sample = client_factory(row[5], row[6], creds['api_key'], creds['private_key']).recent_candles(row[2], row[3])
            result = ema_preview(sample['candles'], row[3])
            signal, candle, outcome = result['signal'], result['last_closed_candle'], 'ok'
        except (ExnessError, VaultError, PreviewError, KeyError, TypeError, ValueError):
            signal, candle, outcome = None, None, 'unavailable'
        conn.execute('''UPDATE bot.customer_demo_observers SET last_run=clock_timestamp(),last_status=%s,
            last_signal=%s,last_candle=%s,next_run=clock_timestamp()+(%s * interval '1 second'),updated_at=clock_timestamp()
            WHERE owner_id=%s''', (outcome, signal, candle, INTERVAL_SECONDS, owner))
        return outcome


def run_batch(connect, key, *, limit=20, client_factory=DemoTradingClient):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid batch limit')
    with connect() as conn:
        rows = conn.execute('''SELECT owner_id FROM bot.customer_demo_observers
            WHERE enabled AND next_run<=now() ORDER BY next_run,owner_id LIMIT %s''', (limit,)).fetchall()
    return [run_one(connect, key, str(row[0]), client_factory=client_factory) for row in rows]
