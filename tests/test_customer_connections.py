"""Functional customer-vault isolation tests with disposable PostgreSQL and fake Exness."""
import base64
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
import pgserver
import psycopg
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import app
from brokers.customer_vault import VaultError, seal, unseal, load_vault_key
from brokers.customer_connections import create, list_metadata, disconnect, get_credentials, use_connection
from brokers.exness_demo import ExnessError


def key_text(key):return base64.urlsafe_b64encode(key).rstrip(b'=').decode()

class VaultTests(unittest.TestCase):
    def setUp(self):
        self.key=os.urandom(32);self.owner=str(uuid4());self.other=str(uuid4())
        self.private=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    def test_key_validation_and_encrypt_decrypt(self):
        self.assertEqual(load_vault_key(key_text(self.key)),self.key)
        for invalid in ('short', '!'*43, '', None):
            with self.assertRaises(VaultError):load_vault_key(invalid)
        ciphertext=seal(self.key,self.owner,'demo','123','https://gateway.exness.com','api-key',self.private)
        self.assertNotIn(b'api-key',ciphertext);self.assertNotIn(b'PRIVATE',ciphertext)
        self.assertEqual(unseal(self.key,self.owner,'demo','123','https://gateway.exness.com',ciphertext)['private_key'],self.private)
        for owner,env,account,gateway in [(self.other,'demo','123','https://gateway.exness.com'),(self.owner,'live','123','https://gateway.exness.com'),(self.owner,'demo','124','https://gateway.exness.com'),(self.owner,'demo','123','https://other.exness.com')]:
            with self.assertRaises(VaultError):unseal(self.key,owner,env,account,gateway,ciphertext)
        with self.assertRaises(VaultError):unseal(os.urandom(32),self.owner,'demo','123','https://gateway.exness.com',ciphertext)
        with self.assertRaises(VaultError):unseal(self.key,self.owner,'demo','123','https://gateway.exness.com',ciphertext[:-1]+bytes([ciphertext[-1]^1]))
    def test_invalid_credentials_or_untrusted_gateway_are_rejected(self):
        for args in [('demo','123','https://evil.test','key',self.private),('demo','-1','https://gateway.exness.com','key',self.private),('live','123','https://gateway.exness.com','key','invalid')]:
            with self.assertRaises(VaultError):seal(self.key,self.owner,*args)


class CustomerConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix='piplab-customer-vault-');cls.pg=pgserver.get_server(Path(cls.tmp.name)/'data',cleanup_mode='delete');cls.uri=cls.pg.get_uri()
        with psycopg.connect(cls.uri,autocommit=True) as db:
            db.execute('CREATE ROLE anon; CREATE ROLE authenticated; CREATE SCHEMA auth; CREATE TABLE auth.users (id uuid PRIMARY KEY)')
            db.execute(Path('migrations/001_bot_schema.sql').read_text());db.execute(Path('migrations/002_demo_order_intents.sql').read_text());db.execute(Path('migrations/003_demo_entry_controls.sql').read_text());db.execute(Path('migrations/009_demo_risk_reconciliation.sql').read_text());db.execute(Path('migrations/010_customer_live_manual.sql').read_text());db.execute(Path('migrations/011_live_reconciliation.sql').read_text());db.execute(Path('migrations/012_customer_live_auto.sql').read_text());db.execute(Path('migrations/013_live_observed_equity.sql').read_text());db.execute(Path('migrations/014_live_emergency_operations.sql').read_text());db.execute(Path('migrations/015_live_risk_monitor.sql').read_text());db.execute(Path('migrations/004_customer_exness_connections.sql').read_text());db.execute(Path('migrations/005_customer_exness_revision.sql').read_text());db.execute(Path('migrations/006_customer_strategy_drafts.sql').read_text());db.execute(Path('migrations/007_customer_demo_observer.sql').read_text());db.execute(Path('migrations/008_customer_demo_auto.sql').read_text());db.execute(Path('migrations/016_tenant_scoped_operation_ids.sql').read_text())
    @classmethod
    def tearDownClass(cls):cls.pg.cleanup();cls.tmp.cleanup()
    def setUp(self):
        self.owner=str(uuid4());self.other=str(uuid4());self.key=os.urandom(32)
        self.private=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        with self.connect() as db:
            db.execute('TRUNCATE bot.live_risk_monitor, bot.live_emergency_operations, bot.live_equity_observations, bot.customer_live_auto, bot.live_reconcile_schedule, bot.live_order_intents, bot.live_entry_control_events, bot.live_entry_controls, bot.demo_reconcile_schedule, bot.demo_entry_limit_events, bot.demo_order_intents, bot.demo_entry_control_events, bot.demo_entry_controls, bot.customer_demo_auto, bot.customer_demo_observers, bot.customer_strategy_drafts, bot.customer_exness_connections');db.execute('INSERT INTO auth.users(id) VALUES (%s),(%s)',(self.owner,self.other))
    def connect(self):return psycopg.connect(self.uri)
    def add(self,owner=None,env='demo',verifier=lambda *a:None):
        return create(self.connect,self.key,owner or self.owner,env,'https://gateway.exness.com','123','private-api-key',self.private,verifier=verifier)
    def test_new_connection_rejects_numeric_aliases_and_previous_owner(self):
        from brokers.demo_order_journal import set_entry_pause
        for account in ('0123','000','00'):
            with self.subTest(account=account),self.assertRaises(VaultError):
                create(self.connect,self.key,self.owner,'demo','https://gateway.exness.com',account,'key',self.private,verifier=lambda *a:None)
        self.add();set_entry_pause(self.connect,self.owner,'123',True)
        disconnect(self.connect,self.owner,'demo')
        with self.assertRaises(VaultError):self.add(owner=self.other)
        # The original owner can reconnect without silently resetting controls.
        self.add()
        with self.connect() as db:self.assertTrue(db.execute("SELECT entries_paused FROM bot.demo_entry_controls WHERE account_id='123'").fetchone()[0])

    def test_legacy_alias_conflict_is_rejected_without_mutating_legacy_record(self):
        cipher=seal(self.key,self.owner,'demo','0123','https://gateway.exness.com','key',self.private)
        with self.connect() as db:
            db.execute("INSERT INTO bot.customer_exness_connections(owner_id,environment,account_id,gateway,credential_ciphertext,key_version) VALUES (%s,'demo','0123','https://gateway.exness.com',%s,1)",(self.owner,cipher))
        with self.assertRaises(VaultError):self.add(owner=self.other)
        with self.assertRaises(VaultError):self.add(owner=self.owner)
        self.assertEqual(get_credentials(self.connect,self.key,self.owner,'demo')['account_id'],'0123')

    def test_concurrent_account_claims_only_one_owner_succeeds(self):
        def attempt(owner):
            try:self.add(owner=owner);return True
            except VaultError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,[self.owner,self.other]))
        self.assertEqual(sum(results),1)
        with self.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM bot.customer_exness_connections WHERE environment='demo' AND account_id='123'").fetchone()[0],1)

    def test_offline_vault_rotation_is_atomic_and_preserves_identity(self):
        from brokers.vault_rotation import rotate_all
        self.add(env='demo');self.add(env='live')
        new=os.urandom(32)
        self.assertEqual(rotate_all(self.connect,self.key,new),2)
        for env in ('demo','live'):
            self.assertEqual(get_credentials(self.connect,new,self.owner,env)['api_key'],'private-api-key')
            with self.assertRaises(VaultError):get_credentials(self.connect,self.key,self.owner,env)
        with self.assertRaises(VaultError):rotate_all(self.connect,new,new)
        self.assertEqual(get_credentials(self.connect,new,self.owner,'live')['api_key'],'private-api-key')

    def test_vault_rotation_rolls_back_all_rows_on_invalid_ciphertext(self):
        from brokers.vault_rotation import rotate_all
        self.add(env='demo');self.add(env='live');new=os.urandom(32)
        with self.connect() as db:db.execute("UPDATE bot.customer_exness_connections SET credential_ciphertext=%s WHERE owner_id=%s AND environment='live'",(os.urandom(40),self.owner))
        with self.assertRaises(VaultError):rotate_all(self.connect,self.key,new)
        self.assertEqual(get_credentials(self.connect,self.key,self.owner,'demo')['api_key'],'private-api-key')
        with self.assertRaises(VaultError):get_credentials(self.connect,new,self.owner,'demo')

    def test_strategy_draft_api_is_owner_scoped_and_never_enables_execution(self):
        client=TestClient(app.app,base_url='https://testserver')
        values={'CUSTOMER_EXNESS_ENABLED':'true','DATABASE_URL':self.uri}
        url='/api/customer/exness/demo/strategy-draft'
        try:
            with patch.multiple(app,**values):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.put(url,json={'instrument':'EURUSD','timeframe':'M15'}).status_code,503)
                self.add()
                self.assertEqual(client.put(url,json={'instrument':'EURUSD','timeframe':'M15','enabled':True}).status_code,422)
                self.assertEqual(client.put(url,json={'instrument':'<script>','timeframe':'M15'}).status_code,422)
                result=client.put(url,json={'instrument':'EURUSD','timeframe':'M15'})
                self.assertEqual(result.status_code,200);self.assertFalse(result.json()['execution_enabled'])
                self.assertEqual(client.get(url).json()['draft']['status'],'draft')
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertIsNone(client.get(url).json()['draft'])
                client.delete(url)
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertIsNotNone(client.get(url).json()['draft'])
                self.add()
                self.assertEqual(client.get(url).json()['draft']['status'],'connection_changed')
                client.put(url,json={'instrument':'GBPUSD','timeframe':'H1'})
                disconnect(self.connect,self.owner,'demo')
                self.assertEqual(client.get(url).json()['draft']['status'],'connection_changed')
                client.delete(url);self.assertIsNone(client.get(url).json()['draft'])
                insecure=TestClient(app.app,base_url='http://testserver')
                try:self.assertEqual(insecure.get(url).status_code,400)
                finally:insecure.close()
        finally:app.app.dependency_overrides.clear();client.close()

    def test_observer_opt_in_isolation_worker_and_stop_race(self):
        from brokers.customer_strategy import save
        from brokers.customer_observer import set_enabled, status, run_batch, run_one, ObserverError
        from datetime import datetime, timedelta, timezone
        with self.assertRaises(ObserverError):set_enabled(self.connect,self.owner,True)
        self.add();save(self.connect,self.owner,'EURUSD','M15')
        self.assertFalse(status(self.connect,self.owner)['enabled'])
        set_enabled(self.connect,self.owner,True)
        self.assertFalse(status(self.connect,self.other)['enabled'])
        entered=threading.Event();release=threading.Event()
        class Fake:
            def __init__(self,*args):pass
            def recent_candles(self,instrument,timeframe):
                self_args=(instrument,timeframe);assert self_args==('EURUSD','M15')
                entered.set();assert release.wait(5)
                now=datetime.now(timezone.utc).replace(second=0,microsecond=0)
                return {'candles':[{'time':(now-timedelta(minutes=15*(29-i))).isoformat(),'close':1+i*.001} for i in range(30)]}
        with ThreadPoolExecutor(max_workers=2) as pool:
            work=pool.submit(run_one,self.connect,self.key,self.owner,client_factory=Fake)
            self.assertTrue(entered.wait(5))
            stopping=pool.submit(set_enabled,self.connect,self.owner,False);time.sleep(.1)
            self.assertFalse(stopping.done());release.set();self.assertEqual(work.result(timeout=5),'ok');stopping.result(timeout=5)
        state=status(self.connect,self.owner)
        self.assertFalse(state['enabled']);self.assertEqual(state['last_signal'],'bullish');self.assertFalse(state['orders_enabled'])
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),[])
        set_enabled(self.connect,self.owner,True)
        # Restarting does not bypass the per-owner observation interval.
        self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'not_due')
        save(self.connect,self.owner,'GBPUSD','H1')
        self.assertFalse(status(self.connect,self.owner)['enabled'])
        set_enabled(self.connect,self.owner,True)
        disconnect(self.connect,self.owner,'demo')
        self.assertFalse(status(self.connect,self.owner)['enabled'])

    def test_observer_api_validation_and_worker_fail_closed(self):
        from brokers.customer_strategy import save
        from brokers.customer_observer import run_batch, status
        from brokers.exness_demo import ExnessError
        self.add();save(self.connect,self.owner,'EURUSD','M15')
        client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/demo/observer'
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',DATABASE_URL=self.uri):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.put(url,json={'enabled':'true'}).status_code,422)
                self.assertEqual(client.put(url,json={'enabled':True,'orders_enabled':True}).status_code,422)
                response=client.put(url,json={'enabled':True});self.assertEqual(response.status_code,200);self.assertFalse(response.json()['orders_enabled'])
                class Failing:
                    def __init__(self,*args):pass
                    def recent_candles(self,*args):raise ExnessError('sensitive')
                self.assertEqual(run_batch(self.connect,self.key,client_factory=Failing),['unavailable'])
                state=client.get(url).json();self.assertEqual(state['status'],'unavailable');self.assertIsNone(state['last_signal']);self.assertNotIn('sensitive',str(state))
                self.assertEqual(run_batch(self.connect,self.key,client_factory=Failing),[])
                self.assertEqual(client.put(url,json={'enabled':False}).status_code,200)
        finally:app.app.dependency_overrides.clear();client.close()

    def test_customer_demo_orders_owner_journal_gates_and_recovery(self):
        import httpx
        from brokers.exness_demo_trading import DemoTradingClient
        self.add();requests=[];state={'demo':True,'unknown':False,'recovery':None}
        def broker(req):
            if req.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
            if req.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':state['demo']})
            if req.url.path.endswith('/conditions'):return httpx.Response(200,json={'instrument':'EURUSD','trade_mode':'enabled','order_types':['market','limit','stop'],'point_digits':5,'volume_min':'0.01','volume_max':'100','volume_step':'0.01'})
            if req.url.path.endswith('/operations/42'):return httpx.Response(200,json={'operation_id':'42','status':'confirmed', **({'client_request_id':state['recovery'],'request_type':'create_order'} if state['recovery'] else {})})
            if req.method in ('POST','DELETE'):
                requests.append(req)
                with self.connect() as db:
                    self.assertEqual(db.execute('SELECT state FROM bot.demo_order_intents WHERE request_id=%s',(req.headers['EXN-IDEMPOTENCY-KEY'],)).fetchone(),('reserved',))
                if state['unknown']:raise httpx.ReadTimeout('secret')
                return httpx.Response(202,json={'status':'accepted','operation_id':'42','client_request_id':req.headers['EXN-IDEMPOTENCY-KEY']})
            raise AssertionError('unexpected broker request')
        def make(gateway,account,key,private):return DemoTradingClient(gateway,account,key,private,transport=httpx.MockTransport(broker))
        client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/demo/orders'
        values={'CUSTOMER_EXNESS_ENABLED':'true','CUSTOMER_DEMO_TRADING_ENABLED':'true','PIPLAB_BROKER_VAULT_KEY':key_text(self.key),'DATABASE_URL':self.uri}
        def order():return {'request_id':str(uuid4()),'kind':'pending','instrument':'EURUSD','side':'buy','order_type':'limit','volume':'0.01','price':'1.1','stop_loss_price':'1.0','take_profit_price':'1.2'}
        try:
            with patch.multiple(app,**values),patch('app.throttle_exness_check'),patch('app.DemoTradingClient',side_effect=make):
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.post(url,json=order()).status_code,503);self.assertEqual(len(requests),0)
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                with patch.object(app,'CUSTOMER_DEMO_TRADING_ENABLED','false'):
                    self.assertEqual(client.post(url,json=order()).status_code,404)
                    self.assertEqual(client.get(url).status_code,200)
                bad=order();bad['volume']='0.11';self.assertEqual(client.post(url,json=bad).status_code,400)
                state['demo']=False;self.assertEqual(client.post(url,json=order()).json()['state'],'preflight_failed');self.assertEqual(len(requests),0);state['demo']=True
                o=order();self.assertEqual(client.post(url,json=o).json()['state'],'acknowledged')
                self.assertEqual(client.delete('/api/customer/exness/demo').status_code,503)
                with self.assertRaises(VaultError):self.add()
                self.assertEqual(client.post(url+'/'+o['request_id']+'/refresh').json()['state'],'confirmed')
                for kind,field in [('cancel','order_id'),('close','position_id')]:
                    exit_order={'request_id':str(uuid4()),'kind':kind,field:'7'}
                    self.assertEqual(client.post(url,json=exit_order).json()['state'],'acknowledged')
                    self.assertEqual(requests[-1].method,'DELETE')
                    self.assertEqual(client.post(url+'/'+exit_order['request_id']+'/refresh').json()['state'],'confirmed')
                self.assertTrue(client.post('/api/customer/exness/demo/entry-control',json={'paused':True}).json()['entries_paused'])
                self.assertEqual(client.post(url,json=order()).status_code,409)
                self.assertFalse(client.post('/api/customer/exness/demo/entry-control',json={'paused':False}).json()['entries_paused'])
                state['unknown']=True;o=order();self.assertEqual(client.post(url,json=o).json()['state'],'unknown')
                self.assertEqual(client.post(url,json=order()).status_code,409)
                self.assertEqual(client.delete('/api/customer/exness/demo').status_code,503)
                state['recovery']=o['request_id']
                self.assertEqual(client.post(url+'/'+o['request_id']+'/recover',json={'operation_id':'42'}).json()['state'],'confirmed')
                self.assertEqual(client.delete('/api/customer/exness/demo').status_code,200)
                insecure=TestClient(app.app,base_url='http://testserver')
                try:self.assertEqual(insecure.get(url).status_code,400)
                finally:insecure.close()
        finally:app.app.dependency_overrides.clear();client.close()

    def test_demo_order_lock_prevents_disconnect_during_submission(self):
        from brokers.customer_connections import use_demo_order_connection
        self.add();entered=threading.Event();release=threading.Event()
        def operation(*args):
            entered.set();self.assertTrue(release.wait(5))
            with self.connect() as db:
                db.execute("INSERT INTO bot.demo_order_intents(request_id,owner_id,account_id,payload,state) VALUES (%s,%s,'123','{}','unknown')",(str(uuid4()),self.owner))
        with ThreadPoolExecutor(max_workers=2) as pool:
            work=pool.submit(use_demo_order_connection,self.connect,self.key,self.owner,operation)
            self.assertTrue(entered.wait(5))
            removing=pool.submit(disconnect,self.connect,self.owner,'demo');time.sleep(.1)
            self.assertFalse(removing.done());release.set();work.result(timeout=5)
            with self.assertRaises(VaultError):removing.result(timeout=5)
        self.assertEqual(len(list_metadata(self.connect,self.owner)),1)

    def test_demo_auto_one_shot_and_disconnect_safety(self):
        from brokers.customer_strategy import save
        from brokers.customer_demo_auto import arm, status, run_one, AutoError
        from datetime import datetime, timedelta, timezone
        self.add();save(self.connect,self.owner,'EURUSD','M15')
        with self.assertRaises(AutoError):arm(self.connect,self.owner,'buy','1.2','1.1')
        arm(self.connect,self.owner,'buy','1.0','1.3')
        with self.assertRaises(AutoError):arm(self.connect,self.owner,'buy','1.0','1.3')
        calls=[]
        class Fake:
            def __init__(self,gateway,account,*args):self.account_id=account
            def recent_candles(self,*args):return {'candles':[{'close':1.15},{'close':1.15},{'close':1.15}]}
            def snapshot(self):return {'positions':[],'orders':[]}
            def open_market(self,**args):calls.append(args);return {'operation_id':'42'}
            place_pending=cancel_order=close_position=open_market
        current=datetime.now(timezone.utc)-timedelta(minutes=29,seconds=55)
        def preview(signal,t):return {'last_closed_candle':t.isoformat(),'signal':signal}
        def due():
            with self.connect() as db:db.execute("UPDATE bot.customer_demo_auto SET next_run=clock_timestamp() WHERE owner_id=%s",(self.owner,))
        with patch('brokers.customer_demo_auto.ema_preview',return_value=preview('bearish',current)):
            self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'waiting')
        due()
        with patch('brokers.customer_demo_auto.ema_preview',return_value=preview('bullish',current+timedelta(minutes=15))):
            self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'attempted')
        self.assertEqual(len(calls),1);self.assertEqual(calls[0]['volume'],'0.01')
        outcome=status(self.connect,self.owner);self.assertFalse(outcome['armed']);self.assertEqual(outcome['status'],'attempted')
        with self.connect() as db:self.assertEqual(db.execute('SELECT state FROM bot.demo_order_intents WHERE request_id=%s',(outcome['request_id'],)).fetchone(),('acknowledged',))
        self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'not_due')
        with self.assertRaises(VaultError):disconnect(self.connect,self.owner,'demo')
        self.assertEqual(len(calls),1)

    def test_demo_auto_crash_after_submit_cannot_repeat_and_missing_bars_disarm(self):
        from brokers.customer_strategy import save
        import brokers.customer_demo_auto as auto
        from datetime import datetime, timedelta, timezone
        self.add();save(self.connect,self.owner,'EURUSD','M15');auto.arm(self.connect,self.owner,'buy','1','2')
        calls=[]
        class Fake:
            def __init__(self,gateway,account,*a):self.account_id=account
            def recent_candles(self,*a):return {'candles':[{'close':1.5}]*3}
            def snapshot(self):return {'positions':[],'orders':[]}
            def open_market(self,**kw):calls.append(kw);return {'operation_id':'9'}
            place_pending=cancel_order=close_position=open_market
        current=datetime.now(timezone.utc)-timedelta(minutes=29,seconds=55)
        def due():
            with self.connect() as db:db.execute('UPDATE bot.customer_demo_auto SET next_run=clock_timestamp() WHERE owner_id=%s',(self.owner,))
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':current.isoformat(),'signal':'bearish'}):
            self.assertEqual(auto.run_one(self.connect,self.key,self.owner,client_factory=Fake),'waiting')
        due();real_submit=auto.submit
        def crash(*args):real_submit(*args);raise RuntimeError('simulated crash')
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':(current+timedelta(minutes=15)).isoformat(),'signal':'bullish'}),patch('brokers.customer_demo_auto.submit',side_effect=crash):
            with self.assertRaises(RuntimeError):auto.run_one(self.connect,self.key,self.owner,client_factory=Fake)
        self.assertTrue(auto.status(self.connect,self.owner)['armed'])
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':(current+timedelta(minutes=15)).isoformat(),'signal':'bullish'}):
            self.assertEqual(auto.run_one(self.connect,self.key,self.owner,client_factory=Fake),'blocked')
        self.assertEqual(len(calls),1);self.assertFalse(auto.status(self.connect,self.owner)['armed'])
        auto.arm(self.connect,self.owner,'sell','2','1')
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':current.isoformat(),'signal':'bullish'}):
            auto.run_one(self.connect,self.key,self.owner,client_factory=Fake)
        due()
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':(current+timedelta(minutes=30)).isoformat(),'signal':'bearish'}):
            self.assertEqual(auto.run_one(self.connect,self.key,self.owner,client_factory=Fake),'stale')
        self.assertEqual(len(calls),1)

    def test_demo_auto_disarms_on_exposure_stale_price_pause_and_disconnect(self):
        from brokers.customer_strategy import save
        from brokers.customer_demo_auto import arm, run_one, status
        from brokers.demo_order_journal import set_entry_pause
        from datetime import datetime,timedelta,timezone
        self.add();save(self.connect,self.owner,'EURUSD','M15')
        calls=[];market={'exposure':False,'close':1.5}
        class Fake:
            def __init__(self,gateway,account,*a):self.account_id=account
            def recent_candles(self,*a):return {'candles':[{'close':market['close']}]*3}
            def snapshot(self):return {'positions':[{'position_id':'1'}] if market['exposure'] else [],'orders':[]}
            def open_market(self,**kw):calls.append(kw);return {'operation_id':'9'}
            place_pending=cancel_order=close_position=open_market
        t=datetime.now(timezone.utc)-timedelta(minutes=29,seconds=55)
        def due():
            with self.connect() as db:db.execute('UPDATE bot.customer_demo_auto SET next_run=clock_timestamp() WHERE owner_id=%s',(self.owner,))
        def run(signal,when):
            with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':when.isoformat(),'signal':signal}):
                return run_one(self.connect,self.key,self.owner,client_factory=Fake)
        for condition in ('exposure','price','pause'):
            arm(self.connect,self.owner,'buy','1','2');self.assertEqual(run('bearish',t),'waiting');due()
            market['exposure']=condition=='exposure';market['close']=3 if condition=='price' else 1.5
            if condition=='pause':set_entry_pause(self.connect,self.owner,'123',True)
            self.assertEqual(run('bullish',t+timedelta(minutes=15)),'blocked')
            self.assertFalse(status(self.connect,self.owner)['armed']);self.assertEqual(calls,[])
            if condition=='pause':set_entry_pause(self.connect,self.owner,'123',False)
        arm(self.connect,self.owner,'buy','1','2');disconnect(self.connect,self.owner,'demo')
        self.assertFalse(status(self.connect,self.owner)['armed'])

    def test_two_demo_auto_workers_never_submit_twice(self):
        from brokers.customer_strategy import save
        from brokers.customer_demo_auto import arm,run_one
        from datetime import datetime,timedelta,timezone
        self.add();save(self.connect,self.owner,'EURUSD','M15');arm(self.connect,self.owner,'buy','1','2')
        calls=[];entered=threading.Event();release=threading.Event()
        class Fake:
            def __init__(self,gateway,account,*a):self.account_id=account
            def recent_candles(self,*a):return {'candles':[{'close':1.5}]*3}
            def snapshot(self):return {'positions':[],'orders':[]}
            def open_market(self,**kw):calls.append(kw);entered.set();assert release.wait(5);return {'operation_id':'9'}
            place_pending=cancel_order=close_position=open_market
        t=datetime.now(timezone.utc)-timedelta(minutes=29,seconds=55)
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':t.isoformat(),'signal':'bearish'}):
            self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'waiting')
        with self.connect() as db:db.execute('UPDATE bot.customer_demo_auto SET next_run=clock_timestamp() WHERE owner_id=%s',(self.owner,))
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':(t+timedelta(minutes=15)).isoformat(),'signal':'bullish'}):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(run_one,self.connect,self.key,self.owner,client_factory=Fake);self.assertTrue(entered.wait(5))
                second=pool.submit(run_one,self.connect,self.key,self.owner,client_factory=Fake);time.sleep(.1)
                self.assertFalse(second.done());release.set()
                self.assertEqual(first.result(timeout=5),'attempted');self.assertEqual(second.result(timeout=5),'not_due')
        self.assertEqual(len(calls),1)

    def test_demo_auto_stop_waits_for_inflight_worker(self):
        from brokers.customer_strategy import save
        from brokers.customer_demo_auto import arm,run_one,stop,status
        from datetime import datetime,timedelta,timezone
        self.add();save(self.connect,self.owner,'EURUSD','M15');arm(self.connect,self.owner,'buy','1','2')
        entered=threading.Event();release=threading.Event()
        class Fake:
            def __init__(self,*a):pass
            def recent_candles(self,*a):entered.set();assert release.wait(5);return {'candles':[{'close':1.5}]*3}
        t=datetime.now(timezone.utc)-timedelta(minutes=16)
        with patch('brokers.customer_demo_auto.ema_preview',return_value={'last_closed_candle':t.isoformat(),'signal':'bearish'}):
            with ThreadPoolExecutor(max_workers=2) as pool:
                worker=pool.submit(run_one,self.connect,self.key,self.owner,client_factory=Fake)
                self.assertTrue(entered.wait(5));stopping=pool.submit(stop,self.connect,self.owner);time.sleep(.1)
                self.assertFalse(stopping.done());release.set();self.assertEqual(worker.result(timeout=5),'waiting');stopping.result(timeout=5)
        self.assertFalse(status(self.connect,self.owner)['armed'])

    def test_demo_auto_api_requires_flags_consent_and_isolation(self):
        from brokers.customer_strategy import save
        self.add();save(self.connect,self.owner,'EURUSD','M15')
        client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/demo/automation'
        data={'side':'buy','stop_loss_price':'1','take_profit_price':'2','confirm_one_demo_order':True}
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',CUSTOMER_DEMO_TRADING_ENABLED='true',CUSTOMER_DEMO_AUTO_ENABLED='false',DATABASE_URL=self.uri),patch('app.throttle_exness_check'):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.post(url+'/arm',json=data).status_code,404)
                with patch.object(app,'CUSTOMER_DEMO_AUTO_ENABLED','true'):
                    self.assertEqual(client.post(url+'/arm',json={**data,'confirm_one_demo_order':False}).status_code,422)
                    self.assertEqual(client.post(url+'/arm',json={**data,'environment':'live'}).status_code,422)
                    self.assertTrue(client.post(url+'/arm',json=data).json()['armed'])
                    app.app.dependency_overrides[app.current_user]=lambda:self.other
                    self.assertFalse(client.get(url).json()['armed']);client.post(url+'/stop')
                    app.app.dependency_overrides[app.current_user]=lambda:self.owner
                    self.assertTrue(client.get(url).json()['armed'])
                # Stop remains available when the arm flag is switched off.
                self.assertFalse(client.post(url+'/stop').json()['armed'])
        finally:app.app.dependency_overrides.clear();client.close()

    def test_live_risk_worker_observes_drawdown_pauses_and_disarms(self):
        from brokers.live_risk_monitor import run_batch,run_one
        from brokers.live_order_journal import entry_control
        from brokers.customer_live_auto import arm,status
        self.add(env='live');entry_control(self.connect,self.owner,'123',False)
        arm(self.connect,self.owner,'123','EURUSD','M15','buy','1','2')
        state={'equity':'1000'}
        class Fake:
            def __init__(self,*a):pass
            def snapshot(self):return {'positions':[{'position_id':'3'}],'orders':[], 'account_state':{'equity':state['equity'],'free_margin':'500','used_margin':'50'}}
        cfg={'LIVE_MIN_EQUITY':'100','LIVE_MIN_FREE_MARGIN':'50','LIVE_MAX_MARGIN_PERCENT':'20','LIVE_MAX_OBSERVED_DRAWDOWN_PERCENT':'10'}
        with patch.dict(os.environ,cfg):
            self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),['ok'])
            self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),[])
            self.assertTrue(status(self.connect,self.owner)['armed'])
            with self.connect() as db:db.execute('UPDATE bot.live_risk_monitor SET next_check=clock_timestamp() WHERE owner_id=%s',(self.owner,))
            state['equity']='900'
            self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'blocked')
            self.assertTrue(entry_control(self.connect,self.owner,'123')['entries_paused'])
            self.assertFalse(status(self.connect,self.owner)['armed'])
            self.assertEqual(run_one(self.connect,self.key,self.owner,client_factory=Fake),'not_due')

    def test_risk_monitor_status_is_scoped_and_reports_staleness(self):
        self.add(env='live')
        with self.connect() as db:
            rev=db.execute("SELECT connection_revision FROM bot.customer_exness_connections WHERE owner_id=%s AND environment='live'",(self.owner,)).fetchone()[0]
            db.execute("INSERT INTO bot.live_risk_monitor(owner_id,connection_revision,last_check,last_status) VALUES (%s,%s,clock_timestamp()-interval '5 minutes','ok')",(self.owner,rev))
        client=TestClient(app.app,base_url='https://testserver')
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',DATABASE_URL=self.uri):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                data=client.get('/api/customer/exness/live/risk-monitor').json()
                self.assertEqual(data['status'],'ok');self.assertFalse(data['recent'])
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.get('/api/customer/exness/live/risk-monitor').json()['status'],'not_observed')
        finally:app.app.dependency_overrides.clear();client.close()

    def test_live_risk_worker_bad_key_pauses_without_broker_call(self):
        from brokers.live_risk_monitor import run_batch
        from brokers.live_order_journal import entry_control
        self.add(env='live');entry_control(self.connect,self.owner,'123',False)
        class Never:
            def __init__(self,*a):raise AssertionError('broker should not be called')
        self.assertEqual(run_batch(self.connect,os.urandom(32),client_factory=Never),['blocked'])
        self.assertTrue(entry_control(self.connect,self.owner,'123')['entries_paused'])

    def test_emergency_api_flag_confirmation_and_account_scope(self):
        self.add(env='live');calls=[]
        class Fake:
            def __init__(self,gateway,account,*a):self.account_id=account
            def snapshot(self):return {'positions':[{'position_id':'7'}],'orders':[]}
            def close_position(self,**kw):calls.append(kw);return {'operation_id':'42'}
        client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/live/emergency-operations'
        body={'request_id':str(uuid4()),'account_id':'123','kind':'close','target_id':'7','confirm_real_emergency':True}
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',CUSTOMER_LIVE_EMERGENCY_ENABLED='false',CUSTOMER_LIVE_TRADING_ENABLED='false',DATABASE_URL=self.uri,PIPLAB_BROKER_VAULT_KEY=key_text(self.key)),patch('app.throttle_exness_check'),patch('app.LiveTradingClient',side_effect=Fake):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.post(url,json=body).status_code,404)
                with patch.object(app,'CUSTOMER_LIVE_EMERGENCY_ENABLED','true'):
                    self.assertEqual(client.post(url,json={**body,'confirm_real_emergency':False}).status_code,422)
                    self.assertEqual(client.post(url,json={**body,'account_id':'999'}).status_code,409)
                    self.assertEqual(client.post(url,json=body).json()['state'],'acknowledged')
                    self.assertEqual(len(calls),1)
                    app.app.dependency_overrides[app.current_user]=lambda:self.other
                    self.assertEqual(client.get(url).status_code,503)
        finally:app.app.dependency_overrides.clear();client.close()

    def test_emergency_close_bypasses_entry_barrier_but_has_own_barrier(self):
        from brokers.live_emergency import submit,refresh,recent
        from brokers.live_order_journal import entry_control, LiveJournalError
        self.add(env='live');entry_control(self.connect,self.owner,'123',False)
        entry=str(uuid4());rid=str(uuid4());calls=[]
        with self.connect() as db:db.execute("INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state) VALUES (%s,%s,'123','{}','unknown')",(entry,self.owner))
        result={'operation_id':'77','status':'confirmed'}
        class Fake:
            account_id='123'
            def snapshot(self):return {'positions':[{'position_id':'7'}],'orders':[]}
            def close_position(self,**kw):
                with self_outer.connect() as db:self_outer.assertEqual(db.execute('SELECT state FROM bot.live_emergency_operations WHERE request_id=%s',(rid,)).fetchone()[0],'reserved')
                calls.append(kw);return {'operation_id':'77'}
            def operation_status(self,op):return dict(result)
        self_outer=self;broker=Fake()
        self.assertEqual(submit(self.connect,broker,self.owner,rid,'close','7')['state'],'acknowledged')
        self.assertTrue(entry_control(self.connect,self.owner,'123')['entries_paused'])
        with self.assertRaises(LiveJournalError):submit(self.connect,broker,self.owner,str(uuid4()),'close','7')
        with self.assertRaises(VaultError):disconnect(self.connect,self.owner,'live')
        with self.assertRaises(LiveJournalError):refresh(self.connect,broker,self.owner,rid,'77')
        result.update(client_request_id=rid,request_type='close_position')
        self.assertEqual(refresh(self.connect,broker,self.owner,rid,'77')['state'],'confirmed')
        self.assertEqual(recent(self.connect,self.owner,'123')[0]['state'],'confirmed')
        self.assertEqual(recent(self.connect,self.other,'123'),[])
        self.assertEqual(len(calls),1)

    def test_concurrent_emergency_requests_serialize_and_never_duplicate(self):
        from brokers.customer_connections import use_live_order_connection
        from brokers.live_emergency import submit
        from brokers.live_order_journal import LiveJournalError,entry_control
        self.add(env='live');entry_control(self.connect,self.owner,'123',False)
        entered=threading.Event();release=threading.Event();calls=[]
        class Fake:
            account_id='123'
            def snapshot(self):return {'positions':[{'position_id':'7'}],'orders':[]}
            def close_position(self,**kw):
                calls.append(kw);entered.set();self_outer.assertTrue(release.wait(5));return {'operation_id':'42'}
        self_outer=self;broker=Fake()
        def attempt():
            try:
                return use_live_order_connection(self.connect,self.key,self.owner,
                    lambda gateway,account,api_key,private_key:submit(self.connect,broker,self.owner,str(uuid4()),'close','7'))['state']
            except LiveJournalError:return 'blocked'
        with ThreadPoolExecutor(max_workers=2) as pool:
            one=pool.submit(attempt);self.assertTrue(entered.wait(5));two=pool.submit(attempt)
            time.sleep(.1);self.assertFalse(two.done());release.set()
            self.assertEqual(one.result(timeout=5),'acknowledged');self.assertEqual(two.result(timeout=5),'blocked')
        self.assertEqual(len(calls),1)
        self.assertTrue(entry_control(self.connect,self.owner,'123')['entries_paused'])

    def test_emergency_unknown_target_and_recovery_are_fail_closed(self):
        from brokers.live_emergency import submit,refresh
        from brokers.exness_demo_trading import UnknownOutcome
        from brokers.live_order_journal import LiveJournalError
        self.add(env='live');rid=str(uuid4());result={'operation_id':'55','status':'confirmed'}
        class Fake:
            account_id='123'
            def snapshot(self):return {'positions':[],'orders':[{'order_id':'7'}]}
            def cancel_order(self,**kw):raise UnknownOutcome('timeout')
            def operation_status(self,op):return dict(result)
        broker=Fake();self.assertEqual(submit(self.connect,broker,self.owner,rid,'cancel','7')['state'],'unknown')
        with self.assertRaises(LiveJournalError):refresh(self.connect,broker,self.owner,rid,'55')
        result.update(client_request_id=rid,request_type='cancel_order')
        self.assertEqual(refresh(self.connect,broker,self.owner,rid,'55')['state'],'confirmed')
        bad=str(uuid4());self.assertEqual(submit(self.connect,broker,self.owner,bad,'cancel','999')['state'],'preflight_failed')
        with self.connect() as db:self.assertEqual(db.execute('SELECT state FROM bot.live_emergency_operations WHERE request_id=%s',(bad,)).fetchone()[0],'preflight_failed')

    def test_observed_equity_guard_tracks_only_seen_highs_and_tenant(self):
        from brokers.live_risk import check_observed_drawdown
        cfg={'LIVE_MAX_OBSERVED_DRAWDOWN_PERCENT':'10'}
        def snap(equity):return {'account_state':{'equity':equity}}
        check_observed_drawdown(self.connect,self.owner,'123',snap('1000'),cfg)
        check_observed_drawdown(self.connect,self.owner,'123',snap('1200'),cfg)
        with self.assertRaises(ExnessError):check_observed_drawdown(self.connect,self.owner,'123',snap('1080'),cfg)
        with self.assertRaises(ExnessError):check_observed_drawdown(self.connect,self.other,'123',snap('1100'),cfg)
        with self.assertRaises(ExnessError):check_observed_drawdown(self.connect,self.owner,'123',snap('1100'),{})
        with self.connect() as db:
            row=db.execute('SELECT high_water,last_equity FROM bot.live_equity_observations WHERE account_id=%s',('123',)).fetchone()
            self.assertEqual(row[0],1200);self.assertEqual(row[1],1080)

    def test_live_auto_one_shot_pause_and_risk_gates(self):
        from brokers.customer_live_auto import arm,stop,status,run_one,LiveAutoError
        from brokers.live_order_journal import entry_control
        from datetime import datetime,timedelta,timezone
        self.add(env='live')
        with self.assertRaises(LiveAutoError):arm(self.connect,self.owner,'123','EURUSD','M15','buy','1','2')
        entry_control(self.connect,self.owner,'123',False)
        with self.assertRaises(LiveAutoError):arm(self.connect,self.owner,'999','EURUSD','M15','buy','1','2')
        authorization=arm(self.connect,self.owner,'123','EURUSD','M15','buy','1','2')['authorization_id']
        self.assertFalse(status(self.connect,self.other)['armed']);calls=[]
        class Fake:
            def __init__(self,gateway,account,*a):self.account_id=account
            def recent_candles(self,*a):return {'candles':[{'close':1.5}]*3}
            def snapshot(self):return {'positions':[],'orders':[],'account_state':{'equity':'1000','free_margin':'1000','used_margin':'0'}}
            def open_market(self,**kw):calls.append(kw);return {'operation_id':'9'}
            place_pending=cancel_order=close_position=open_market
        t=datetime.now(timezone.utc)-timedelta(minutes=29,seconds=55)
        def step(signal,when):
            with patch('brokers.customer_live_auto.ema_preview',return_value={'last_closed_candle':when.isoformat(),'signal':signal}):
                return run_one(self.connect,self.key,self.owner,client_factory=Fake)
        def due():
            with self.connect() as db:db.execute('UPDATE bot.customer_live_auto SET next_run=clock_timestamp() WHERE owner_id=%s',(self.owner,))
        with patch.dict(os.environ,{'LIVE_MIN_EQUITY':'100','LIVE_MIN_FREE_MARGIN':'50','LIVE_MAX_MARGIN_PERCENT':'20','LIVE_MAX_OBSERVED_DRAWDOWN_PERCENT':'10'}):
            self.assertEqual(step('bearish',t),'waiting');due()
            self.assertEqual(step('bullish',t+timedelta(minutes=15)),'attempted')
        self.assertEqual(len(calls),1);self.assertEqual(calls[0]['request_id'],authorization)
        self.assertFalse(status(self.connect,self.owner)['armed']);self.assertEqual(step('bullish',t+timedelta(minutes=15)),'not_due')
        with self.connect() as db:self.assertEqual(db.execute('SELECT state FROM bot.live_order_intents WHERE request_id=%s',(authorization,)).fetchone()[0],'acknowledged')
        # Unresolved real operations block a fresh authorization.
        with self.assertRaises(LiveAutoError):arm(self.connect,self.owner,'123','EURUSD','M15','buy','1','2')
        with self.connect() as db:db.execute("UPDATE bot.live_order_intents SET state='confirmed' WHERE request_id=%s",(authorization,))
        arm(self.connect,self.owner,'123','EURUSD','M15','buy','1','2')
        # Pausing revokes an authorization independently of the worker.
        entry_control(self.connect,self.owner,'123',True)
        self.assertFalse(status(self.connect,self.owner)['armed'])
        entry_control(self.connect,self.owner,'123',False)
        self.assertFalse(status(self.connect,self.owner)['armed'])

    def test_live_auto_crash_after_submission_never_submits_twice(self):
        from brokers import customer_live_auto as auto
        from brokers.live_order_journal import entry_control
        from datetime import datetime,timedelta,timezone
        self.add(env='live');entry_control(self.connect,self.owner,'123',False)
        rid=auto.arm(self.connect,self.owner,'123','EURUSD','M15','buy','1','2')['authorization_id'];calls=[]
        class Fake:
            def __init__(self,gateway,account,*args):self.account_id=account
            def recent_candles(self,*a):return {'candles':[{'close':1.5}]*3}
            def snapshot(self):return {'positions':[],'orders':[],'account_state':{'equity':'1000','free_margin':'1000','used_margin':'0'}}
            def open_market(self,**kw):calls.append(kw);return {'operation_id':'9'}
            place_pending=cancel_order=close_position=open_market
        t=datetime.now(timezone.utc)-timedelta(minutes=29,seconds=55)
        with patch('brokers.customer_live_auto.ema_preview',return_value={'last_closed_candle':t.isoformat(),'signal':'bearish'}):
            self.assertEqual(auto.run_one(self.connect,self.key,self.owner,client_factory=Fake),'waiting')
        with self.connect() as db:db.execute('UPDATE bot.customer_live_auto SET next_run=clock_timestamp() WHERE owner_id=%s',(self.owner,))
        real_submit=auto.submit
        def crash(*args):real_submit(*args);raise RuntimeError('crash after durable submission')
        with patch.dict(os.environ,{'LIVE_MIN_EQUITY':'100','LIVE_MIN_FREE_MARGIN':'50','LIVE_MAX_MARGIN_PERCENT':'20','LIVE_MAX_OBSERVED_DRAWDOWN_PERCENT':'10'}),patch('brokers.customer_live_auto.ema_preview',return_value={'last_closed_candle':(t+timedelta(minutes=15)).isoformat(),'signal':'bullish'}):
            with patch('brokers.customer_live_auto.submit',side_effect=crash):
                with self.assertRaises(RuntimeError):auto.run_one(self.connect,self.key,self.owner,client_factory=Fake)
            self.assertEqual(auto.run_one(self.connect,self.key,self.owner,client_factory=Fake),'blocked')
        self.assertEqual(len(calls),1);self.assertEqual(calls[0]['request_id'],rid)
        self.assertFalse(auto.status(self.connect,self.owner)['armed'])

    def test_live_auto_api_requires_explicit_flags_and_confirmation(self):
        from brokers.live_order_journal import entry_control
        self.add(env='live');entry_control(self.connect,self.owner,'123',False)
        client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/live/automation'
        body={'account_id':'123','instrument':'EURUSD','timeframe':'M15','side':'buy','stop_loss_price':'1','take_profit_price':'2','confirm_one_real_order':True}
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',CUSTOMER_LIVE_TRADING_ENABLED='true',CUSTOMER_LIVE_AUTO_ENABLED='false',DATABASE_URL=self.uri),patch('app.throttle_exness_check'):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.post(url+'/arm',json=body).status_code,404)
                with patch.object(app,'CUSTOMER_LIVE_AUTO_ENABLED','true'):
                    self.assertEqual(client.post(url+'/arm',json={**body,'confirm_one_real_order':False}).status_code,422)
                    self.assertTrue(client.post(url+'/arm',json=body).json()['armed'])
                    app.app.dependency_overrides[app.current_user]=lambda:self.other
                    self.assertFalse(client.get(url).json()['armed'])
                    app.app.dependency_overrides[app.current_user]=lambda:self.owner
                    self.assertFalse(client.post(url+'/stop').json()['armed'])
        finally:app.app.dependency_overrides.clear();client.close()

    def test_live_reconciliation_exact_correlation_backoff_and_isolation(self):
        from brokers.live_reconciliation import run_batch, reconcile_one
        from brokers.live_order_journal import get
        self.add(env='live');rid=str(uuid4())
        order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        with self.connect() as db:
            db.execute("INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state,operation_id) VALUES (%s,%s,'123',%s,'acknowledged','42')",(rid,self.owner,psycopg.types.json.Jsonb(order)))
        result={'operation_id':'42','status':'confirmed'};calls=[]
        class Fake:
            def __init__(self,*args):pass
            def operation_status(self,op):calls.append(op);return dict(result)
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),['unavailable'])
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'acknowledged')
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),[])
        self.assertEqual(reconcile_one(self.connect,self.key,self.other,rid,client_factory=Fake),'not_eligible')
        with self.connect() as db:db.execute('UPDATE bot.live_reconcile_schedule SET next_check=clock_timestamp() WHERE request_id=%s',(rid,))
        result.update(client_request_id=rid,request_type='open_position')
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),['complete'])
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'confirmed')
        self.assertEqual(len(calls),2)

    def test_live_reconcile_serializes_workers_and_wrong_key_fails_closed(self):
        from brokers.live_reconciliation import run_batch, reconcile_one
        self.add(env='live');rid=str(uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state,operation_id) VALUES (%s,%s,'123','{}','acknowledged','42')",(rid,self.owner))
        self.assertEqual(run_batch(self.connect,os.urandom(32)),['unavailable'])
        with self.connect() as db:db.execute('UPDATE bot.live_reconcile_schedule SET next_check=clock_timestamp() WHERE request_id=%s',(rid,))
        entered=threading.Event();release=threading.Event();calls=[]
        class Fake:
            def __init__(self,*args):pass
            def operation_status(self,op):
                calls.append(op);entered.set();assert release.wait(5)
                return {'operation_id':'42','status':'pending','client_request_id':rid,'request_type':'open_position'}
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(reconcile_one,self.connect,self.key,self.owner,rid,client_factory=Fake)
            self.assertTrue(entered.wait(5))
            second=pool.submit(reconcile_one,self.connect,self.key,self.owner,rid,client_factory=Fake)
            time.sleep(.1);self.assertFalse(second.done());release.set()
            self.assertEqual(first.result(timeout=5),'pending');self.assertEqual(second.result(timeout=5),'not_due')
        self.assertEqual(calls,['42'])

    def test_live_reconcile_never_guesses_unknown_or_expired(self):
        from brokers.live_reconciliation import run_batch
        self.add(env='live');rid=str(uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO bot.live_order_intents(request_id,owner_id,account_id,payload,state) VALUES (%s,%s,'123','{}','unknown')",(rid,self.owner))
        class Never:
            def __init__(self,*args):raise AssertionError('must not call broker')
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),[])
        with self.connect() as db:db.execute("UPDATE bot.live_order_intents SET state='acknowledged',operation_id='42',created_at=clock_timestamp()-interval '24 hours' WHERE request_id=%s",(rid,))
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),['manual_required'])
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),[])

    def test_reconcile_only_acknowledged_demo_with_backoff_and_exact_correlation(self):
        from brokers.demo_reconciliation import run_batch,reconcile_one
        from brokers.demo_order_journal import reserve, get
        self.add();rid=str(uuid4())
        order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        reserve(self.connect,self.owner,'123',rid,order)
        with self.connect() as db:db.execute("UPDATE bot.demo_order_intents SET state='acknowledged',operation_id='42' WHERE request_id=%s",(rid,))
        result={'status':'pending','operation_id':'42'};calls=[]
        class Fake:
            def __init__(self,*args):pass
            def operation_status(self,operation_id):calls.append(operation_id);return dict(result)
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),['pending'])
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'pending')
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),[])
        with self.connect() as db:db.execute('UPDATE bot.demo_reconcile_schedule SET next_check=clock_timestamp() WHERE request_id=%s',(rid,))
        result.update(status='confirmed',client_request_id=str(uuid4()))
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),['unavailable'])
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'pending')
        with self.connect() as db:db.execute('UPDATE bot.demo_reconcile_schedule SET next_check=clock_timestamp() WHERE request_id=%s',(rid,))
        result['client_request_id']=rid;result['request_type']='open_position'
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Fake),['complete'])
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'confirmed')
        self.assertEqual(reconcile_one(self.connect,self.key,self.other,rid,client_factory=Fake),'not_eligible')
        self.assertEqual(len(calls),3)

    def test_reconcile_workers_serialize_and_back_off(self):
        from brokers.demo_reconciliation import reconcile_one
        from brokers.demo_order_journal import reserve
        self.add();rid=str(uuid4());order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        reserve(self.connect,self.owner,'123',rid,order)
        with self.connect() as db:db.execute("UPDATE bot.demo_order_intents SET state='acknowledged',operation_id='42' WHERE request_id=%s",(rid,))
        entered=threading.Event();release=threading.Event();calls=[]
        class Fake:
            def __init__(self,*a):pass
            def operation_status(self,id):calls.append(id);entered.set();assert release.wait(5);return {'operation_id':'42','status':'pending'}
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(reconcile_one,self.connect,self.key,self.owner,rid,client_factory=Fake)
            self.assertTrue(entered.wait(5));second=pool.submit(reconcile_one,self.connect,self.key,self.owner,rid,client_factory=Fake)
            time.sleep(.1);self.assertFalse(second.done());release.set()
            self.assertEqual(first.result(timeout=5),'pending');self.assertEqual(second.result(timeout=5),'not_due')
        self.assertEqual(calls,['42'])

    def test_reconcile_never_infers_unknown_reserved_or_expired(self):
        from brokers.demo_reconciliation import run_batch,reconcile_one
        from brokers.demo_order_journal import reserve,get
        self.add();rid=str(uuid4());order={'instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2'}
        reserve(self.connect,self.owner,'123',rid,order)
        class Never:
            def __init__(self,*args):raise AssertionError('broker must not be called')
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),[])
        with self.connect() as db:db.execute("UPDATE bot.demo_order_intents SET state='unknown' WHERE request_id=%s",(rid,))
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),[])
        with self.connect() as db:db.execute("UPDATE bot.demo_order_intents SET state='acknowledged',operation_id='42',created_at=clock_timestamp()-interval '24 hours' WHERE request_id=%s",(rid,))
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),['manual_required'])
        self.assertEqual(get(self.connect,self.owner,'123',rid)['state'],'acknowledged')
        self.assertEqual(run_batch(self.connect,self.key,client_factory=Never),[])
        self.assertEqual(reconcile_one(self.connect,self.key,self.owner,rid,client_factory=Never),'not_due')

    def test_customer_entry_limits_api_is_owner_scoped_and_available_when_trading_disabled(self):
        self.add();client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/demo/entry-limits'
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',CUSTOMER_DEMO_TRADING_ENABLED='false',PIPLAB_BROKER_VAULT_KEY=key_text(self.key),DATABASE_URL=self.uri):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.get(url).json()['daily_entry_limit'],10)
                self.assertEqual(client.put(url,json={'max_volume':'0.01','daily_entry_limit':2}).status_code,200)
                self.assertEqual(client.put(url,json={'max_volume':'0.11','daily_entry_limit':2}).status_code,400)
                self.assertEqual(client.put(url,json={'max_volume':'0.01','daily_entry_limit':True}).status_code,422)
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.get(url).status_code,503)
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.get(url).json()['daily_entry_limit'],2)
        finally:app.app.dependency_overrides.clear();client.close()

    def test_live_order_rejects_inverted_prices_without_reserving_or_broker_access(self):
        self.add(env='live');client=TestClient(app.app,base_url='https://testserver')
        body={'request_id':str(uuid4()),'kind':'market','instrument':'EURUSD','side':'buy','volume':'0.01',
              'stop_loss_price':'2','take_profit_price':'1','confirm_real_money':True,'confirm_account_id':'123'}
        try:
            with patch.multiple(app,CUSTOMER_EXNESS_ENABLED='true',CUSTOMER_LIVE_TRADING_ENABLED='true',DATABASE_URL=self.uri),patch('app.throttle_exness_check'),patch('app._with_customer_live_client') as broker:
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.post('/api/customer/exness/live/orders',json=body).status_code,400)
                broker.assert_not_called()
                with self.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM bot.live_order_intents').fetchone()[0],0)
        finally:app.app.dependency_overrides.clear();client.close()

    def test_customer_live_manual_path_is_separate_gated_and_fails_closed(self):
        import httpx
        from brokers.exness_live_trading import LiveTradingClient
        self.add(env='live');posts=[];state={'demo':False,'unknown':False,'correlation':None}
        def broker(req):
            if req.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
            if req.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':state['demo']})
            if req.url.path.endswith('/snapshot'):return httpx.Response(200,json={'positions':[],'orders':[],'account_state':{'equity':'1000','used_margin':'0','free_margin':'1000'}})
            if req.url.path.endswith('/conditions'):return httpx.Response(200,json={'instrument':'EURUSD','trade_mode':'enabled','order_types':['market','limit','stop'],'point_digits':5,'volume_min':'0.01','volume_max':'100','volume_step':'0.01'})
            if req.url.path.endswith('/operations/42'):return httpx.Response(200,json={'operation_id':'42','status':'confirmed',**({'client_request_id':state['correlation'],'request_type':'open_position'} if state['correlation'] else {})})
            if req.method in ('POST','DELETE'):
                posts.append(req)
                with self.connect() as db:self.assertEqual(db.execute('SELECT state FROM bot.live_order_intents WHERE request_id=%s',(req.headers['EXN-IDEMPOTENCY-KEY'],)).fetchone(),('reserved',))
                if state['unknown']:raise httpx.ReadTimeout('sensitive')
                return httpx.Response(202,json={'status':'accepted','operation_id':'42','client_request_id':req.headers['EXN-IDEMPOTENCY-KEY']})
            raise AssertionError('unexpected request')
        def make(g,a,k,p):return LiveTradingClient(g,a,k,p,transport=httpx.MockTransport(broker))
        client=TestClient(app.app,base_url='https://testserver');url='/api/customer/exness/live'
        values={'CUSTOMER_EXNESS_ENABLED':'true','CUSTOMER_LIVE_TRADING_ENABLED':'true','PIPLAB_BROKER_VAULT_KEY':key_text(self.key),'DATABASE_URL':self.uri}
        def order():return {'request_id':str(uuid4()),'kind':'market','instrument':'EURUSD','side':'buy','volume':'0.01','stop_loss_price':'1','take_profit_price':'2','confirm_real_money':True,'confirm_account_id':'123'}
        try:
            with patch.multiple(app,**values),patch.dict(os.environ,{'LIVE_MIN_EQUITY':'100','LIVE_MIN_FREE_MARGIN':'50','LIVE_MAX_MARGIN_PERCENT':'20','LIVE_MAX_OBSERVED_DRAWDOWN_PERCENT':'10'}),patch('app.throttle_exness_check'),patch('app.LiveTradingClient',side_effect=make):
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertTrue(client.get(url+'/entry-control').json()['entries_paused'])
                with patch.object(app,'CUSTOMER_LIVE_TRADING_ENABLED','false'):
                    self.assertEqual(client.post(url+'/orders',json=order()).status_code,404)
                    self.assertEqual(client.post(url+'/entry-control',json={'paused':False,'confirm_real_money':True,'confirm_account_id':'123'}).status_code,404)
                    self.assertTrue(client.post(url+'/entry-control',json={'paused':True}).json()['entries_paused'])
                self.assertEqual(client.post(url+'/orders',json={**order(),'confirm_real_money':False}).status_code,422)
                self.assertEqual(client.post(url+'/orders',json=order()).status_code,409)
                self.assertEqual(client.post(url+'/entry-control',json={'paused':False,'confirm_real_money':True,'confirm_account_id':'999'}).status_code,503)
                self.assertFalse(client.post(url+'/entry-control',json={'paused':False,'confirm_real_money':True,'confirm_account_id':'123'}).json()['entries_paused'])
                wrong=order();wrong['confirm_account_id']='999';self.assertEqual(client.post(url+'/orders',json=wrong).status_code,409)
                too_big=order();too_big['volume']='0.02';self.assertEqual(client.post(url+'/orders',json=too_big).status_code,409)
                state['demo']=True;demo_order=order();self.assertEqual(client.post(url+'/orders',json=demo_order).json()['state'],'preflight_failed');self.assertEqual(posts,[])
                # Preflight failed counts towards the conservative live daily cap.
                state['demo']=False;self.assertEqual(client.post(url+'/orders',json=order()).status_code,409)
                with self.connect() as db:db.execute("UPDATE bot.live_order_intents SET created_at=now()-interval '1 day' WHERE request_id=%s",(demo_order['request_id'],))
                state['unknown']=True;o=order();self.assertEqual(client.post(url+'/orders',json=o).json()['state'],'unknown');self.assertEqual(len(posts),1)
                self.assertEqual(client.post(url+'/orders',json=order()).status_code,409)
                # Emergency pause must work even with an unresolved broker operation.
                with patch('app.throttle_exness_check',side_effect=app.HTTPException(429,'busy')):
                    paused=client.post(url+'/emergency-pause').json()
                self.assertTrue(paused['entries_paused']);self.assertIsNone(paused['snapshot'])
                self.assertTrue(client.get(url+'/entry-control').json()['entries_paused'])
                self.assertEqual(len(posts),1)
                self.assertEqual(client.delete(url).status_code,503)
                self.assertEqual(client.post(url+'/orders/'+o['request_id']+'/recover',json={'operation_id':'42'}).status_code,409)
                state['correlation']=o['request_id'];self.assertEqual(client.post(url+'/orders/'+o['request_id']+'/recover',json={'operation_id':'42'}).json()['state'],'confirmed')
                self.assertEqual(client.get(url+'/orders').json()['items'][0]['state'],'confirmed')
                state['unknown']=False;state['correlation']=None
                for kind,field in [('cancel','order_id'),('close','position_id')]:
                    exit_request={'request_id':str(uuid4()),'kind':kind,field:'7','confirm_real_money':True,'confirm_account_id':'123'}
                    self.assertEqual(client.post(url+'/orders',json=exit_request).json()['state'],'acknowledged')
                    self.assertEqual(posts[-1].method,'DELETE')
                    self.assertEqual(client.post(url+'/orders/'+exit_request['request_id']+'/refresh').json()['state'],'confirmed')
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.get(url+'/orders').status_code,503)
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(client.delete(url).status_code,200)
        finally:app.app.dependency_overrides.clear();client.close()

    def test_owner_isolation_at_rest_and_disconnect(self):
        result=self.add();self.assertFalse(result['trading_enabled']);self.assertNotIn('private-api-key',str(result))
        self.assertEqual(list_metadata(self.connect,self.other),[])
        with self.assertRaises(VaultError):get_credentials(self.connect,self.key,self.other,'demo')
        self.assertEqual(get_credentials(self.connect,self.key,self.owner,'demo')['private_key'],self.private)
        with self.connect() as db:
            row=db.execute('SELECT credential_ciphertext::bytea FROM bot.customer_exness_connections').fetchone();raw=bytes(row[0]);self.assertNotIn(b'private-api-key',raw);self.assertNotIn(b'PRIVATE KEY',raw)
        disconnect(self.connect,self.other,'demo');self.assertEqual(len(list_metadata(self.connect,self.owner)),1)
        disconnect(self.connect,self.owner,'demo');self.assertEqual(list_metadata(self.connect,self.owner),[])
    def test_failed_verification_does_not_overwrite_existing_connection(self):
        self.add()
        def fail(*args):raise ExnessError('sensitive upstream')
        with self.assertRaises(VaultError):create(self.connect,self.key,self.owner,'demo','https://gateway.exness.com','456','different-key',self.private,verifier=fail)
        self.assertEqual(get_credentials(self.connect,self.key,self.owner,'demo')['account_id'],'123')
    def test_concurrent_disconnect_waits_for_inflight_verification(self):
        entered=threading.Event();release=threading.Event()
        def slow(*args):entered.set();self.assertTrue(release.wait(5))
        with ThreadPoolExecutor(max_workers=2) as pool:
            saving=pool.submit(self.add,verifier=slow);self.assertTrue(entered.wait(5))
            removing=pool.submit(disconnect,self.connect,self.owner,'demo');time.sleep(.1)
            self.assertFalse(removing.done());release.set();saving.result(timeout=5);removing.result(timeout=5)
        self.assertEqual(list_metadata(self.connect,self.owner),[])
    def test_use_serializes_against_disconnect_and_old_revision_fails_after_reconnect(self):
        self.add();entered=threading.Event();release=threading.Event()
        def slow(gateway,account,key,private):
            self.assertEqual(account,'123');entered.set();self.assertTrue(release.wait(5));return {'source':'test'}
        with ThreadPoolExecutor(max_workers=2) as pool:
            reading=pool.submit(use_connection,self.connect,self.key,self.owner,'demo',slow)
            self.assertTrue(entered.wait(5));removing=pool.submit(disconnect,self.connect,self.owner,'demo');time.sleep(.1)
            self.assertFalse(removing.done());release.set();result,revision=reading.result(timeout=5);removing.result(timeout=5)
        self.assertEqual(result['source'],'test');self.add()
        with self.assertRaises(VaultError):use_connection(self.connect,self.key,self.owner,'demo',lambda *a:None,expected_revision=revision)
        with self.assertRaises(VaultError):use_connection(self.connect,self.key,self.other,'demo',lambda *a:None)

    def test_customer_history_scoped_reconnect_and_secret_redaction(self):
        self.add();client=TestClient(app.app,base_url='https://testserver')
        values={'CUSTOMER_EXNESS_ENABLED':'true','PIPLAB_BROKER_VAULT_KEY':key_text(self.key),'DATABASE_URL':self.uri}
        start={'start':'2026-12-17T00:00:00Z','end':'2026-12-18T00:00:00Z'}
        try:
            with patch.multiple(app,**values),patch('app.throttle_exness_check'),patch('app.read_deals_page',return_value={'source':'exness_demo','items':[],'has_more':True,'next_cursor':'opaque'}) as reader:
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.post('/api/customer/exness/demo/history/page',json=start).status_code,503);reader.assert_not_called()
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                response=client.post('/api/customer/exness/demo/history/page',json=start);self.assertEqual(response.status_code,200);rev=response.json()['connection_revision']
                self.assertEqual(reader.call_args.args[1],'123');self.assertEqual(reader.call_args.args[2],'private-api-key');self.assertNotIn('private-api-key',response.text);self.assertNotIn('PRIVATE KEY',response.text)
                reader.reset_mock();self.add()
                self.assertEqual(client.post('/api/customer/exness/demo/history/page',json={'cursor':'opaque','connection_revision':rev}).status_code,503);reader.assert_not_called()
                self.assertEqual(client.post('/api/customer/exness/demo/history/page',json={'cursor':'opaque'}).status_code,422)
                self.assertEqual(client.post('/api/customer/exness/demo/history/page',json={**start,'cursor':'opaque','connection_revision':rev}).status_code,422)
                insecure=TestClient(app.app,base_url='http://testserver')
                try:self.assertEqual(insecure.post('/api/customer/exness/demo/history/page',json=start).status_code,400)
                finally:insecure.close()
        finally:app.app.dependency_overrides.clear();client.close()

    def test_demo_strategy_preview_uses_only_owner_demo_without_orders(self):
        self.add();client=TestClient(app.app,base_url='https://testserver')
        values={'CUSTOMER_EXNESS_ENABLED':'true','PIPLAB_BROKER_VAULT_KEY':key_text(self.key),'DATABASE_URL':self.uri}
        preview={'strategy':'ema_8_21','timeframe':'M15','signal':'bullish','mode':'preview_only','orders_submitted':False,'last_closed_candle':'2026-12-18T00:00:00+00:00','candles_used':25}
        try:
            with patch.multiple(app,**values),patch('app.throttle_exness_check'),patch('app.DemoTradingClient') as broker,patch('app.ema_preview',return_value=preview):
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.post('/api/customer/exness/demo/strategy-preview',json={'instrument':'EURUSD','timeframe':'M15'}).status_code,503);broker.assert_not_called()
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                response=client.post('/api/customer/exness/demo/strategy-preview',json={'instrument':'EURUSD','timeframe':'M15'})
                self.assertEqual(response.status_code,200);self.assertFalse(response.json()['orders_submitted']);self.assertEqual(response.json()['source'],'exness_demo_bid')
                self.assertEqual(broker.call_args.args[1],'123');broker.return_value.open_market.assert_not_called();broker.return_value.place_pending.assert_not_called()
                self.assertNotIn('private-api-key',response.text);self.assertNotIn('PRIVATE KEY',response.text)
                self.assertEqual(client.post('/api/customer/exness/demo/strategy-preview',json={'instrument':'EURUSD','timeframe':'M1'}).status_code,422)
                self.assertEqual(client.post('/api/customer/exness/live/strategy-preview',json={'instrument':'EURUSD','timeframe':'M15'}).status_code,404)
        finally:app.app.dependency_overrides.clear();client.close()

    def test_both_environments_use_distinct_verifiers(self):
        with patch('brokers.customer_connections.check_demo',return_value={'status':'demo_verified'}) as demo, patch('brokers.customer_connections.check_live_read_only',return_value={'status':'live_verified'}) as live:
            create(self.connect,self.key,self.owner,'demo','https://gateway.exness.com','123','key',self.private)
            demo.assert_called_once();live.assert_not_called()
            create(self.connect,self.key,self.owner,'live','https://gateway.exness.com','456','key',self.private)
            live.assert_called_once()
        self.assertEqual([x['environment'] for x in list_metadata(self.connect,self.owner)],['demo','live'])
        disconnect(self.connect,self.owner,'demo')
        self.assertEqual([x['environment'] for x in list_metadata(self.connect,self.owner)],['live'])

    def test_browser_role_cannot_access_vault(self):
        with self.connect() as db:
            db.execute('SET ROLE authenticated')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute('SELECT * FROM bot.customer_exness_connections')
    def test_api_https_flags_owner_secrets_and_redacted_errors(self):
        client=TestClient(app.app,base_url='https://testserver');body={'environment':'demo','gateway':'https://gateway.exness.com','account_id':'123','api_key':'private-api-key','private_key':self.private}
        values={'CUSTOMER_EXNESS_ENABLED':'true','PIPLAB_BROKER_VAULT_KEY':key_text(self.key),'DATABASE_URL':self.uri}
        try:
            app.app.dependency_overrides[app.current_user]=lambda:self.owner
            with patch.multiple(app,**values),patch('app.throttle_exness_check'),patch('brokers.customer_connections.check_demo',return_value={'status':'demo_verified'}):
                r=client.post('/api/customer/exness',json=body);self.assertEqual(r.status_code,200);self.assertNotIn('private-api-key',r.text);self.assertNotIn('PRIVATE',r.text)
                self.assertEqual(len(client.get('/api/customer/exness').json()['connections']),1)
                app.app.dependency_overrides[app.current_user]=lambda:self.other
                self.assertEqual(client.get('/api/customer/exness').json()['connections'],[])
                self.assertEqual(client.delete('/api/customer/exness/demo').status_code,200)
                app.app.dependency_overrides[app.current_user]=lambda:self.owner
                self.assertEqual(len(client.get('/api/customer/exness').json()['connections']),1)
                invalid=dict(body,owner_id=self.other);r=client.post('/api/customer/exness',json=invalid);self.assertEqual(r.status_code,422);self.assertNotIn('PRIVATE',r.text)
                insecure=TestClient(app.app,base_url='http://testserver')
                try:self.assertEqual(insecure.post('/api/customer/exness',json=body).status_code,400)
                finally:insecure.close()
            with patch.multiple(app,**values),patch('app.throttle_exness_check'),patch('brokers.customer_connections.check_demo',side_effect=ExnessError('credential secret')):
                r=client.post('/api/customer/exness',json=body);self.assertEqual(r.status_code,503);self.assertNotIn('secret',r.text)
            with patch.object(app,'CUSTOMER_EXNESS_ENABLED','false'):
                self.assertEqual(client.get('/api/customer/exness').status_code,404)
        finally:app.app.dependency_overrides.clear();client.close()
