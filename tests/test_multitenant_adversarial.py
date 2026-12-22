"""Tenant-boundary challenges: disposable PostgreSQL and simulated providers.

No hosted project or real broker is used. Database backend is a privileged role;
these tests check server-enforced scoping rather than proving deployment roles.
"""
import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pgserver
import psycopg
from psycopg.types.json import Jsonb
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import app
from brokers.customer_connections import create


class TenantBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix='piplab-tenant-challenge-')
        cls.pg=pgserver.get_server(Path(cls.tmp.name)/'data',cleanup_mode='delete')
        cls.uri=cls.pg.get_uri()
        with psycopg.connect(cls.uri,autocommit=True) as db:
            db.execute('CREATE ROLE anon; CREATE ROLE authenticated; CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY)')
            for file in sorted(Path('migrations').glob('*.sql')):db.execute(file.read_text())

    @classmethod
    def tearDownClass(cls):
        cls.pg.cleanup();cls.tmp.cleanup()

    def connect(self):return psycopg.connect(self.uri)

    def setUp(self):
        self.a=str(uuid4());self.b=str(uuid4());self.key=os.urandom(32)
        self.secret=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        with self.connect() as db:
            db.execute('TRUNCATE auth.users CASCADE')
            db.execute('INSERT INTO auth.users(id) VALUES (%s),(%s)',(self.a,self.b))
        for owner,account in ((self.a,'123'),(self.b,'456')):
            for environment in ('demo','live'):
                create(self.connect,self.key,owner,environment,'https://gateway.exness.com',account,'key-'+account,self.secret,verifier=lambda *args:None)

    def test_browser_roles_cannot_access_any_bot_table_or_sequence(self):
        with self.connect() as db:
            tables=db.execute("""SELECT c.relname,c.relrowsecurity,
                has_table_privilege('anon',c.oid,'SELECT,INSERT,UPDATE,DELETE'),
                has_table_privilege('authenticated',c.oid,'SELECT,INSERT,UPDATE,DELETE')
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname='bot' AND c.relkind IN ('r','p') ORDER BY c.relname""").fetchall()
            self.assertGreaterEqual(len(tables),20)
            for name,rls,anon_access,auth_access in tables:
                with self.subTest(table=name):
                    self.assertTrue(rls);self.assertFalse(anon_access);self.assertFalse(auth_access)
            for role in ('anon','authenticated'):
                self.assertFalse(db.execute('SELECT has_schema_privilege(%s,\'bot\',\'USAGE\')',(role,)).fetchone()[0])
                seq=db.execute("""SELECT c.relname,has_sequence_privilege(%s,c.oid,'USAGE,SELECT,UPDATE')
                     FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='bot' AND c.relkind='S'""",(role,)).fetchall()
                self.assertTrue(seq)
                self.assertFalse(any(row[1] for row in seq))

    def test_other_tenant_cannot_preclaim_an_armed_live_authorization(self):
        from brokers.customer_live_auto import arm
        from brokers.live_order_journal import entry_control, reserve, LiveJournalError
        entry_control(self.connect,self.a,'123',False);entry_control(self.connect,self.b,'456',False)
        authorization=arm(self.connect,self.a,'123','EURUSD','M15','buy','1','2')['authorization_id']
        order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        # An ID becoming known outside the tenant must not let another tenant
        # occupy its database-wide primary key before the strategy executes.
        with self.assertRaises(LiveJournalError):reserve(self.connect,self.b,'456',authorization,order)
        reserve(self.connect,self.a,'123',authorization,order)
        with self.connect() as db:
            self.assertEqual(str(db.execute('SELECT owner_id FROM bot.live_order_intents WHERE request_id=%s',(authorization,)).fetchone()[0]),self.a)

    def test_two_tenant_idor_attempts_do_not_read_or_mutate_victim(self):
        victim_demo=str(uuid4());victim_live=str(uuid4());victim_emergency=str(uuid4())
        order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        with self.connect() as db:
            db.execute("INSERT INTO bot.demo_order_intents(request_id,owner_id,account_id,payload,state,operation_id) VALUES (%s,%s,'123',%s,'acknowledged','9')",(victim_demo,self.a,Jsonb(order)))
            db.execute("INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state,operation_id) VALUES (%s,%s,'123',%s,'acknowledged','9')",(victim_live,self.a,Jsonb(order)))
            db.execute("INSERT INTO bot.live_emergency_operations(request_id,owner_id,account_id,kind,target_id,state,operation_id) VALUES (%s,%s,'123','close','7','acknowledged','9')",(victim_emergency,self.a))
            db.execute("INSERT INTO bot.live_entry_controls(account_id,owner_id,entries_paused) VALUES ('123',%s,true),('456',%s,true)",(self.a,self.b))
            revision=db.execute("SELECT connection_revision FROM bot.customer_exness_connections WHERE owner_id=%s AND environment='live'",(self.a,)).fetchone()[0]
            db.execute("INSERT INTO bot.customer_live_auto(owner_id,account_id,connection_revision,authorization_id,instrument,timeframe,side,stop_loss_price,take_profit_price,armed) VALUES (%s,'123',%s,%s,'EURUSD','M15','buy','1','2',true)",(self.a,revision,uuid4()))
            db.execute("INSERT INTO bot.live_risk_monitor(owner_id,connection_revision,last_check,last_status) VALUES (%s,%s,clock_timestamp(),'ok')",(self.a,revision))
        calls=[]
        class FakeClient:
            def __init__(self,gateway,account,api_key,private_key):
                self.account_id=account
                if account!='456':raise AssertionError('wrong tenant credential selected')
            def operation_status(self,*args):calls.append(args);raise AssertionError('victim operation reached provider')
        values={'DATABASE_URL':self.uri,'PIPLAB_BROKER_VAULT_KEY':base64.urlsafe_b64encode(self.key).rstrip(b'=').decode(),
                'CUSTOMER_EXNESS_ENABLED':'true','CUSTOMER_DEMO_TRADING_ENABLED':'true','CUSTOMER_LIVE_TRADING_ENABLED':'true'}
        client=TestClient(app.app,base_url='https://testserver');hdr={'Authorization':'Bearer tenant-b'}
        try:
            with patch.multiple(app,**values),patch('app.throttle_session_validation'),patch('app.throttle_exness_check'), \
                 patch('app.authenticated_user',side_effect=lambda token:{'tenant-a':self.a,'tenant-b':self.b}[token]), \
                 patch('app.DemoTradingClient',side_effect=FakeClient),patch('app.LiveTradingClient',side_effect=FakeClient):
                connections=client.get('/api/customer/exness',headers=hdr).json()['connections']
                self.assertEqual({c['account_id'] for c in connections},{'456'})
                for env in ('demo','live'):
                    self.assertEqual(client.get(f'/api/customer/exness/{env}/orders',headers=hdr).json()['items'],[])
                self.assertEqual(client.get('/api/customer/exness/live/emergency-operations',headers=hdr).json()['items'],[])
                self.assertEqual(client.post(f'/api/customer/exness/demo/orders/{victim_demo}/refresh',headers=hdr).status_code,404)
                self.assertEqual(client.post(f'/api/customer/exness/demo/orders/{victim_demo}/recover',headers=hdr,json={'operation_id':'9'}).status_code,409)
                self.assertEqual(client.post(f'/api/customer/exness/live/orders/{victim_live}/refresh',headers=hdr).status_code,409)
                self.assertEqual(client.post(f'/api/customer/exness/live/orders/{victim_live}/recover',headers=hdr,json={'operation_id':'9'}).status_code,409)
                self.assertEqual(client.post(f'/api/customer/exness/live/emergency-operations/{victim_emergency}/refresh',headers=hdr,json={'operation_id':'9'}).status_code,409)
                self.assertFalse(client.get('/api/customer/exness/live/automation',headers=hdr).json()['armed'])
                self.assertEqual(client.get('/api/customer/exness/live/risk-monitor',headers=hdr).json()['status'],'not_observed')
                self.assertEqual(client.post('/api/customer/exness/live/entry-control',headers=hdr,json={'paused':False,'confirm_real_money':True,'confirm_account_id':'123'}).status_code,503)
                self.assertEqual(client.post('/api/customer/exness/live/entry-control',headers=hdr,json={'paused':True,'owner_id':self.a}).status_code,422)
                self.assertTrue(client.post('/api/customer/exness/live/entry-control',headers=hdr,json={'paused':True}).json()['entries_paused'])
                self.assertEqual(calls,[])
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT state FROM bot.demo_order_intents WHERE request_id=%s',(victim_demo,)).fetchone()[0],'acknowledged')
                self.assertEqual(db.execute('SELECT state FROM bot.live_order_intents WHERE request_id=%s',(victim_live,)).fetchone()[0],'acknowledged')
                self.assertEqual(db.execute('SELECT state FROM bot.live_emergency_operations WHERE request_id=%s',(victim_emergency,)).fetchone()[0],'acknowledged')
                self.assertTrue(db.execute('SELECT armed FROM bot.customer_live_auto WHERE owner_id=%s',(self.a,)).fetchone()[0])
                self.assertTrue(db.execute("SELECT entries_paused FROM bot.live_entry_controls WHERE account_id='123'").fetchone()[0])
        finally:
            app.app.dependency_overrides.clear();client.close()

    def test_shared_request_id_namespace_is_scoped_per_tenant(self):
        from brokers.live_order_journal import reserve as live_reserve, transition as live_transition, get as live_get, recent as live_recent, entry_control, LiveJournalError
        from brokers.demo_order_journal import reserve as demo_reserve
        from brokers.live_emergency import submit as emergency_submit
        shared=str(uuid4())
        order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        with self.connect() as db:
            # A hostile or legacy direct-SQL writer plants rows keyed with a
            # request id the victim will also use, under the attacker's identity.
            db.execute("INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state) VALUES (%s,%s,'456',%s,'reserved')",(shared,self.b,Jsonb(order)))
            db.execute("INSERT INTO bot.demo_order_intents(request_id,owner_id,account_id,payload,state) VALUES (%s,%s,'456',%s,'reserved')",(shared,self.b,Jsonb(order)))
            db.execute("INSERT INTO bot.live_emergency_operations(request_id,owner_id,account_id,kind,target_id,state) VALUES (%s,%s,'456','close','7','reserved')",(shared,self.b))
        entry_control(self.connect,self.a,'123',False)
        live_reserve(self.connect,self.a,'123',shared,order)
        demo_reserve(self.connect,self.a,'123',shared,order)
        live_transition(self.connect,self.a,'123',shared,['reserved'],'acknowledged','5')
        class FakeEmergency:
            account_id='123'
            def snapshot(self):return {'positions':[{'position_id':'7'}]}
            def close_position(self,*,request_id,position_id):return {'operation_id':'9'}
        self.assertEqual(emergency_submit(self.connect,FakeEmergency(),self.a,shared,'close','7')['state'],'acknowledged')
        with self.connect() as db:
            rows=db.execute('SELECT owner_id,account_id,state,operation_id FROM bot.live_order_intents WHERE request_id=%s',(shared,)).fetchall()
            self.assertEqual(sorted((str(r[0]),r[1],r[2],r[3]) for r in rows),
                sorted(((self.a,'123','acknowledged','5'),(self.b,'456','reserved',None))))
            rows=db.execute('SELECT owner_id,account_id,state FROM bot.demo_order_intents WHERE request_id=%s',(shared,)).fetchall()
            self.assertEqual(sorted((str(r[0]),r[1],r[2]) for r in rows),
                sorted(((self.a,'123','reserved'),(self.b,'456','reserved'))))
            rows=db.execute('SELECT owner_id,account_id,state,operation_id FROM bot.live_emergency_operations WHERE request_id=%s',(shared,)).fetchall()
            self.assertEqual(sorted((str(r[0]),r[1],r[2],r[3]) for r in rows),
                sorted(((self.a,'123','acknowledged','9'),(self.b,'456','reserved',None))))
        self.assertEqual(live_get(self.connect,self.a,'123',shared)['state'],'acknowledged')
        self.assertEqual([r['state'] for r in live_recent(self.connect,self.a,'123')],['acknowledged'])
        with self.assertRaises(LiveJournalError):live_get(self.connect,self.b,'123',shared)

    def test_cross_tenant_reconciliation_uses_only_the_owner_row_and_credentials(self):
        from brokers.live_reconciliation import reconcile_one as live_reconcile, run_batch as live_run_batch
        from brokers.demo_reconciliation import reconcile_one as demo_reconcile, run_batch as demo_run_batch
        a_req=str(uuid4());b_req=str(uuid4())
        order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        with self.connect() as db:
            for table in ('bot.live_order_intents','bot.demo_order_intents'):
                db.execute(f"INSERT INTO {table}(request_id,owner_id,account_id,payload,state,operation_id) VALUES (%s,%s,'123',%s,'acknowledged','9')",(a_req,self.a,Jsonb(order)))
                db.execute(f"INSERT INTO {table}(request_id,owner_id,account_id,payload,state,operation_id) VALUES (%s,%s,'456',%s,'acknowledged','8')",(b_req,self.b,Jsonb(order)))
        calls=[]
        def factory(gateway,account,api_key,private_key):
            calls.append(('init',account))
            class C:
                def operation_status(self,operation_id):
                    want={'9':'123','8':'456'}.get(operation_id)
                    if want != account:raise AssertionError('cross-tenant credential use')
                    calls.append(('status',account,operation_id))
                    return {'operation_id':operation_id,'status':'confirmed',
                            'client_request_id':{('123','9'):a_req,('456','8'):b_req}[(account,operation_id)],
                            'request_type':'open_position'}
            return C()
        # A foreign request id resolves to nothing in the caller's namespace.
        self.assertEqual(live_reconcile(self.connect,self.key,self.b,a_req,client_factory=factory),'not_eligible')
        self.assertEqual(demo_reconcile(self.connect,self.key,self.b,a_req,client_factory=factory),'not_eligible')
        self.assertEqual(calls,[])
        self.assertEqual(sorted(live_run_batch(self.connect,self.key,client_factory=factory)),['complete','complete'])
        self.assertEqual(sorted(demo_run_batch(self.connect,self.key,client_factory=factory)),['complete','complete'])
        self.assertEqual(sorted(c for c in calls if c[0]=='init'),[('init','123'),('init','123'),('init','456'),('init','456')])
        with self.connect() as db:
            for table in ('bot.live_order_intents','bot.demo_order_intents'):
                states=db.execute(f'SELECT request_id,state FROM {table} ORDER BY request_id').fetchall()
                self.assertEqual([(str(r[0]),r[1]) for r in states],sorted([(a_req,'confirmed'),(b_req,'confirmed')]))
            for table in ('bot.live_reconcile_schedule','bot.demo_reconcile_schedule'):
                rows=db.execute(f'SELECT owner_id,request_id,status FROM {table}').fetchall()
                self.assertEqual(sorted((str(r[0]),str(r[1]),r[2]) for r in rows),
                    sorted(((self.a,a_req,'complete'),(self.b,b_req,'complete'))))
        self.assertEqual(live_reconcile(self.connect,self.key,self.b,a_req,client_factory=factory),'not_eligible')

    def test_vault_ciphertext_is_bound_to_its_tenant_and_identity(self):
        from brokers.customer_vault import seal,unseal,VaultError
        gateway='https://gateway.exness.com'
        ciphertext=seal(self.key,self.a,'live','123',gateway,'key-123',self.secret)
        self.assertEqual(unseal(self.key,self.a,'live','123',gateway,ciphertext)['api_key'],'key-123')
        for key,owner,environment,account in ((self.key,self.b,'live','123'),(self.key,self.a,'demo','123'),
                                               (self.key,self.a,'live','456'),(self.key,self.b,'demo','456'),
                                               (self.key,self.a,'live','0123'),(os.urandom(32),self.a,'live','123')):
            with self.assertRaises(VaultError):
                unseal(key,owner,environment,account,gateway,ciphertext)
        with self.assertRaises(VaultError):
            unseal(self.key,self.a,'live','123','https://other.gateway',ciphertext)
