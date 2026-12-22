"""Exness demo market data tests; no real provider calls."""
import base64
import json
import unittest
from unittest.mock import patch
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import app
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import DemoTradingClient


def decode(value):return base64.urlsafe_b64decode(value+'='*(-len(value)%4))

class DemoCandleTests(unittest.TestCase):
    def setUp(self):
        self.key=Ed25519PrivateKey.generate();pem=self.key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.client=DemoTradingClient('https://gateway.exness.com','123','demo-key',pem,transport=httpx.MockTransport(self.broker))
        self.calls=[];self.demo=True
        self.limits={'limits':{'rest':{'methods':[{'api_operation_id':'getCandleHistory','limits':{'max_candles_per_request':2}}]}}}
        self.candles={'candles':[{'time':'2026-12-01T00:00:00Z','open':1.1,'high':1.2,'low':1.0,'close':1.15,'volume':20,'unwanted':'private'}, {'time':'2026-12-01T00:15:00Z','open':1.15,'high':1.3,'low':1.1,'close':1.2,'volume':10}]}
    def broker(self,req):
        self.calls.append(req);self.assertEqual(req.method,'GET')
        signed=decode(req.headers['EXN-DATA']);self.key.public_key().verify(decode(req.headers['EXN-SIGN']),signed)
        self.assertEqual(json.loads(signed)['path'],req.url.raw_path.decode())
        if req.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
        if req.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':self.demo})
        if req.url.path.endswith('/limits'):return httpx.Response(200,json=self.limits)
        if req.url.path.endswith('/candles'):
            self.assertEqual(req.url.params['count'],'-2');self.assertEqual(req.url.params['price_type'],'bid');self.assertEqual(req.url.params['instrument'],'EURUSD');self.assertEqual(req.url.params['timeframe'],'M15')
            return httpx.Response(200,json=self.candles)
        raise AssertionError('unexpected provider call')
    def test_valid_candles_respect_limit_and_sign_encoded_query(self):
        result=self.client.recent_candles('EURUSD','M15')
        self.assertEqual(result['source'],'exness_demo_bid');self.assertEqual(len(result['candles']),2);self.assertNotIn('private',str(result));self.assertTrue(result['may_include_incomplete']);self.assertEqual(len(self.calls),4)
    def test_live_and_bad_inputs_never_request_candles(self):
        self.demo=False
        with self.assertRaises(ExnessError):self.client.recent_candles('EURUSD','M15')
        self.assertEqual(len(self.calls),2)
        for symbol,tf in [('../x','M15'),('EURUSD','M99')]:
            self.calls=[]
            with self.assertRaises(ExnessError):self.client.recent_candles(symbol,tf)
            self.assertFalse(self.calls)
    def test_missing_bad_or_duplicate_limits_fail_closed(self):
        for limits in ({}, {'limits':{'rest':{'methods':[]}}}, {'limits':{'rest':{'methods':[{'api_operation_id':'getCandleHistory','limits':{'max_candles_per_request':True}}]}}}):
            self.limits=limits;self.calls=[]
            with self.assertRaises(ExnessError):self.client.recent_candles('EURUSD','M15')
            self.assertEqual(len(self.calls),3)
    def test_invalid_candles_fail_closed(self):
        invalid=[{'candles':[]},{'candles':'bad'},{'candles':[{'time':'bad','open':1,'high':2,'low':1,'close':1,'volume':0}]}, {'candles':[{'time':'2026-12-01T00:00:00Z','open':1,'high':0.5,'low':0.1,'close':1,'volume':0}]}, {'candles':[{'time':'2026-12-01T00:00:00Z','open':True,'high':2,'low':1,'close':1,'volume':0}]}]
        self.candles=invalid[0];self.assertEqual(self.client.recent_candles('EURUSD','M15')['candles'],[])
        for body in invalid[1:]:
            self.candles=body
            with self.subTest(body=body), self.assertRaises(ExnessError):self.client.recent_candles('EURUSD','M15')
    def test_endpoint_authorization_and_errors(self):
        owner=str(uuid4());other=str(uuid4());client=TestClient(app.app)
        try:
            app.app.dependency_overrides[app.current_user]=lambda:other
            with patch.object(app,'EXNESS_DEMO_ENABLED','true'),patch.object(app,'EXNESS_DEMO_OWNER_ID',owner),patch('app.throttle_exness_check') as limit,patch('app.DemoTradingClient') as broker:
                self.assertEqual(client.post('/api/exness/demo/candles',json={'instrument':'EURUSD','timeframe':'M15'}).status_code,404);broker.assert_not_called();limit.assert_not_called()
                app.app.dependency_overrides[app.current_user]=lambda:owner
                self.assertEqual(client.post('/api/exness/demo/candles',json={'instrument':'EURUSD','timeframe':'H99'}).status_code,422)
                broker.return_value.recent_candles.return_value={'source':'exness_demo_bid','candles':[]}
                self.assertEqual(client.post('/api/exness/demo/candles',json={'instrument':'EURUSD','timeframe':'M15'}).status_code,200)
                broker.return_value.recent_candles.side_effect=ExnessError('secret')
                r=client.post('/api/exness/demo/candles',json={'instrument':'EURUSD','timeframe':'M15'});self.assertEqual(r.status_code,503);self.assertNotIn('secret',r.text)
        finally:app.app.dependency_overrides.clear();client.close()
