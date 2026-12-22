"""One-shot demo-only EMA execution experiment. Disabled by default.

A customer explicitly arms one direction and fixed protection prices; one
matching crossover may produce at most one 0.01-volume demo entry attempt.
Not a complete risk engine, broker reconciliation, or real-money system.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid5
from brokers.customer_connections import _lock
from brokers.customer_vault import unseal, VaultError
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import DemoTradingClient, _decimal
from brokers.demo_order_journal import submit, JournalError
from strategy_preview import ema_preview, PreviewError

INTERVALS = {'M5':300, 'M15':900, 'H1':3600, 'H4':14400}
NAMESPACE = UUID('885e1a47-f222-4a8c-9995-ce36d27e1367')


class AutoError(Exception):
    pass


def arm(connect, owner, side, stop_loss, take_profit):
    try:
        sl, tp = Decimal(_decimal(stop_loss)), Decimal(_decimal(take_profit))
        if side not in ('buy', 'sell') or (side == 'buy' and sl >= tp) or (side == 'sell' and sl <= tp):
            raise ValueError
    except (ValueError, ExnessError):
        raise AutoError('Invalid demo protection prices') from None
    with connect() as conn:
        _lock(conn, owner, 'demo')
        row = conn.execute('''SELECT d.connection_revision,d.instrument,d.timeframe
            FROM bot.customer_strategy_drafts d JOIN bot.customer_exness_connections c
              ON c.owner_id=d.owner_id AND c.environment='demo' AND c.connection_revision=d.connection_revision
            WHERE d.owner_id=%s''', (owner,)).fetchone()
        if row is None:
            raise AutoError('Current demo draft required')
        # Require explicit stop before changing an active authorization. Never
        # reset a live baseline accidentally through a duplicate arm request.
        active = conn.execute('SELECT armed FROM bot.customer_demo_auto WHERE owner_id=%s FOR UPDATE', (owner,)).fetchone()
        if active and active[0]:
            raise AutoError('Already armed; stop first')
        conn.execute('''INSERT INTO bot.customer_demo_auto(owner_id,connection_revision,instrument,timeframe,side,stop_loss_price,take_profit_price,armed)
            VALUES (%s,%s,%s,%s,%s,%s,%s,true) ON CONFLICT(owner_id) DO UPDATE SET
            connection_revision=EXCLUDED.connection_revision,instrument=EXCLUDED.instrument,timeframe=EXCLUDED.timeframe,
            side=EXCLUDED.side,stop_loss_price=EXCLUDED.stop_loss_price,take_profit_price=EXCLUDED.take_profit_price,
            armed=true,last_candle=NULL,last_signal=NULL,last_status='waiting',request_id=NULL,next_run=clock_timestamp(),updated_at=clock_timestamp()''',
            (owner, row[0], row[1], row[2], side, stop_loss, take_profit))
    return {'armed':True, 'mode':'one_shot_demo', 'volume':'0.01'}


def stop(connect, owner):
    with connect() as conn:
        _lock(conn, owner, 'demo')
        conn.execute("UPDATE bot.customer_demo_auto SET armed=false,last_status='stopped',updated_at=clock_timestamp() WHERE owner_id=%s", (owner,))
    return {'armed':False, 'mode':'one_shot_demo'}


def status(connect, owner):
    with connect() as conn:
        row = conn.execute('''SELECT a.armed,a.instrument,a.timeframe,a.side,a.stop_loss_price,a.take_profit_price,
            a.last_candle,a.last_signal,a.last_status,a.request_id,
            (c.connection_revision=a.connection_revision AND d.connection_revision=a.connection_revision AND d.instrument=a.instrument AND d.timeframe=a.timeframe)
            FROM bot.customer_demo_auto a
            LEFT JOIN bot.customer_exness_connections c ON c.owner_id=a.owner_id AND c.environment='demo'
            LEFT JOIN bot.customer_strategy_drafts d ON d.owner_id=a.owner_id WHERE a.owner_id=%s''', (owner,)).fetchone()
    if not row:
        return {'armed':False,'mode':'one_shot_demo'}
    current = row[10] is True
    return {'armed':bool(row[0]) and current,'mode':'one_shot_demo','instrument':row[1], 'timeframe':row[2], 'side':row[3],
            'stop_loss_price':row[4], 'take_profit_price':row[5], 'volume':'0.01',
            'last_candle':row[6].isoformat() if row[6] else None, 'last_signal':row[7] if current else None,
            'status':row[8] if current else 'stale', 'request_id':str(row[9]) if row[9] else None}


def _finish(conn, owner, outcome, request_id=None):
    conn.execute('''UPDATE bot.customer_demo_auto SET armed=false,last_status=%s,request_id=%s,
        updated_at=clock_timestamp() WHERE owner_id=%s''', (outcome, request_id, owner))


def run_one(connect, key, owner, *, client_factory=DemoTradingClient):
    # Held across the broker request so stop/disconnect/draft edits wait. The
    # intent journal uses a second connection and commits BEFORE submission.
    with connect() as conn:
        _lock(conn, owner, 'demo')
        row = conn.execute('''SELECT a.connection_revision,a.instrument,a.timeframe,a.side,a.stop_loss_price,a.take_profit_price,
            a.last_candle,a.last_signal,d.connection_revision,d.instrument,d.timeframe,c.connection_revision,
            c.account_id,c.gateway,c.credential_ciphertext,c.key_version
            FROM bot.customer_demo_auto a
            LEFT JOIN bot.customer_strategy_drafts d ON d.owner_id=a.owner_id
            LEFT JOIN bot.customer_exness_connections c ON c.owner_id=a.owner_id AND c.environment='demo'
            WHERE a.owner_id=%s AND a.armed AND a.next_run<=clock_timestamp() FOR UPDATE OF a''', (owner,)).fetchone()
        if row is None:
            return 'not_due'
        if row[0] != row[8] or row[0] != row[11] or row[1] != row[9] or row[2] != row[10] or row[15] != 1:
            _finish(conn, owner, 'stale'); return 'stale'
        try:
            creds = unseal(key, owner, 'demo', row[12], row[13], bytes(row[14]))
            client = client_factory(row[13], row[12], creds['api_key'], creds['private_key'])
            sample = client.recent_candles(row[1], row[2])['candles']
            preview = ema_preview(sample, row[2])
            candle = datetime.fromisoformat(preview['last_closed_candle'])
            signal = preview['signal']
            if candle.tzinfo is None or datetime.now(timezone.utc) - candle > timedelta(seconds=INTERVALS[row[2]] * 2):
                raise ValueError('Stale candle')
            if row[6] and candle == row[6] and signal != row[7]:
                raise ValueError('Revised closed candle signal')
            if row[6] and candle < row[6]:
                raise ValueError('Out of order candle')
            if row[6] and candle > row[6] and candle - row[6] != timedelta(seconds=INTERVALS[row[2]]):
                _finish(conn, owner, 'stale'); return 'stale'
            trigger = row[6] is not None and candle > row[6] and ((row[3] == 'buy' and row[7] == 'bearish' and signal == 'bullish') or (row[3] == 'sell' and row[7] == 'bullish' and signal == 'bearish'))
            if not trigger:
                conn.execute('''UPDATE bot.customer_demo_auto SET last_candle=%s,last_signal=%s,
                    next_run=clock_timestamp()+interval '60 seconds',updated_at=clock_timestamp() WHERE owner_id=%s''', (candle,signal,owner))
                return 'waiting'
            # This is only a stale-bar sanity check, NOT a current market quote.
            close=Decimal(str(sample[-2]['close']))
            sl,tp=Decimal(row[4]),Decimal(row[5])
            if not ((row[3]=='buy' and sl < close < tp) or (row[3]=='sell' and tp < close < sl)):
                _finish(conn,owner,'blocked'); return 'blocked'
            snapshot=client.snapshot()
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get('positions'), list) or not isinstance(snapshot.get('orders'), list):
                raise ValueError('Invalid snapshot')
            if snapshot['positions'] or snapshot['orders']:
                _finish(conn,owner,'blocked'); return 'blocked'
            # Deterministic ID means a crash after durable reservation cannot
            # cause a fresh request for this exact owner/revision/bar.
            request_id=str(uuid5(NAMESPACE, f'{owner}|{row[0]}|{row[1]}|{row[2]}|{candle.isoformat()}'))
            order={'instrument':row[1],'side':row[3],'volume':'0.01','stop_loss_price':row[4],'take_profit_price':row[5]}
            try:
                submit(connect,client,owner,request_id,order)
            except JournalError:
                _finish(conn,owner,'blocked',request_id);return 'blocked'
            _finish(conn,owner,'attempted',request_id)
            return 'attempted'
        except (ExnessError, VaultError, PreviewError, KeyError, TypeError, ValueError, OverflowError):
            _finish(conn,owner,'blocked');return 'blocked'


def run_batch(connect, key, *, limit=10, client_factory=DemoTradingClient):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('Invalid batch limit')
    with connect() as conn:
        rows=conn.execute('SELECT owner_id FROM bot.customer_demo_auto WHERE armed AND next_run<=clock_timestamp() ORDER BY next_run,owner_id LIMIT %s',(limit,)).fetchall()
    return [run_one(connect,key,str(row[0]),client_factory=client_factory) for row in rows]
