"""Customer-demo-only automatic polling of broker-acknowledged operations.

Never searches or infers outcomes for reserved/unknown requests and never sends
orders. All provider reads confirm demo status in DemoTradingClient.
"""
from brokers.customer_connections import _lock
from brokers.customer_vault import unseal, VaultError
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import DemoTradingClient

MAX_CHECKS = 20


def reconcile_one(connect, key, owner, request_id, *, client_factory=DemoTradingClient):
    with connect() as conn:
        _lock(conn, owner, 'demo')
        row = conn.execute('''SELECT i.account_id,i.operation_id,i.payload,i.state,
              c.account_id,c.gateway,c.credential_ciphertext,c.key_version,
              COALESCE(s.attempts,0),COALESCE(s.next_check<=clock_timestamp(),true),
              i.created_at < clock_timestamp()-interval '23 hours',COALESCE(s.status,'waiting')
            FROM bot.demo_order_intents i
            LEFT JOIN bot.customer_exness_connections c ON c.owner_id=i.owner_id AND c.environment='demo'
            LEFT JOIN bot.demo_reconcile_schedule s ON s.owner_id=i.owner_id AND s.request_id=i.request_id
            WHERE i.owner_id=%s AND i.request_id=%s''', (owner,request_id)).fetchone()
        if row is None or row[3] not in ('acknowledged','pending') or not row[1]:
            return 'not_eligible'
        if row[11] in ('complete','manual_required') or not row[9]:
            return 'not_due'
        if row[10] or row[8] >= MAX_CHECKS:
            conn.execute('''INSERT INTO bot.demo_reconcile_schedule(owner_id,request_id,attempts,status)
                VALUES (%s,%s,%s,'manual_required') ON CONFLICT(owner_id,request_id) DO UPDATE
                SET status='manual_required' ''',(owner,request_id,row[8]))
            return 'manual_required'
        outcome='unavailable'
        try:
            if row[4] != row[0] or row[7] != 1:
                raise VaultError('Connection unavailable')
            credentials=unseal(key,owner,'demo',row[4],row[5],bytes(row[6]))
            client=client_factory(row[5],row[4],credentials['api_key'],credentials['private_key'])
            result=client.operation_status(row[1])
            expected={'market':'open_position','pending':'create_order','cancel':'cancel_order','close':'close_position'}.get(row[2].get('kind','market'))
            if (not isinstance(result,dict) or expected is None or result.get('operation_id') != row[1]
                or result.get('status') not in ('pending','confirmed','rejected','failed')
                or (result.get('client_request_id') is not None and result['client_request_id'] != request_id)
                or (result.get('request_type') is not None and result['request_type'] != expected)):
                raise ExnessError('Invalid operation correlation')
            changed=conn.execute('''UPDATE bot.demo_order_intents SET state=%s,updated_at=clock_timestamp()
                WHERE owner_id=%s AND account_id=%s AND request_id=%s AND operation_id=%s
                  AND state IN ('acknowledged','pending') RETURNING state''',
                (result['status'],owner,row[0],request_id,row[1])).fetchone()
            if changed is None:
                return 'not_eligible'
            outcome='pending' if changed[0]=='pending' else 'complete'
        except (ExnessError, VaultError, KeyError, TypeError, ValueError):
            pass  # Preserve unresolved journal state and never log provider content.
        attempts=row[8]+1
        if attempts>=MAX_CHECKS and outcome != 'complete':
            outcome='manual_required'
        delay=min(60 * (2 ** min(attempts-1,4)),900)
        conn.execute('''INSERT INTO bot.demo_reconcile_schedule(owner_id,request_id,attempts,last_check,next_check,status)
            VALUES (%s,%s,%s,clock_timestamp(),clock_timestamp()+(%s * interval '1 second'),%s)
            ON CONFLICT(owner_id,request_id) DO UPDATE SET attempts=EXCLUDED.attempts,last_check=EXCLUDED.last_check,
            next_check=EXCLUDED.next_check,status=EXCLUDED.status''',(owner,request_id,attempts,delay,outcome))
        return outcome


def run_batch(connect, key, *, limit=20, client_factory=DemoTradingClient):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid batch size')
    # Only customer demo connections; never use saved live credentials.
    with connect() as conn:
        rows=conn.execute('''SELECT i.owner_id,i.request_id FROM bot.demo_order_intents i
            JOIN bot.customer_exness_connections c ON c.owner_id=i.owner_id AND c.environment='demo' AND c.account_id=i.account_id
            LEFT JOIN bot.demo_reconcile_schedule s ON s.owner_id=i.owner_id AND s.request_id=i.request_id
            WHERE i.state IN ('acknowledged','pending') AND i.operation_id IS NOT NULL
              AND (s.request_id IS NULL OR (s.status NOT IN ('complete','manual_required') AND s.next_check<=clock_timestamp()))
            ORDER BY COALESCE(s.next_check,i.created_at),i.request_id LIMIT %s''',(limit,)).fetchall()
    return [reconcile_one(connect,key,str(owner),str(request),client_factory=client_factory) for owner,request in rows]
