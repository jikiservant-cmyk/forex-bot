"""Explicit real emergency cancel/close, independent of unresolved entry intents.

NOT a broker-wide kill switch. Each request targets one currently visible object;
ACK is not a fill. The owner-scoped connection lock must be held by the caller.
"""
import psycopg
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import UnknownOutcome, _uint64
from brokers.live_order_journal import _uuid, _validate_account, entry_control, LiveJournalError


def _transition(connect,owner,account,request_id,old,state,operation_id=None):
    with connect() as conn:
        row=conn.execute('''UPDATE bot.live_emergency_operations SET state=%s,operation_id=COALESCE(%s,operation_id),updated_at=now()
            WHERE owner_id=%s AND account_id=%s AND request_id=%s AND state=ANY(%s) RETURNING state''',
            (state,operation_id,owner,account,request_id,old)).fetchone()
        if not row:raise LiveJournalError('Emergency state changed')


def submit(connect,client,owner,request_id,kind,target_id):
    account=client.account_id;_uuid(owner);_uuid(request_id);_validate_account(account)
    if kind not in ('close','cancel') or not _uint64(target_id):raise LiveJournalError('Invalid emergency target')
    # Pause/disarm before any snapshot or broker mutation. Not atomic with the
    # broker: external activity or an in-flight operation may still occur.
    entry_control(connect,owner,account,True)
    try:
        with connect() as conn:
            conn.execute('''INSERT INTO bot.live_emergency_operations(request_id,owner_id,account_id,kind,target_id,state)
                VALUES (%s,%s,%s,%s,%s,'reserved')''',(request_id,owner,account,kind,target_id))
    except psycopg.errors.UniqueViolation:
        raise LiveJournalError('Duplicate or unresolved emergency operation') from None
    try:
        snapshot=client.snapshot()
        name,ident=('positions','position_id') if kind=='close' else ('orders','order_id')
        records=snapshot.get(name) if isinstance(snapshot,dict) else None
        if not isinstance(records,list) or sum(isinstance(r,dict) and r.get(ident)==target_id for r in records)!=1:
            raise ExnessError('Target not in current broker snapshot')
        if kind=='close':ack=client.close_position(request_id=request_id,position_id=target_id)
        else:ack=client.cancel_order(request_id=request_id,order_id=target_id)
    except UnknownOutcome:
        _transition(connect,owner,account,request_id,['reserved'],'unknown')
        return {'request_id':request_id,'state':'unknown'}
    except ExnessError:
        _transition(connect,owner,account,request_id,['reserved'],'preflight_failed')
        return {'request_id':request_id,'state':'preflight_failed'}
    _transition(connect,owner,account,request_id,['reserved'],'acknowledged',ack['operation_id'])
    return {'request_id':request_id,'state':'acknowledged','operation_id':ack['operation_id']}


def recent(connect,owner,account):
    _uuid(owner);_validate_account(account)
    with connect() as conn:
        rows=conn.execute('''SELECT request_id,kind,target_id,state,operation_id,created_at FROM bot.live_emergency_operations
          WHERE owner_id=%s AND account_id=%s ORDER BY created_at DESC LIMIT 30''',(owner,account)).fetchall()
    return [{'request_id':str(r[0]),'kind':r[1],'target_id':r[2],'state':r[3],'operation_id':r[4],'created_at':r[5].isoformat()} for r in rows]


def refresh(connect,client,owner,request_id,operation_id=None):
    _uuid(owner);_uuid(request_id);_validate_account(client.account_id)
    with connect() as conn:
        row=conn.execute('''SELECT kind,state,operation_id FROM bot.live_emergency_operations WHERE owner_id=%s AND account_id=%s AND request_id=%s''',
                         (owner,client.account_id,request_id)).fetchone()
    if not row:raise LiveJournalError('Emergency operation unavailable')
    kind,state,known=row
    if state in ('acknowledged','pending'):
        if operation_id is not None and operation_id!=known:raise LiveJournalError('Operation mismatch')
        op=known
    elif state=='unknown' and operation_id is not None:
        op=operation_id
    else:raise LiveJournalError('Operation not recoverable')
    if not _uint64(op):raise LiveJournalError('Invalid operation identifier')
    result=client.operation_status(op)
    expected='close_position' if kind=='close' else 'cancel_order'
    # Require full correlation even for acknowledged operations.
    if (not isinstance(result,dict) or result.get('operation_id')!=op or result.get('client_request_id')!=request_id
        or result.get('request_type')!=expected or result.get('status') not in ('pending','confirmed','rejected','failed')):
        raise LiveJournalError('Emergency correlation failed')
    _transition(connect,owner,client.account_id,request_id,[state],result['status'],op)
    return {'request_id':request_id,'state':result['status'],'operation_id':op}
