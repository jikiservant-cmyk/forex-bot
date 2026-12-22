"""Owner-scoped encrypted connection repository and serialized demo access."""
import psycopg
from brokers.customer_vault import seal, unseal, VaultError
from brokers.exness_demo import check_demo, check_live_read_only, ExnessError, trusted_origin


def _lock(conn, owner, environment):
    # Serialize connect/disconnect for this user and environment, including
    # provider verification, so an older connection cannot reappear after disconnect.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f'exness-connection:{owner}:{environment}',))


def _require_no_unresolved(conn, owner, environment):
    # Do not strand an ambiguous operation by changing the account used to
    # reconcile it. Customer demo mutations hold this same owner lock.
    if environment == 'demo':
        row = conn.execute("""SELECT 1 FROM bot.customer_exness_connections c
            JOIN bot.demo_order_intents i ON i.account_id=c.account_id AND i.owner_id=c.owner_id
            WHERE c.owner_id=%s AND c.environment='demo'
              AND i.state IN ('reserved','unknown','acknowledged','pending') LIMIT 1""", (owner,)).fetchone()
        if row:
            raise VaultError('Unresolved demo operation; reconcile before changing connection')
    elif environment == 'live':
        # Preserve credentials needed to reconcile emergency actions too.
        if conn.execute("SELECT to_regclass('bot.live_emergency_operations')").fetchone()[0] is not None:
            pending=conn.execute("""SELECT 1 FROM bot.customer_exness_connections c JOIN bot.live_emergency_operations i
                ON i.account_id=c.account_id AND i.owner_id=c.owner_id WHERE c.owner_id=%s AND c.environment='live'
                AND i.state IN ('reserved','unknown','acknowledged','pending') LIMIT 1""",(owner,)).fetchone()
            if pending:raise VaultError('Unresolved emergency operation; reconcile before changing connection')
        row = conn.execute("""SELECT 1 FROM bot.customer_exness_connections c JOIN bot.live_order_intents i
            ON i.account_id=c.account_id AND i.owner_id=c.owner_id WHERE c.owner_id=%s AND c.environment='live'
            AND i.state IN ('reserved','unknown','acknowledged','pending') LIMIT 1""", (owner,)).fetchone()
        if row:
            raise VaultError('Unresolved real operation; reconcile before changing connection')


def create(connect, key, owner, environment, gateway, account_id, api_key, private_key, *, verifier=None):
    try:
        gateway = trusted_origin(gateway)
    except ExnessError:
        raise VaultError('Connection unavailable') from None
    # Validate and encrypt BEFORE network requests; private material never goes
    # into the SQL log. A verifier cannot receive unvalidated URL or credentials.
    ciphertext = seal(key, owner, environment, account_id, gateway, api_key, private_key)
    # Preserve legacy records for inspection, but never create new alternate
    # spellings that could bypass account-scoped journals and risk controls.
    if account_id != str(int(account_id)):
        raise VaultError('Connection unavailable')
    with connect() as conn:
        _lock(conn, owner, environment)
        # All normal application registrations acquire the same numeric-account
        # lock before checking. This is not a DB uniqueness constraint and does
        # not protect writes made outside this code path.
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f'exness-account:{environment}:{account_id}',))
        _require_no_unresolved(conn, owner, environment)
        conflicts=conn.execute("""SELECT 1 FROM bot.customer_exness_connections
            WHERE environment=%s AND account_id::numeric=%s::numeric AND (owner_id<>%s OR account_id<>%s) LIMIT 1""",
            (environment,account_id,owner,account_id)).fetchone()
        # Historical controls can outlive a disconnect. Never silently reset or
        # transfer their ownership by registering another spelling/owner.
        query = ("SELECT 1 FROM bot.demo_entry_controls WHERE account_id::numeric=%s::numeric AND (owner_id<>%s OR account_id<>%s) LIMIT 1"
                 if environment == 'demo' else
                 "SELECT 1 FROM bot.live_entry_controls WHERE account_id::numeric=%s::numeric AND (owner_id<>%s OR account_id<>%s) LIMIT 1")
        prior=conn.execute(query, (account_id,owner,account_id)).fetchone()
        if conflicts or prior:
            raise VaultError('Connection unavailable')
        try:
            fn = verifier or (check_demo if environment == 'demo' else check_live_read_only)
            fn(gateway, account_id, api_key, private_key)
        except ExnessError:
            raise VaultError('Connection verification unavailable') from None
        if environment == 'demo':
            conn.execute("UPDATE bot.customer_demo_observers SET enabled=false,last_status='not_run',last_signal=NULL,last_candle=NULL,updated_at=now() WHERE owner_id=%s", (owner,))
            conn.execute("UPDATE bot.customer_demo_auto SET armed=false,last_status='stopped',updated_at=now() WHERE owner_id=%s", (owner,))
        conn.execute('''INSERT INTO bot.customer_exness_connections
            (owner_id, environment, account_id, gateway, credential_ciphertext, key_version)
            VALUES (%s,%s,%s,%s,%s,1)
            ON CONFLICT (owner_id, environment) DO UPDATE SET
              account_id=EXCLUDED.account_id, gateway=EXCLUDED.gateway,
              credential_ciphertext=EXCLUDED.credential_ciphertext, key_version=1,
              verified_at=now(), updated_at=now(), connection_revision=gen_random_uuid()''', (owner, environment, account_id, gateway, ciphertext))
    return {'environment':environment, 'status':'verified', 'account_id':account_id, 'trading_enabled':False}


def list_metadata(connect, owner):
    with connect() as conn:
        rows = conn.execute('''SELECT environment, account_id, verified_at FROM bot.customer_exness_connections
                               WHERE owner_id=%s ORDER BY environment''', (owner,)).fetchall()
    return [{'environment':r[0], 'account_id':r[1], 'verified_at':r[2].isoformat(), 'trading_enabled':False} for r in rows]


def disconnect(connect, owner, environment):
    if environment not in ('demo','live'):
        raise VaultError('Invalid environment')
    with connect() as conn:
        _lock(conn, owner, environment)
        _require_no_unresolved(conn, owner, environment)
        if environment == 'demo':
            conn.execute("UPDATE bot.customer_demo_observers SET enabled=false,last_status='not_run',last_signal=NULL,last_candle=NULL,updated_at=now() WHERE owner_id=%s", (owner,))
            conn.execute("UPDATE bot.customer_demo_auto SET armed=false,last_status='stopped',updated_at=now() WHERE owner_id=%s", (owner,))
        conn.execute('DELETE FROM bot.customer_exness_connections WHERE owner_id=%s AND environment=%s', (owner, environment))
    # Does not revoke upstream keys, cancel orders or close positions.
    return {'environment':environment, 'disconnected':True}


def get_credentials(connect, key, owner, environment):
    """Internal-only primitive for future authorized workflows; never exposed as an API."""
    if environment not in ('demo','live'):
        raise VaultError('Invalid environment')
    with connect() as conn:
        row = conn.execute('''SELECT account_id, gateway, credential_ciphertext, key_version
                              FROM bot.customer_exness_connections WHERE owner_id=%s AND environment=%s''', (owner, environment)).fetchone()
    if row is None or row[3] != 1:
        raise VaultError('Connection unavailable')
    credentials = unseal(key, owner, environment, row[0], row[1], bytes(row[2]))
    return {'account_id':row[0], 'gateway':row[1], **credentials}


def use_connection(connect, key, owner, environment, operation, expected_revision=None):
    """Use credentials while serialized against disconnect/replacement.

    This is for bounded read-only operations only. The callback must never be
    exposed as a user-supplied function, return credentials, or mutate broker
    state. An in-flight read finishes before a disconnect can return.
    """
    if environment not in ('demo', 'live'):
        raise VaultError('Connection unavailable')
    with connect() as conn:
        _lock(conn, owner, environment)
        row = conn.execute('''SELECT account_id, gateway, credential_ciphertext, key_version, connection_revision
            FROM bot.customer_exness_connections WHERE owner_id=%s AND environment=%s''', (owner, environment)).fetchone()
        if row is None or row[3] != 1:
            raise VaultError('Connection unavailable')
        revision = str(row[4])
        if expected_revision is not None and expected_revision != revision:
            raise VaultError('Connection changed; start again')
        creds = unseal(key, owner, environment, row[0], row[1], bytes(row[2]))
        result = operation(row[1], row[0], creds['api_key'], creds['private_key'])
    return result, revision


def use_demo_order_connection(connect, key, owner, operation):
    """Internal-only demo mutation/recovery callback under connection lock.

    The operation must use the demo-only adapter and durable order journal. The
    transaction and lock last until it returns; disconnect/replacement waits.
    A lost process leaves the journal reservation untouched. Never pass a user
    supplied callback or return credentials. This primitive is never for live.
    """
    with connect() as conn:
        _lock(conn, owner, 'demo')
        row = conn.execute("""SELECT account_id,gateway,credential_ciphertext,key_version
            FROM bot.customer_exness_connections WHERE owner_id=%s AND environment='demo'""", (owner,)).fetchone()
        if row is None or row[3] != 1:
            raise VaultError('Demo connection unavailable')
        creds = unseal(key, owner, 'demo', row[0], row[1], bytes(row[2]))
        return operation(row[1], row[0], creds['api_key'], creds['private_key'])


def use_live_order_connection(connect, key, owner, operation):
    """Internal live-only callback. Caller must enforce consent, gate and journal."""
    with connect() as conn:
        _lock(conn,owner,'live')
        row=conn.execute("""SELECT account_id,gateway,credential_ciphertext,key_version
            FROM bot.customer_exness_connections WHERE owner_id=%s AND environment='live'""",(owner,)).fetchone()
        if row is None or row[3]!=1:raise VaultError('Real connection unavailable')
        credentials=unseal(key,owner,'live',row[0],row[1],bytes(row[2]))
        return operation(row[1],row[0],credentials['api_key'],credentials['private_key'])
