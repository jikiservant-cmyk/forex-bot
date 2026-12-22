"""Live-account read-only feature tests using fake broker and fake Auth."""
import unittest
from unittest.mock import patch
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from brokers.exness_demo import check_live_read_only, read_live_deals, check_demo, ExnessError
import app


class LiveReadTests(unittest.TestCase):
    def setUp(self):
        self.key=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.is_demo=False;self.calls=[]
    def broker(self,req):
        self.calls.append(req)
        self.assertEqual(req.method,'GET')
        if req.url.path.endswith('access-point'): return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
        if req.url.path.endswith('/account'): return httpx.Response(200,json={'account_id':'123','is_demo':self.is_demo})
        if req.url.path.endswith('/limits'): return httpx.Response(200,json={'limits':{'rest':{'methods':[{'api_operation_id':'getDealsHistory','limits':{'history_age_days':30,'history_range_days':1}}]}}})
        if req.url.path.endswith('/deals'): return httpx.Response(200,json={'items':[{'event_time':'time','deal':{'type':'balance'}}],'has_more':False})
        raise AssertionError('Unexpected request')
    def run_broker(self,fn):
        return fn('https://gateway.exness.com','123','fake-key',self.key,transport=httpx.MockTransport(self.broker))
    def test_live_check_and_bounded_history(self):
        self.assertEqual(self.run_broker(check_live_read_only),{'status':'live_verified','trading_enabled':False})
        self.calls.clear(); data=self.run_broker(read_live_deals)
        self.assertEqual(data['source'],'exness_live');self.assertEqual(data['items'][0]['type'],'balance');self.assertEqual(len(self.calls),4)
    def test_strict_demo_live_separation(self):
        with self.assertRaises(ExnessError):self.run_broker(check_demo)
        for demo in (True,None,0,'false'):
            self.is_demo=demo;self.calls=[]
            with self.subTest(demo=demo),self.assertRaises(ExnessError):self.run_broker(read_live_deals)
            self.assertEqual(len(self.calls),2)
    def test_live_routes_owner_enabled_rate_limit_and_redaction(self):
        client=TestClient(app.app);owner=str(uuid4());other=str(uuid4())
        try:
            self.assertEqual(client.post('/api/exness/live/check').status_code,401)
            with patch.object(app,'EXNESS_LIVE_READ_ENABLED','true'),patch.object(app,'EXNESS_LIVE_OWNER_ID',owner),patch('app.throttle_exness_check') as limit,patch('app.check_live_read_only',return_value={'status':'live_verified'}) as check,patch('app.read_live_deals',return_value={'source':'exness_live','items':[]}) as deals:
                app.app.dependency_overrides[app.current_user]=lambda:other
                self.assertEqual(client.post('/api/exness/live/check').status_code,404);self.assertEqual(client.post('/api/exness/live/deals').status_code,404);check.assert_not_called();deals.assert_not_called();limit.assert_not_called()
                app.app.dependency_overrides[app.current_user]=lambda:owner
                result=client.post('/api/exness/live/check');self.assertEqual(result.status_code,200);self.assertFalse(result.json()['trading_enabled'])
                self.assertEqual(client.post('/api/exness/live/deals').json()['source'],'exness_live')
            with patch.object(app,'EXNESS_LIVE_READ_ENABLED','false'),patch('app.check_live_read_only') as check:
                self.assertEqual(client.post('/api/exness/live/check').status_code,404);check.assert_not_called()
            with patch.object(app,'EXNESS_LIVE_READ_ENABLED','true'),patch.object(app,'EXNESS_LIVE_OWNER_ID',owner),patch('app.throttle_exness_check'),patch('app.read_live_deals',side_effect=ExnessError('sensitive credential')):
                r=client.post('/api/exness/live/deals');self.assertEqual(r.status_code,503);self.assertNotIn('sensitive',r.text)
        finally:
            app.app.dependency_overrides.clear();client.close()

if __name__=='__main__':unittest.main()
