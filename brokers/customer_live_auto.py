"""Experimental opt-in one-shot REAL strategy; not a complete risk engine.

Only the scheduler invokes run_batch; callers must enforce all feature flags.
Every arm gets a unique durable request id. Never automatically retry an order.
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from brokers.customer_connections import _lock
from brokers.customer_vault import unseal, VaultError
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import _decimal
from brokers.exness_live_trading import LiveTradingClient
from brokers.live_order_journal import submit, LiveJournalError
from strategy_preview import ema_preview, PreviewError

INTERVALS={'M5':300,'M15':900,'H1':3600,'H4':14400}

class LiveAutoError(Exception):
    pass


def arm(connect,owner,account,instrument,timeframe,side,stop_loss,take_profit):
    try:
        if not isinstance(account,str) or not re.fullmatch(r'[0-9]{1,20}',account):raise ValueError
        if not isinstance(instrument,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,11}',instrument) or timeframe not in INTERVALS:raise ValueError
        sl,tp=Decimal(_decimal(stop_loss)),Decimal(_decimal(take_profit))
        if side not in ('buy','sell') or (side=='buy' and sl>=tp) or (side=='sell' and sl<=tp):raise ValueError
    except (ValueError,ExnessError):raise LiveAutoError('Invalid strategy parameters') from None
    with connect() as conn:
        _lock(conn,owner,'live')
        row=conn.execute("SELECT account_id,connection_revision FROM bot.customer_exness_connections WHERE owner_id=%s AND environment='live'",(owner,)).fetchone()
        if not row or row[0]!=account:raise LiveAutoError('Real account mismatch')
        control=conn.execute('SELECT owner_id,entries_paused FROM bot.live_entry_controls WHERE account_id=%s',(account,)).fetchone()
        if not control or str(control[0])!=owner or control[1]:raise LiveAutoError('Real entries paused')
        if conn.execute("SELECT 1 FROM bot.live_order_intents WHERE account_id=%s AND state IN ('reserved','unknown','acknowledged','pending') LIMIT 1",(account,)).fetchone():
            raise LiveAutoError('Unresolved real operation')
        if conn.execute("SELECT to_regclass('bot.live_emergency_operations')").fetchone()[0] is not None and conn.execute("SELECT 1 FROM bot.live_emergency_operations WHERE account_id=%s AND state IN ('reserved','unknown','acknowledged','pending') LIMIT 1",(account,)).fetchone():
            raise LiveAutoError('Unresolved emergency operation')
        active=conn.execute('SELECT armed FROM bot.customer_live_auto WHERE owner_id=%s FOR UPDATE',(owner,)).fetchone()
        if active and active[0]:raise LiveAutoError('Already armed; stop first')
        authorization=str(uuid4())
        conn.execute('''INSERT INTO bot.customer_live_auto(owner_id,account_id,connection_revision,authorization_id,instrument,timeframe,side,stop_loss_price,take_profit_price,armed)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,true) ON CONFLICT(owner_id) DO UPDATE SET
          account_id=EXCLUDED.account_id,connection_revision=EXCLUDED.connection_revision,authorization_id=EXCLUDED.authorization_id,
          instrument=EXCLUDED.instrument,timeframe=EXCLUDED.timeframe,side=EXCLUDED.side,stop_loss_price=EXCLUDED.stop_loss_price,take_profit_price=EXCLUDED.take_profit_price,
          armed=true,last_candle=NULL,last_signal=NULL,last_status='waiting',next_run=clock_timestamp(),updated_at=clock_timestamp()''',
          (owner,account,row[1],authorization,instrument,timeframe,side,stop_loss,take_profit))
    return {'armed':True,'authorization_id':authorization,'volume':'0.01','mode':'one_shot_real'}


def stop(connect,owner):
    with connect() as conn:
        _lock(conn,owner,'live')
        conn.execute("UPDATE bot.customer_live_auto SET armed=false,last_status='stopped',updated_at=clock_timestamp() WHERE owner_id=%s",(owner,))
    return {'armed':False,'mode':'one_shot_real'}


def status(connect,owner):
    with connect() as conn:
        r=conn.execute('''SELECT a.armed,a.account_id,a.instrument,a.timeframe,a.side,a.last_status,a.authorization_id,
            (a.connection_revision=c.connection_revision AND a.account_id=c.account_id)
            FROM bot.customer_live_auto a LEFT JOIN bot.customer_exness_connections c ON c.owner_id=a.owner_id AND c.environment='live'
            WHERE a.owner_id=%s''',(owner,)).fetchone()
    if not r:return {'armed':False,'mode':'one_shot_real'}
    return {'armed':bool(r[0]) and r[7] is True,'account_id':r[1],'instrument':r[2],'timeframe':r[3],
            'side':r[4],'status':r[5] if r[7] is True else 'stale','authorization_id':str(r[6]),'mode':'one_shot_real'}


def _finish(conn,owner,result):
    conn.execute('UPDATE bot.customer_live_auto SET armed=false,last_status=%s,updated_at=clock_timestamp() WHERE owner_id=%s',(result,owner))


def run_one(connect,key,owner,*,client_factory=LiveTradingClient):
    with connect() as conn:
        _lock(conn,owner,'live')
        r=conn.execute('''SELECT a.account_id,a.connection_revision,a.authorization_id,a.instrument,a.timeframe,a.side,a.stop_loss_price,a.take_profit_price,
          a.last_candle,a.last_signal,c.account_id,c.connection_revision,c.gateway,c.credential_ciphertext,c.key_version
          FROM bot.customer_live_auto a LEFT JOIN bot.customer_exness_connections c ON c.owner_id=a.owner_id AND c.environment='live'
          WHERE a.owner_id=%s AND a.armed AND a.next_run<=clock_timestamp() FOR UPDATE OF a''',(owner,)).fetchone()
        if not r:return 'not_due'
        if r[0]!=r[10] or r[1]!=r[11] or r[14]!=1:
            _finish(conn,owner,'stale');return 'stale'
        try:
            creds=unseal(key,owner,'live',r[0],r[12],bytes(r[13]))
            client=client_factory(r[12],r[0],creds['api_key'],creds['private_key'])
            candles=client.recent_candles(r[3],r[4])['candles']
            preview=ema_preview(candles,r[4]);candle=datetime.fromisoformat(preview['last_closed_candle']);signal=preview['signal']
            if candle.tzinfo is None or datetime.now(timezone.utc)-candle>timedelta(seconds=INTERVALS[r[4]]*2):raise ValueError
            if r[8] and (candle<r[8] or (candle==r[8] and signal!=r[9])):raise ValueError
            if r[8] and candle>r[8] and candle-r[8]!=timedelta(seconds=INTERVALS[r[4]]):
                _finish(conn,owner,'stale');return 'stale'
            trigger=r[8] is not None and candle>r[8] and ((r[5]=='buy' and r[9]=='bearish' and signal=='bullish') or (r[5]=='sell' and r[9]=='bullish' and signal=='bearish'))
            if not trigger:
                conn.execute("UPDATE bot.customer_live_auto SET last_candle=%s,last_signal=%s,next_run=clock_timestamp()+interval '60 seconds',updated_at=clock_timestamp() WHERE owner_id=%s",(candle,signal,owner));return 'waiting'
            close=Decimal(str(candles[-2]['close']));sl,tp=Decimal(r[6]),Decimal(r[7])
            if not ((r[5]=='buy' and sl<close<tp) or (r[5]=='sell' and tp<close<sl)):
                _finish(conn,owner,'blocked');return 'blocked'
            order={'instrument':r[3],'side':r[5],'volume':'0.01','stop_loss_price':r[6],'take_profit_price':r[7]}
            try:submit(connect,client,owner,str(r[2]),order)
            except LiveJournalError:
                _finish(conn,owner,'blocked');return 'blocked'
            _finish(conn,owner,'attempted');return 'attempted'
        except (ExnessError,VaultError,PreviewError,KeyError,TypeError,ValueError,OverflowError,ArithmeticError):
            _finish(conn,owner,'blocked');return 'blocked'


def run_batch(connect,key,*,limit=10,client_factory=LiveTradingClient):
    if type(limit) is not int or not 1<=limit<=50:raise ValueError('Invalid batch limit')
    with connect() as conn:
        rows=conn.execute('SELECT owner_id FROM bot.customer_live_auto WHERE armed AND next_run<=clock_timestamp() ORDER BY next_run,owner_id LIMIT %s',(limit,)).fetchall()
    return [run_one(connect,key,str(row[0]),client_factory=client_factory) for row in rows]
