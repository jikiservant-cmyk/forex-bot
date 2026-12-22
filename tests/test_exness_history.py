"""Read-only Exness demo history contract and ownership tests; network is mocked."""
import base64
import json
import unittest
from unittest.mock import patch
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from brokers.exness_demo import read_demo_deals, ExnessError
import app


def unb64(s): return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


class ExnessHistoryTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        self.calls=[]
        self.demo=True
        self.limits={'limits':{'rest':{'methods':[{'api_operation_id':'getDealsHistory','limits':{'history_age_days':30,'history_range_days':1}}]}}}
        self.deals={'items':[{'event_time':'2026-12-01T00:00:00Z','deal':{'deal_id':'1','type':'open','instrument':'EURUSD','direction':'buy','volume':'0.01','price':'1.0101','sensitive':'hidden'}},{'event_time':'2026-12-01T00:01:00Z','deal':{'deal_id':'2','type':'balance'}}], 'has_more':True}

    def broker(self, req):
        self.calls.append(req)
        self.assertEqual(req.method,'GET')
        raw=unb64(req.headers['EXN-DATA'])
        self.key.public_key().verify(unb64(req.headers['EXN-SIGN']),raw)
        self.assertEqual(json.loads(raw)['path'],req.url.raw_path.decode())
        if req.url.path.endswith('access-point'):
            return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
        if req.url.path.endswith('/account'):
            return httpx.Response(200,json={'account_id':'123','is_demo':self.demo})
        if req.url.path.endswith('/limits'):
            return httpx.Response(200,json=self.limits)
        if req.url.path.endswith('/deals'):
            self.assertEqual(req.url.params['limit'],'25')
            return httpx.Response(200,json=self.deals)
        raise AssertionError('Unexpected endpoint')

    def read(self):
        return read_demo_deals('https://gateway.exness.com','123','key',self.pem,transport=httpx.MockTransport(self.broker))

    def test_bounded_demo_read_and_excludes_sensitive_fields(self):
        data=self.read()
        self.assertEqual(len(self.calls),4)
        self.assertEqual(data['source'],'exness_demo')
        self.assertTrue(data['has_more'])
        self.assertEqual(data['items'][0]['type'],'open')
        self.assertEqual(data['items'][1]['type'],'balance')
        self.assertNotIn('sensitive',str(data)); self.assertNotIn('deal_id',str(data))

    def test_no_deal_history_calls_for_live_account(self):
        self.demo=False
        with self.assertRaises(ExnessError): self.read()
        self.assertEqual(len(self.calls),2)

    def test_missing_invalid_limits_fail_closed(self):
        for limits in ({}, {'limits':{'rest':{'methods':[]}}}, {'limits':{'rest':{'methods':[{'api_operation_id':'getDealsHistory','limits':{'history_age_days':0,'history_range_days':1}}]}}}):
            self.calls=[]; self.limits=limits
            with self.subTest(limits=limits), self.assertRaises(ExnessError): self.read()
            self.assertEqual(len(self.calls),3)

    def test_bad_history_does_not_return_partial_results(self):
        for body in ({'items':'bad'}, {'items':[{'deal':{}}]}, {'items':[],'has_more':'true'}, {'items':[{'event_time':'a','deal':{'type':'x','price':{'bad':1}}}]}):
            self.deals=body
            with self.subTest(body=body), self.assertRaises(ExnessError): self.read()

    def test_route_owner_authorization_and_failure(self):
        client=TestClient(app.app); owner=str(uuid4()); other=str(uuid4())
        try:
            with patch.object(app,'EXNESS_DEMO_ENABLED','true'), patch.object(app,'EXNESS_DEMO_OWNER_ID',owner), patch('app.throttle_exness_check'), patch('app.read_demo_deals',return_value={'source':'exness_demo','items':[]}) as probe:
                app.app.dependency_overrides[app.current_user]=lambda: other
                self.assertEqual(client.post('/api/exness/demo/deals').status_code,404); probe.assert_not_called()
                app.app.dependency_overrides[app.current_user]=lambda: owner
                self.assertEqual(client.post('/api/exness/demo/deals').status_code,200); probe.assert_called_once()
            with patch.object(app,'EXNESS_DEMO_ENABLED','true'), patch.object(app,'EXNESS_DEMO_OWNER_ID',owner), patch('app.throttle_exness_check'), patch('app.read_demo_deals',side_effect=ExnessError('SECRET')):
                response=client.post('/api/exness/demo/deals');self.assertEqual(response.status_code,503);self.assertNotIn('SECRET',response.text)
        finally:
            app.app.dependency_overrides.clear();client.close()


if __name__=='__main__': unittest.main()
