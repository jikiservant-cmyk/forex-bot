"""Strict demo/real account isolation with simulated HTTP only."""
import unittest
from uuid import uuid4
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import DemoTradingClient
from brokers.exness_live_trading import LiveTradingClient


class AccountEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.demo=False;self.calls=[]
        key=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        def broker(req):
            if req.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
            if req.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':self.demo})
            if req.url.path.endswith('/conditions'):return httpx.Response(200,json={'instrument':'EURUSD','trade_mode':'enabled','order_types':['market'],'point_digits':5,'volume_min':'0.01','volume_max':'100','volume_step':'0.01'})
            if req.method=='POST':self.calls.append(req);return httpx.Response(202,json={'status':'accepted','operation_id':'42'})
            raise AssertionError('unexpected')
        self.transport=httpx.MockTransport(broker)
        self.live=LiveTradingClient('https://gateway.exness.com','123','key',key,transport=self.transport)
        self.demo_client=DemoTradingClient('https://gateway.exness.com','123','key',key,transport=self.transport)
    def place(self,client):
        return client.open_market(request_id=str(uuid4()),instrument='EURUSD',side='buy',volume='0.01',stop_loss_price='1',take_profit_price='2')
    def test_live_candle_reads_cannot_use_demo_account(self):
        self.demo=True
        with self.assertRaises(ExnessError):self.live.recent_candles('EURUSD','M15')
        self.assertEqual(self.calls,[])

    def test_live_requires_exact_false_and_demo_still_requires_true(self):
        for value in (True,None,0,'false'):
            self.demo=value
            with self.subTest(value=value),self.assertRaises(ExnessError):self.place(self.live)
        self.assertFalse(self.calls)
        self.demo=False;self.assertEqual(self.place(self.live)['status'],'acknowledged')
        with self.assertRaises(ExnessError):self.place(self.demo_client)
        self.demo=True;self.assertEqual(self.place(self.demo_client)['status'],'acknowledged')
        self.assertEqual(len(self.calls),2)
