"""Owner-scoped demo strategy drafts, never authorization for broker orders."""
from brokers.customer_connections import _lock


class StrategyDraftError(Exception):
    pass


def save(connect, owner, instrument, timeframe):
    with connect() as conn:
        _lock(conn, owner, 'demo')
        conn.execute("UPDATE bot.customer_demo_observers SET enabled=false,last_status='not_run',last_signal=NULL,last_candle=NULL,updated_at=now() WHERE owner_id=%s", (owner,))
        conn.execute("UPDATE bot.customer_demo_auto SET armed=false,last_status='stopped',updated_at=now() WHERE owner_id=%s", (owner,))
        row = conn.execute("SELECT connection_revision FROM bot.customer_exness_connections WHERE owner_id=%s AND environment='demo'", (owner,)).fetchone()
        if row is None:
            raise StrategyDraftError('Demo connection required')
        conn.execute('''INSERT INTO bot.customer_strategy_drafts (owner_id,connection_revision,instrument,timeframe)
            VALUES (%s,%s,%s,%s) ON CONFLICT (owner_id) DO UPDATE SET
            connection_revision=EXCLUDED.connection_revision, instrument=EXCLUDED.instrument,
            timeframe=EXCLUDED.timeframe, updated_at=now()''', (owner, row[0], instrument, timeframe))
    return {'instrument': instrument, 'timeframe': timeframe, 'status': 'draft', 'execution_enabled': False}


def get(connect, owner):
    with connect() as conn:
        row = conn.execute('''SELECT d.instrument, d.timeframe, d.connection_revision,
            c.connection_revision FROM bot.customer_strategy_drafts d
            LEFT JOIN bot.customer_exness_connections c ON c.owner_id=d.owner_id AND c.environment='demo'
            WHERE d.owner_id=%s''', (owner,)).fetchone()
    if row is None:
        return None
    return {'instrument':row[0], 'timeframe':row[1], 'connection_revision':str(row[2]),
            'status':'draft' if row[2] == row[3] else 'connection_changed', 'execution_enabled':False}


def delete(connect, owner):
    with connect() as conn:
        _lock(conn, owner, 'demo')
        conn.execute("UPDATE bot.customer_demo_observers SET enabled=false,last_status='not_run',last_signal=NULL,last_candle=NULL,updated_at=now() WHERE owner_id=%s", (owner,))
        conn.execute("UPDATE bot.customer_demo_auto SET armed=false,last_status='stopped',updated_at=now() WHERE owner_id=%s", (owner,))
        conn.execute('DELETE FROM bot.customer_strategy_drafts WHERE owner_id=%s', (owner,))
    return {'deleted':True, 'execution_enabled':False}
