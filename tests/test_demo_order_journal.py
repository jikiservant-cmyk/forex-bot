"""PostgreSQL durability/concurrency tests; broker is simulated."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from unittest.mock import Mock
import pgserver
import psycopg
from brokers.demo_order_journal import reserve, submit, refresh, get, recover_with_operation_id, set_entry_pause, get_entry_pause, set_entry_limits, get_entry_limits, JournalError
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import UnknownOutcome


class JournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='piplab-journal-')
        cls.pg=pgserver.get_server(Path(cls.temp.name)/'data',cleanup_mode='delete')
        cls.uri=cls.pg.get_uri()
        with psycopg.connect(cls.uri,autocommit=True) as db:
            db.execute('CREATE ROLE anon; CREATE ROLE authenticated; CREATE SCHEMA auth; CREATE TABLE auth.users (id uuid PRIMARY KEY)')
            db.execute(Path('migrations/001_bot_schema.sql').read_text())
            db.execute(Path('migrations/002_demo_order_intents.sql').read_text());db.execute(Path('migrations/003_demo_entry_controls.sql').read_text());db.execute(Path('migrations/009_demo_risk_reconciliation.sql').read_text());db.execute(Path('migrations/010_customer_live_manual.sql').read_text());db.execute(Path('migrations/011_live_reconciliation.sql').read_text());db.execute(Path('migrations/014_live_emergency_operations.sql').read_text());db.execute(Path('migrations/016_tenant_scoped_operation_ids.sql').read_text())
    @classmethod
    def tearDownClass(cls):
        cls.pg.cleanup();cls.temp.cleanup()
    def setUp(self):
        self.owner=str(uuid4());self.other=str(uuid4())
        with self.connect() as db:
            db.execute('TRUNCATE bot.demo_order_intents, bot.demo_entry_controls, bot.demo_entry_control_events CASCADE')
            db.execute('INSERT INTO auth.users(id) VALUES (%s),(%s)',(self.owner,self.other))
        self.client=Mock();self.client.account_id='123';self.client.open_market.return_value={'operation_id':'100'}
        self.order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1.01','take_profit_price':'1.2'}
    def connect(self):return psycopg.connect(self.uri)
    def test_submit_ack_refresh_and_isolation(self):
        rid=str(uuid4());result=submit(self.connect,self.client,self.owner,rid,self.order)
        self.assertEqual(result['state'],'acknowledged');self.assertEqual(get(self.connect,self.owner,'123',rid)['order'],self.order)
        with self.assertRaises(JournalError):get(self.connect,self.other,'123',rid)
        with self.assertRaises(JournalError):submit(self.connect,self.client,self.owner,str(uuid4()),self.order)
        self.client.operation_status.return_value={'operation_id':'100','status':'pending'}
        self.assertEqual(refresh(self.connect,self.client,self.owner,rid)['state'],'pending')
        self.client.operation_status.return_value={'operation_id':'100','status':'confirmed'}
        self.assertEqual(refresh(self.connect,self.client,self.owner,rid)['state'],'confirmed')
        self.assertEqual(submit(self.connect,self.client,self.owner,str(uuid4()),self.order)['state'],'acknowledged')
    def test_refresh_rejects_conflicting_broker_correlation_without_unblocking(self):
        rid=str(uuid4());submit(self.connect,self.client,self.owner,rid,self.order)
        for value in ({'status':'confirmed','operation_id':'101'},
                      {'status':'confirmed','operation_id':'100','client_request_id':str(uuid4())},
                      {'status':'confirmed','operation_id':'100','request_type':'close_position'},
                      {'status':'invented','operation_id':'100'}, {}):
            self.client.operation_status.return_value=value
            with self.subTest(value=value),self.assertRaises(JournalError):refresh(self.connect,self.client,self.owner,rid)
            self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'acknowledged')
            with self.assertRaises(JournalError):reserve(self.connect,self.owner,'123',str(uuid4()),self.order)

    def test_unknown_and_crashed_reservation_block_new_orders(self):
        self.client.open_market.side_effect=UnknownOutcome('timeout');rid=str(uuid4())
        self.assertEqual(submit(self.connect,self.client,self.owner,rid,self.order)['state'],'unknown')
        with self.assertRaises(JournalError):submit(self.connect,self.client,self.owner,str(uuid4()),self.order)
        self.assertEqual(self.client.open_market.call_count,1)
        with self.assertRaises(JournalError):submit(self.connect,self.client,self.owner,rid,self.order)
    def test_unknown_recovery_needs_exact_broker_request_and_type(self):
        rid=str(uuid4());self.client.open_market.side_effect=UnknownOutcome('timeout')
        self.assertEqual(submit(self.connect,self.client,self.owner,rid,self.order)['state'],'unknown')
        for evidence in ({'operation_id':'100','status':'confirmed'},
                         {'operation_id':'100','status':'confirmed','client_request_id':str(uuid4()),'request_type':'open_position'},
                         {'operation_id':'100','status':'confirmed','client_request_id':rid,'request_type':'cancel_order'},
                         {'operation_id':'101','status':'confirmed','client_request_id':rid,'request_type':'open_position'}):
            self.client.operation_status.return_value=evidence
            with self.subTest(evidence=evidence), self.assertRaises(JournalError):
                recover_with_operation_id(self.connect,self.client,self.owner,rid,'100')
            self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'unknown')
        self.client.operation_status.return_value={'operation_id':'100','status':'pending','client_request_id':rid,'request_type':'open_position'}
        recovered=recover_with_operation_id(self.connect,self.client,self.owner,rid,'100')
        self.assertEqual(recovered['state'],'pending');self.assertEqual(recovered['operation_id'],'100')
        with self.assertRaises(JournalError):reserve(self.connect,self.owner,'123',str(uuid4()),self.order)
        self.client.operation_status.return_value={'operation_id':'100','status':'confirmed'}
        self.assertEqual(refresh(self.connect,self.client,self.owner,rid)['state'],'confirmed')
        reserve(self.connect,self.owner,'123',str(uuid4()),self.order)

    def test_recovery_rejects_other_owner_and_reserved(self):
        rid=str(uuid4());reserve(self.connect,self.owner,'123',rid,self.order)
        with self.assertRaises(JournalError):recover_with_operation_id(self.connect,self.client,self.other,rid,'100')
        with self.assertRaises(JournalError):recover_with_operation_id(self.connect,self.client,self.owner,rid,'100')
        self.client.operation_status.assert_not_called()

    def test_process_crash_leaves_reservation_and_blocks_replay(self):
        self.client.open_market.side_effect=RuntimeError('simulated process failure')
        rid=str(uuid4())
        with self.assertRaises(RuntimeError):submit(self.connect,self.client,self.owner,rid,self.order)
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'reserved')
        with self.assertRaises(JournalError):submit(self.connect,self.client,self.owner,str(uuid4()),self.order)
        self.assertEqual(self.client.open_market.call_count,1)

    def test_preflight_failed_unblocks_but_never_reuses_request_id(self):
        rid=str(uuid4());self.client.open_market.side_effect=ExnessError('bad demo')
        self.assertEqual(submit(self.connect,self.client,self.owner,rid,self.order)['state'],'preflight_failed')
        with self.assertRaises(JournalError):submit(self.connect,self.client,self.owner,rid,self.order)
        self.assertEqual(submit(self.connect,self.client,self.owner,str(uuid4()),self.order)['state'],'preflight_failed')
    def test_concurrent_reservations_only_one_wins(self):
        def attempt(_):
            try:reserve(self.connect,self.owner,'123',str(uuid4()),self.order);return True
            except JournalError:return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt,range(8))),1)
    def test_owner_limits_apply_to_all_entry_reservations_and_are_audited(self):
        self.assertEqual(get_entry_limits(self.connect,self.owner,'123')['daily_entry_limit'],10)
        set_entry_limits(self.connect,self.owner,'123','0.02',1)
        with self.assertRaises(JournalError):set_entry_limits(self.connect,self.other,'123','0.01',1)
        for volume,limit in [('0',1),('0.11',1),('nan',1),('0.01',0),('0.01',True)]:
            with self.assertRaises(JournalError):set_entry_limits(self.connect,self.owner,'123',volume,limit)
        with self.assertRaises(JournalError):reserve(self.connect,self.owner,'123',str(uuid4()),{**self.order,'volume':'0.03'})
        rid=str(uuid4());self.client.open_market.side_effect=ExnessError('fail')
        self.assertEqual(submit(self.connect,self.client,self.owner,rid,self.order)['state'],'preflight_failed')
        with self.assertRaises(JournalError):reserve(self.connect,self.owner,'123',str(uuid4()),self.order)
        # Cancel/close do not count toward entry budgets.
        reserve(self.connect,self.owner,'123',str(uuid4()),{'kind':'cancel','order_id':'17'})
        with self.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM bot.demo_entry_limit_events').fetchone()[0],1)

    def test_limit_change_serializes_with_reservation(self):
        set_entry_limits(self.connect,self.owner,'123','0.10',10)
        def attempt(i):
            try:
                if i%2: set_entry_limits(self.connect,self.owner,'123','0.01',1)
                else: reserve(self.connect,self.owner,'123',str(uuid4()),{**self.order,'volume':'0.02'})
                return True
            except JournalError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(attempt,[0,1]))
        with self.assertRaises(JournalError):reserve(self.connect,self.owner,'123',str(uuid4()),{**self.order,'volume':'0.02'})

    def test_pause_blocks_entries_but_allows_exit_and_audits(self):
        self.assertFalse(get_entry_pause(self.connect,self.owner,'123')['entries_paused'])
        self.assertTrue(set_entry_pause(self.connect,self.owner,'123',True)['entries_paused'])
        with self.assertRaises(JournalError): reserve(self.connect,self.owner,'123',str(uuid4()),self.order)
        with self.assertRaises(JournalError): set_entry_pause(self.connect,self.other,'123',False)
        cancel={'kind':'cancel','order_id':'17'}
        reserve(self.connect,self.owner,'123',str(uuid4()),cancel)
        set_entry_pause(self.connect,self.owner,'123',True)  # idempotent, not duplicate audit
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM bot.demo_entry_control_events').fetchone()[0],1)
        set_entry_pause(self.connect,self.owner,'123',False)
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM bot.demo_entry_control_events').fetchone()[0],2)

    def test_pause_serializes_against_concurrent_entry_reservations(self):
        # A request that reserved before pause is in flight; after pause returns,
        # all later entry reservations must fail even across DB connections.
        set_entry_pause(self.connect,self.owner,'123',True)
        def attempt(_):
            try:reserve(self.connect,self.owner,'123',str(uuid4()),self.order);return True
            except JournalError:return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt,range(16))),0)
        self.assertTrue(get_entry_pause(self.connect,self.owner,'123')['entries_paused'])

    def test_daily_cap_counts_attempts_and_preserves_exit(self):
        # Failed preflight entries count conservatively; cancel/close do not.
        self.client.open_market.side_effect=ExnessError('preflight failed')
        for _ in range(10):
            self.assertEqual(submit(self.connect,self.client,self.owner,str(uuid4()),self.order)['state'],'preflight_failed')
        with self.assertRaises(JournalError): submit(self.connect,self.client,self.owner,str(uuid4()),self.order)
        self.assertEqual(self.client.open_market.call_count,10)
        self.client.cancel_order.return_value={'operation_id':'101'}
        self.assertEqual(submit(self.connect,self.client,self.owner,str(uuid4()),{'kind':'cancel','order_id':'7'})['state'],'acknowledged')

    def test_daily_cap_is_account_scoped(self):
        self.client.open_market.side_effect=ExnessError('preflight failed')
        for _ in range(10):submit(self.connect,self.client,self.owner,str(uuid4()),self.order)
        # A distinct account is unaffected by the first account's quota.
        self.client.account_id='456'
        self.assertEqual(submit(self.connect,self.client,self.owner,str(uuid4()),self.order)['state'],'preflight_failed')

    def test_browser_role_cannot_read(self):
        with self.connect() as db:
            db.execute('SET ROLE authenticated')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute('SELECT * FROM bot.demo_order_intents')
