"""Demo order API integration with real disposable PostgreSQL; broker is mocked."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
import httpx
import pgserver
import psycopg
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import app
from brokers.exness_demo_trading import DemoTradingClient

class DemoOrderAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='piplab-orders-api-')
        cls.pg=pgserver.get_server(Path(cls.temp.name)/'data',cleanup_mode='delete');cls.uri=cls.pg.get_uri()
        with psycopg.connect(cls.uri,autocommit=True) as db:
            db.execute('CREATE ROLE anon; CREATE ROLE authenticated; CREATE SCHEMA auth; CREATE TABLE auth.users (id uuid PRIMARY KEY)')
            db.execute(Path('migrations/001_bot_schema.sql').read_text());db.execute(Path('migrations/002_demo_order_intents.sql').read_text());db.execute(Path('migrations/003_demo_entry_controls.sql').read_text());db.execute(Path('migrations/009_demo_risk_reconciliation.sql').read_text());db.execute(Path('migrations/010_customer_live_manual.sql').read_text());db.execute(Path('migrations/011_live_reconciliation.sql').read_text());db.execute(Path('migrations/014_live_emergency_operations.sql').read_text());db.execute(Path('migrations/016_tenant_scoped_operation_ids.sql').read_text())
    @classmethod
    def tearDownClass(cls):cls.pg.cleanup();cls.temp.cleanup()
    def setUp(self):
        self.owner=str(uuid4());self.other=str(uuid4());self.requests=[];self.demo=True;self.uncertain=False;self.recovery_id=None
        with psycopg.connect(self.uri) as db:
            db.execute('TRUNCATE bot.demo_order_intents, bot.demo_entry_controls, bot.demo_entry_control_events CASCADE');db.execute('INSERT INTO auth.users(id) VALUES (%s),(%s)',(self.owner,self.other))
        self.key=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.patches=[patch.object(app,'DATABASE_URL',self.uri),patch.object(app,'EXNESS_DEMO_ENABLED','true'),patch.object(app,'EXNESS_DEMO_TRADING_ENABLED','true'),patch.object(app,'EXNESS_DEMO_OWNER_ID',self.owner),patch.object(app,'EXNESS_DEMO_ACCOUNT_ID','123'),patch('app.throttle_exness_check'),patch('app._demo_trading_client',side_effect=lambda:DemoTradingClient('https://gateway.exness.com','123','fakekey',self.key,transport=httpx.MockTransport(self.broker)))]
        for p in self.patches:p.start()
        app.app.dependency_overrides[app.current_user]=lambda:self.owner
        self.api=TestClient(app.app)
    def tearDown(self):
        self.api.close();app.app.dependency_overrides.clear()
        for p in reversed(self.patches):p.stop()
    def broker(self,req):
        if req.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
        if req.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':self.demo})
        if req.url.path.endswith('/conditions'):return httpx.Response(200,json={'instrument':'EURUSD','trade_mode':'enabled','order_types':['market','limit','stop'],'point_digits':5,'volume_min':'0.01','volume_max':'100','volume_step':'0.01'})
        if req.url.path.endswith('/operations/42'):return httpx.Response(200,json={'operation_id':'42','status':'confirmed', **({'client_request_id':self.recovery_id,'request_type':'create_order'} if self.recovery_id else {})})
        if req.method in ('POST','DELETE'):
            self.requests.append(req)
            with psycopg.connect(self.uri) as db:
                row=db.execute('SELECT state FROM bot.demo_order_intents WHERE request_id=%s',(req.headers['EXN-IDEMPOTENCY-KEY'],)).fetchone()
                self.assertEqual(row,('reserved',))
            if self.uncertain:raise httpx.ReadTimeout('timeout')
            return httpx.Response(202,json={'status':'accepted','operation_id':'42','client_request_id':req.headers['EXN-IDEMPOTENCY-KEY']})
        raise AssertionError('Unexpected request')
    def order(self,**extra):
        data={'request_id':str(uuid4()),'kind':'pending','instrument':'EURUSD','side':'buy','order_type':'limit','volume':'0.01','price':'1.1','stop_loss_price':'1.0','take_profit_price':'1.2'};data.update(extra);return data
    def test_pending_ack_refresh_cancel_and_close(self):
        order=self.order();r=self.api.post('/api/exness/demo/orders',json=order);self.assertEqual(r.status_code,200);self.assertEqual(r.json()['state'],'acknowledged')
        self.assertEqual(json.loads(self.requests[-1].content)['type'],'limit')
        self.assertEqual(self.api.post('/api/exness/demo/orders/'+order['request_id']+'/refresh').json()['state'],'confirmed')
        for kind,key,path in [('cancel','order_id','/orders/7'),('close','position_id','/positions/8')]:
            data={'request_id':str(uuid4()),'kind':kind,key:path[-1]};r=self.api.post('/api/exness/demo/orders',json=data);self.assertEqual(r.json()['state'],'acknowledged');self.assertEqual(self.requests[-1].method,'DELETE');self.assertTrue(self.requests[-1].url.path.endswith(path));self.api.post('/api/exness/demo/orders/'+data['request_id']+'/refresh')
        self.assertEqual(len(self.api.get('/api/exness/demo/orders').json()['items']),3)
    def test_inverted_protection_rejected_before_journal_or_broker(self):
        cases = [self.order(stop_loss_price='1.2',take_profit_price='1.0'),
                 self.order(stop_loss_price='1.1'), self.order(take_profit_price='1.1'),
                 self.order(price='1.3'),self.order(side='sell'),
                 self.order(side='sell',stop_loss_price='1.2',take_profit_price='1.0',price='1.3')]
        for data in cases:
            with self.subTest(data=data):self.assertEqual(self.api.post('/api/exness/demo/orders',json=data).status_code,400)
        self.assertFalse(self.requests)
        with psycopg.connect(self.uri) as db:self.assertEqual(db.execute('SELECT count(*) FROM bot.demo_order_intents').fetchone()[0],0)

    def test_auth_flags_validation_and_live_gate(self):
        app.app.dependency_overrides[app.current_user]=lambda:self.other
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=self.order()).status_code,404);self.assertFalse(self.requests)
        app.app.dependency_overrides[app.current_user]=lambda:self.owner
        with patch.object(app,'EXNESS_DEMO_TRADING_ENABLED','false'):
            self.assertEqual(self.api.post('/api/exness/demo/orders',json=self.order()).status_code,404)
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=self.order(volume='0.11')).status_code,400)
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=self.order(owner_id=self.other)).status_code,422)
        self.demo=False;r=self.api.post('/api/exness/demo/orders',json=self.order());self.assertEqual(r.json()['state'],'preflight_failed');self.assertFalse(self.requests)
    def test_pause_is_owner_only_and_blocks_new_entries_without_redis(self):
        app.app.dependency_overrides[app.current_user]=lambda:self.other
        self.assertEqual(self.api.post('/api/exness/demo/entry-control',json={'paused':True}).status_code,404)
        app.app.dependency_overrides[app.current_user]=lambda:self.owner
        with patch('app.throttle_exness_check',side_effect=RuntimeError('redis down')):
            self.assertTrue(self.api.post('/api/exness/demo/entry-control',json={'paused':True}).json()['entries_paused'])
        self.assertTrue(self.api.get('/api/exness/demo/entry-control').json()['entries_paused'])
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=self.order()).status_code,409);self.assertFalse(self.requests)
        cancel={'request_id':str(uuid4()),'kind':'cancel','order_id':'7'}
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=cancel).json()['state'],'acknowledged')
        self.assertEqual(self.requests[-1].method,'DELETE')
        self.assertEqual(self.api.post('/api/exness/demo/entry-control',json={'paused':'false'}).status_code,422)
        self.assertFalse(self.api.post('/api/exness/demo/entry-control',json={'paused':False}).json()['entries_paused'])

    def test_recovery_requires_matching_provider_id_and_owner(self):
        self.uncertain=True;data=self.order();rid=data['request_id']
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=data).json()['state'],'unknown')
        url='/api/exness/demo/orders/'+rid+'/recover'
        self.assertEqual(self.api.post(url,json={'operation_id':'42'}).status_code,409)
        app.app.dependency_overrides[app.current_user]=lambda:self.other
        self.assertEqual(self.api.post(url,json={'operation_id':'42'}).status_code,404)
        app.app.dependency_overrides[app.current_user]=lambda:self.owner
        self.recovery_id=rid
        self.assertEqual(self.api.post(url,json={'operation_id':'42'}).json()['state'],'confirmed')
        self.assertEqual(self.api.get('/api/exness/demo/orders').json()['items'][0]['operation_id'],'42')

    def test_timeout_unknown_and_duplicate_block_all_retry(self):
        self.uncertain=True;data=self.order();r=self.api.post('/api/exness/demo/orders',json=data);self.assertEqual(r.json()['state'],'unknown');self.assertEqual(len(self.requests),1)
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=data).status_code,409)
        self.assertEqual(self.api.post('/api/exness/demo/orders',json=self.order()).status_code,409)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.api.get('/api/exness/demo/orders').json()['items'][0]['state'],'unknown')
