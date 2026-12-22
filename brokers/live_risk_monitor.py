"""Optional bounded snapshot monitoring; it cannot guarantee account losses.

A scheduler is required. It pauses new PipLab entries on an unavailable or
unsafe snapshot but cannot close exposure, stop external trading or detect gaps.
"""
from brokers.customer_connections import _lock
from brokers.customer_vault import unseal,VaultError
from brokers.exness_demo import ExnessError
from brokers.exness_live_trading import LiveTradingClient
from brokers.live_risk import check_account_snapshot,check_observed_drawdown
from brokers.live_order_journal import entry_control


def run_one(connect,key,owner,*,client_factory=LiveTradingClient):
    with connect() as conn:
        _lock(conn,owner,'live')
        row=conn.execute('''SELECT c.account_id,c.gateway,c.credential_ciphertext,c.key_version,c.connection_revision,
            m.next_check<=clock_timestamp(),m.connection_revision
            FROM bot.customer_exness_connections c LEFT JOIN bot.live_risk_monitor m ON m.owner_id=c.owner_id
            WHERE c.owner_id=%s AND c.environment='live' ''',(owner,)).fetchone()
        if row is None:return 'not_connected'
        if row[5] is False and row[4]==row[6]:return 'not_due'
        outcome='blocked'
        try:
            if row[3]!=1:raise VaultError('Connection unavailable')
            creds=unseal(key,owner,'live',row[0],row[1],bytes(row[2]))
            client=client_factory(row[1],row[0],creds['api_key'],creds['private_key'])
            snapshot=client.snapshot()
            check_account_snapshot(snapshot)
            check_observed_drawdown(connect,owner,row[0],snapshot)
            outcome='ok'
        except (ExnessError,VaultError,KeyError,TypeError,ValueError):
            entry_control(connect,owner,row[0],True)
        conn.execute('''INSERT INTO bot.live_risk_monitor(owner_id,connection_revision,last_check,next_check,last_status)
            VALUES (%s,%s,clock_timestamp(),clock_timestamp()+interval '60 seconds',%s)
            ON CONFLICT(owner_id) DO UPDATE SET connection_revision=EXCLUDED.connection_revision,
            last_check=EXCLUDED.last_check,next_check=EXCLUDED.next_check,last_status=EXCLUDED.last_status''',(owner,row[4],outcome))
        return outcome


def run_batch(connect,key,*,limit=20,client_factory=LiveTradingClient):
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('Invalid batch size')
    with connect() as conn:
        rows=conn.execute('''SELECT c.owner_id FROM bot.customer_exness_connections c
            LEFT JOIN bot.live_risk_monitor m ON m.owner_id=c.owner_id
            WHERE c.environment='live' AND (m.owner_id IS NULL OR m.connection_revision<>c.connection_revision OR m.next_check<=clock_timestamp())
            ORDER BY COALESCE(m.next_check,'-infinity'::timestamptz),c.owner_id LIMIT %s''',(limit,)).fetchall()
    return [run_one(connect,key,str(r[0]),client_factory=client_factory) for r in rows]
