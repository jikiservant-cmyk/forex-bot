"""Owner-scoped paginated history with signed, simulated Exness responses."""
import base64
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from brokers.exness_demo import ExnessError
from brokers.exness_history import read_deals_page
import app


def unb64(value): return base64.urlsafe_b64decode(value+'='*(-len(value)%4))

class PagedHistoryTests(unittest.TestCase):
    def setUp(self):
        self.key=Ed25519PrivateKey.generate();self.pem=self.key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        self.demo=True;self.calls=[];self.now=datetime(2026,12,18,12,tzinfo=timezone.utc)
        self.limits={'limits':{'rest':{'methods':[{'api_operation_id':'getDealsHistory','limits':{'history_age_days':30,'history_range_days':2}}]}}}
        self.response={'items':[{'event_time':'2026-12-17T10:00:00Z','deal':{'deal_id':'11','type':'close','instrument':'EURUSD','direction':'sell','volume':'0.01','price':'1.01','profit':{'amount':'-1.2','currency':'USD'},'private':'secret'}}],'has_more':True,'next_cursor':'opaque+/= page'}
    def broker(self,req):
        self.calls.append(req);self.assertEqual(req.method,'GET')
        raw=unb64(req.headers['EXN-DATA']);self.key.public_key().verify(unb64(req.headers['EXN-SIGN']),raw)
        self.assertEqual(json.loads(raw)['path'],req.url.raw_path.decode())
        if req.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
        if req.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':self.demo})
        if req.url.path.endswith('/limits'):return httpx.Response(200,json=self.limits)
        if req.url.path.endswith('/deals'):return httpx.Response(200,json=self.response)
        raise AssertionError('unexpected path')
    def read(self,**kwargs):
        kwargs.setdefault('expected_demo',True)
        return read_deals_page('https://gateway.exness.com','123','key',self.pem,transport=httpx.MockTransport(self.broker),now=self.now,**kwargs)
    def test_range_and_cursor_pages_are_separate_and_exactly_signed(self):
        page=self.read(start='2026-12-17T00:00:00Z',end='2026-12-18T00:00:00Z')
        self.assertEqual(page['source'],'exness_demo');self.assertEqual(page['items'][0]['profit']['amount'],'-1.2');self.assertNotIn('secret',str(page))
        req=self.calls[-1];self.assertEqual(req.url.params['limit'],'50');self.assertEqual(req.url.params['from'],'2026-12-17T00:00:00Z');self.assertNotIn('cursor',req.url.params)
        self.calls=[];self.response={'items':[],'has_more':False};result=self.read(cursor=page['next_cursor'])
        self.assertFalse(result['has_more']);self.assertEqual(len(self.calls),3);self.assertEqual(self.calls[-1].url.params['cursor'],'opaque+/= page');self.assertNotIn('from',self.calls[-1].url.params)
    def test_demo_live_environment_checks(self):
        self.demo=False
        with self.assertRaises(ExnessError):self.read(start='2026-12-17T00:00:00Z',end='2026-12-18T00:00:00Z')
        self.assertEqual(len(self.calls),2)
        self.calls=[];self.response={'items':[],'has_more':False}
        result=self.read(expected_demo=False,start='2026-12-17T00:00:00Z',end='2026-12-18T00:00:00Z')
        self.assertEqual(result['source'],'exness_live')
        self.demo=None
        with self.assertRaises(ExnessError):self.read(expected_demo=False,cursor='opaque')
    def test_range_and_missing_limits_fail_before_history(self):
        bad=[{'start':'2026-12-18T00:00:00Z','end':'2026-12-17T00:00:00Z'}, {'start':'2026-12-17','end':'2026-12-18'}, {'cursor':'x','start':'2026-12-17T00:00:00Z'}, {'cursor':'x\r\nother'}]
        for params in bad:
            self.calls=[]
            with self.subTest(params=params),self.assertRaises(ExnessError):self.read(**params)
            self.assertFalse(self.calls)
        for params in ({'start':'2026-10-01T00:00:00Z','end':'2026-10-02T00:00:00Z'},{'start':'2026-12-10T00:00:00Z','end':'2026-12-17T00:00:00Z'}):
            self.calls=[]
            with self.assertRaises(ExnessError):self.read(**params)
            self.assertEqual(len(self.calls),3)
        self.calls=[];self.limits={}
        with self.assertRaises(ExnessError):self.read(start='2026-12-17T00:00:00Z',end='2026-12-18T00:00:00Z')
        self.assertEqual(len(self.calls),3)
    def test_malformed_data_and_cursor_fail_closed(self):
        for body in ({'items':'bad'}, {'items':[],'has_more':True}, {'items':[],'next_cursor':'bad\n'}, {'items':[],'has_more':True,'next_cursor':'opaque'}, {'items':[],'has_more':False,'next_cursor':'another'}, {'items':[{'event_time':'x','deal':{'deal_id':'1','type':'close','profit':{'amount':{},'currency':'USD'}}}]}):
            self.response=body
            with self.subTest(body=body),self.assertRaises(ExnessError):self.read(cursor='opaque')
    def test_routes_authorize_separate_owners_and_validate(self):
        demo,live,other=str(uuid4()),str(uuid4()),str(uuid4());client=TestClient(app.app)
        try:
            with patch.object(app,'EXNESS_DEMO_ENABLED','true'),patch.object(app,'EXNESS_DEMO_OWNER_ID',demo),patch.object(app,'EXNESS_LIVE_READ_ENABLED','true'),patch.object(app,'EXNESS_LIVE_OWNER_ID',live),patch('app.throttle_exness_check') as limit,patch('app.read_deals_page',return_value={'items':[]}) as reader:
                app.app.dependency_overrides[app.current_user]=lambda:other
                self.assertEqual(client.post('/api/exness/demo/history/page',json={'cursor':'x'}).status_code,404);limit.assert_not_called();reader.assert_not_called()
                app.app.dependency_overrides[app.current_user]=lambda:demo
                self.assertEqual(client.post('/api/exness/live/history/page',json={'cursor':'x'}).status_code,404)
                self.assertEqual(client.post('/api/exness/demo/history/page',json={'start':'2026-12-17T00:00:00Z','end':'2026-12-18T00:00:00Z','cursor':'x'}).status_code,422)
                self.assertEqual(client.post('/api/exness/demo/history/page',json={'cursor':'x'}).status_code,200);self.assertTrue(reader.call_args.kwargs['expected_demo'])
                app.app.dependency_overrides[app.current_user]=lambda:live
                self.assertEqual(client.post('/api/exness/live/history/page',json={'cursor':'x'}).status_code,200);self.assertFalse(reader.call_args.kwargs['expected_demo'])
                reader.side_effect=ExnessError('secret private')
                r=client.post('/api/exness/live/history/page',json={'cursor':'x'});self.assertEqual(r.status_code,503);self.assertNotIn('secret',r.text)
        finally:app.app.dependency_overrides.clear();client.close()
