"""Manual real-account intents. No automatic execution; fail closed on ambiguity."""
import re
from decimal import Decimal
from uuid import UUID
import psycopg
from psycopg.types.json import Jsonb
from brokers.live_risk import check_entry_snapshot, check_observed_drawdown
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import UnknownOutcome, _decimal


class LiveJournalError(Exception):
    pass


def _uuid(value):
    try:
        if not isinstance(value,str) or str(UUID(value)) != value:raise ValueError
    except (TypeError,ValueError,AttributeError):
        raise LiveJournalError('Invalid identifier') from None
    return value


def _validate_account(account):
    if not isinstance(account,str) or not re.fullmatch(r'[0-9]{1,20}',account) or int(account)>2**64-1:
        raise LiveJournalError('Invalid account')


def reserve(connect,owner,account,request_id,order):
    _uuid(owner);_uuid(request_id);_validate_account(account)
    shapes={'market':{'instrument','side','volume','stop_loss_price','take_profit_price'},
            'pending':{'kind','instrument','side','volume','price','order_type','stop_loss_price','take_profit_price'},
            'cancel':{'kind','order_id'},'close':{'kind','position_id'}}
    if not isinstance(order,dict) or any(not isinstance(v,str) or len(v)>64 for v in order.values()):
        raise LiveJournalError('Invalid order')
    kind=order.get('kind','market')
    if kind not in shapes or set(order)!=shapes[kind]:raise LiveJournalError('Invalid order')
    if kind in ('market','pending'):
        try:
            if Decimal(_decimal(order['volume'])) > Decimal('0.01'):
                raise LiveJournalError('Maximum volume exceeded')
        except ExnessError:raise LiveJournalError('Invalid volume') from None
    try:
        with connect() as conn:
            conn.execute('INSERT INTO bot.live_entry_controls(account_id,owner_id) VALUES (%s,%s) ON CONFLICT DO NOTHING',(account,owner))
            control=conn.execute('SELECT owner_id,entries_paused FROM bot.live_entry_controls WHERE account_id=%s FOR UPDATE',(account,)).fetchone()
            if control is None or str(control[0])!=owner:raise LiveJournalError('Account unavailable')
            if conn.execute("SELECT to_regclass('bot.live_emergency_operations')").fetchone()[0] is not None and conn.execute("SELECT 1 FROM bot.live_emergency_operations WHERE account_id=%s AND state IN ('reserved','unknown','acknowledged','pending') LIMIT 1",(account,)).fetchone():
                raise LiveJournalError('Unresolved emergency operation')
            if kind in ('market','pending'):
                if control[1]:raise LiveJournalError('Real entries paused')
                used=conn.execute("""SELECT count(*) FROM bot.live_order_intents WHERE account_id=%s
                    AND created_at >= (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
                    AND COALESCE(payload->>'kind','market') IN ('market','pending')""",(account,)).fetchone()[0]
                if used>=1:raise LiveJournalError('Daily entry attempt cap reached')
            # Never let one tenant claim an id another tenant's armed automation
            # will use as its request id. Tenant namespaces are separate
            # (owner_id,request_id); this guards the shared broker idempotency key.
            if conn.execute("SELECT to_regclass('bot.customer_live_auto')").fetchone()[0] is not None:
                claimed=conn.execute('SELECT owner_id FROM bot.customer_live_auto WHERE authorization_id=%s',(request_id,)).fetchone()
                if claimed is not None and str(claimed[0])!=owner:raise LiveJournalError('Duplicate or unresolved live request')
            conn.execute('INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state) VALUES (%s,%s,%s,%s,\'reserved\')',(request_id,owner,account,Jsonb(order)))
    except psycopg.errors.UniqueViolation:
        raise LiveJournalError('Duplicate or unresolved live request') from None


def transition(connect,owner,account,request_id,old,state,operation_id=None):
    with connect() as conn:
        row=conn.execute('''UPDATE bot.live_order_intents SET state=%s,operation_id=COALESCE(%s,operation_id),updated_at=now()
            WHERE owner_id=%s AND account_id=%s AND request_id=%s AND state=ANY(%s) RETURNING state''',(state,operation_id,owner,account,request_id,old)).fetchone()
        if row is None:raise LiveJournalError('Operation state changed')


def submit(connect,client,owner,request_id,order):
    account=client.account_id
    reserve(connect,owner,account,request_id,order)
    try:
        kind=order.get('kind','market')
        # Snapshot is advisory and cannot prevent concurrent external activity.
        if kind in ('market','pending'):
            snapshot=client.snapshot()
            check_entry_snapshot(snapshot)
            check_observed_drawdown(connect,owner,account,snapshot)
        fields={key:value for key,value in order.items() if key!='kind'}
        method={'market':client.open_market,'pending':client.place_pending,'cancel':client.cancel_order,'close':client.close_position}[kind]
        ack=method(request_id=request_id,**fields)
    except UnknownOutcome:
        transition(connect,owner,account,request_id,['reserved'],'unknown')
        return {'request_id':request_id,'state':'unknown'}
    except ExnessError:
        transition(connect,owner,account,request_id,['reserved'],'preflight_failed')
        return {'request_id':request_id,'state':'preflight_failed'}
    transition(connect,owner,account,request_id,['reserved'],'acknowledged',ack['operation_id'])
    return {'request_id':request_id,'state':'acknowledged','operation_id':ack['operation_id']}


def get(connect,owner,account,request_id):
    _uuid(owner);_uuid(request_id);_validate_account(account)
    with connect() as conn:
        row=conn.execute('SELECT state,operation_id,payload FROM bot.live_order_intents WHERE owner_id=%s AND account_id=%s AND request_id=%s',(owner,account,request_id)).fetchone()
    if row is None:raise LiveJournalError('Operation unavailable')
    return {'request_id':request_id,'state':row[0],'operation_id':row[1],'order':row[2]}


def recent(connect,owner,account):
    _uuid(owner);_validate_account(account)
    with connect() as conn:
        rows=conn.execute('SELECT request_id,state,operation_id,payload,created_at FROM bot.live_order_intents WHERE owner_id=%s AND account_id=%s ORDER BY created_at DESC LIMIT 30',(owner,account)).fetchall()
    return [{'request_id':str(r[0]),'state':r[1],'operation_id':r[2],'order':r[3],'created_at':r[4].isoformat()} for r in rows]


def refresh(connect,client,owner,request_id):
    item=get(connect,owner,client.account_id,request_id)
    if item['state'] not in ('acknowledged','pending') or not item['operation_id']:return item
    result=client.operation_status(item['operation_id'])
    expected={'market':'open_position','pending':'create_order','cancel':'cancel_order','close':'close_position'}.get(item['order'].get('kind','market'))
    if (result.get('operation_id')!=item['operation_id'] or expected is None
        or result.get('status') not in ('pending','confirmed','rejected','failed')
        or (result.get('client_request_id') is not None and result['client_request_id']!=request_id)
        or (result.get('request_type') is not None and result['request_type']!=expected)):
        raise LiveJournalError('Operation correlation failed')
    transition(connect,owner,client.account_id,request_id,['acknowledged','pending'],result['status'])
    return get(connect,owner,client.account_id,request_id)


def recover(connect,client,owner,request_id,operation_id):
    item=get(connect,owner,client.account_id,request_id)
    if item['state']!='unknown':raise LiveJournalError('Operation is not unknown')
    kind=item['order'].get('kind','market')
    expected={'market':'open_position','pending':'create_order','cancel':'cancel_order','close':'close_position'}.get(kind)
    result=client.operation_status(operation_id)
    if (expected is None or result.get('operation_id')!=operation_id or result.get('client_request_id')!=request_id
        or result.get('request_type')!=expected or result.get('status') not in ('pending','confirmed','rejected','failed')):
        raise LiveJournalError('Operation correlation failed')
    transition(connect,owner,client.account_id,request_id,['unknown'],result['status'],operation_id)
    return get(connect,owner,client.account_id,request_id)


def entry_control(connect,owner,account,paused=None):
    _uuid(owner);_validate_account(account)
    if paused is not None and type(paused) is not bool:raise LiveJournalError('Invalid state')
    with connect() as conn:
        if paused is None:
            row=conn.execute('SELECT owner_id,entries_paused FROM bot.live_entry_controls WHERE account_id=%s',(account,)).fetchone()
            if row is None:return {'entries_paused':True}
            if str(row[0])!=owner:raise LiveJournalError('Account unavailable')
            return {'entries_paused':row[1]}
        conn.execute('INSERT INTO bot.live_entry_controls(account_id,owner_id) VALUES (%s,%s) ON CONFLICT DO NOTHING',(account,owner))
        row=conn.execute('SELECT owner_id,entries_paused FROM bot.live_entry_controls WHERE account_id=%s FOR UPDATE',(account,)).fetchone()
        if row is None or str(row[0])!=owner:raise LiveJournalError('Account unavailable')
        # When the optional automation schema exists, pausing atomically also
        # revokes its authorization. An in-flight worker can still complete.
        if paused and conn.execute("SELECT to_regclass('bot.customer_live_auto')").fetchone()[0] is not None:
            conn.execute("UPDATE bot.customer_live_auto SET armed=false,last_status='stopped',updated_at=clock_timestamp() WHERE owner_id=%s AND account_id=%s",(owner,account))
        if row[1]!=paused:
            conn.execute('UPDATE bot.live_entry_controls SET entries_paused=%s,updated_at=now() WHERE account_id=%s',(paused,account))
            conn.execute('INSERT INTO bot.live_entry_control_events(account_id,owner_id,entries_paused) VALUES (%s,%s,%s)',(account,owner,paused))
    return {'entries_paused':paused}
