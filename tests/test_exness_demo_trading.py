import base64
import hashlib
import json
import unittest
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from brokers.exness_demo import ExnessError
from brokers.exness_demo_trading import DemoTradingClient, UnknownOutcome


def decode(value): return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))

class TradingTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        self.demo=True; self.posts=[]; self.post_status=202; self.ack={'operation_id':'45','status':'accepted','client_request_id':'1234567890abcdef'};self.status='pending'
        self.client=DemoTradingClient('https://gateway.exness.com','123','key',pem,transport=httpx.MockTransport(self.broker))
    def broker(self, request):
        signed=decode(request.headers['EXN-DATA']); self.key.public_key().verify(decode(request.headers['EXN-SIGN']),signed)
        signed=json.loads(signed)
        self.assertEqual(signed['path'],request.url.raw_path.decode());self.assertEqual(signed['method'],request.method)
        self.assertEqual(signed['body_hash'],base64.urlsafe_b64encode(hashlib.sha256(request.content).digest()).rstrip(b'=').decode())
        if request.url.path.endswith('access-point'):return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
        if request.url.path.endswith('/account'):return httpx.Response(200,json={'account_id':'123','is_demo':self.demo})
        if request.url.path.endswith('/conditions'):return httpx.Response(200,json={'instrument':'EURUSD','trade_mode':'enabled','order_types':['market','limit','stop'],'point_digits':5,'volume_min':'0.01','volume_max':'100','volume_step':'0.01'})
        if request.url.path.endswith('/snapshot'):return httpx.Response(200,json={'positions':[{'position_id':'7','instrument':'EURUSD','volume':'0.01'}],'orders':[],'account_state':{'balance':'100.00','equity':'99.00'}})
        if request.method in ('POST','DELETE'):
            self.posts.append(request)
            self.assertEqual(signed['idempotency_key'],'1234567890abcdef')
            return httpx.Response(self.post_status,json=self.ack)
        if request.url.path.endswith('/operations/45'):return httpx.Response(200,json={'operation_id':'45','status':self.status})
        raise AssertionError('Unexpected broker call')
    def submit(self,**overrides):
        args=dict(request_id='1234567890abcdef',instrument='EURUSD',side='buy',volume='0.01',stop_loss_price='1.0',take_profit_price='1.2');args.update(overrides)
        return self.client.open_market(**args)
    def test_ack_is_not_fill_and_polling(self):
        self.assertEqual(self.submit()['status'],'acknowledged');self.assertEqual(self.client.operation_status('45')['status'],'pending')
        self.status='confirmed';self.assertEqual(self.client.operation_status('45')['status'],'confirmed');self.assertEqual(len(self.posts),1)
        self.assertEqual(json.loads(self.posts[0].content)['volume'],'0.01')
    def test_live_and_ambiguous_demo_never_mutate(self):
        for value in (False,None,'true',1):
            self.demo=value
            with self.subTest(value=value),self.assertRaises(ExnessError):self.submit()
        self.assertFalse(self.posts)
    def test_bad_input_never_mutates(self):
        for bad in ({'volume':'NaN'},{'volume':'0'},{'side':'short'},{'instrument':'../../'},{'request_id':'x'},{'stop_loss_price':'-1'}):
            with self.subTest(bad=bad),self.assertRaises(ExnessError):self.submit(**bad)
        self.assertFalse(self.posts)
    def test_inverted_market_and_pending_protection_rejected_by_adapter(self):
        for bad in ({'stop_loss_price':'1.2','take_profit_price':'1.0'},
                    {'side':'sell','stop_loss_price':'1.0','take_profit_price':'1.2'},
                    {'stop_loss_price':'1.2','take_profit_price':'1.2'}):
            with self.subTest(bad=bad),self.assertRaises(ExnessError):self.submit(**bad)
        for side,price,sl,tp in [('buy','1.0','1.0','1.2'),('buy','1.3','1.0','1.2'),
                                 ('sell','1.0','1.2','1.0'),('sell','1.3','1.2','1.0')]:
            with self.subTest(side=side,price=price),self.assertRaises(ExnessError):
                self.client.place_pending(request_id='1234567890abcdef',instrument='EURUSD',side=side,order_type='limit',volume='0.01',price=price,stop_loss_price=sl,take_profit_price=tp)
        self.assertEqual(self.posts,[])

    def test_bad_instrument_volume_and_precision_prevent_submission(self):
        for bad in ({'volume':'0.015'}, {'volume':'100.01'}, {'stop_loss_price':'1.123456'}):
            with self.subTest(bad=bad), self.assertRaises(ExnessError): self.submit(**bad)
        self.assertFalse(self.posts)

    def test_ambiguous_response_never_retries(self):
        self.post_status=503
        with self.assertRaises(UnknownOutcome):self.submit()
        self.assertEqual(len(self.posts),1)
        self.posts=[];self.post_status=202;self.ack={}
        with self.assertRaises(UnknownOutcome):self.submit()
        self.assertEqual(len(self.posts),1)
    def test_malformed_ack_matrix_is_unknown_and_never_retried(self):
        responses = [httpx.Response(500,json={'status':'accepted','operation_id':'45'}),
                     httpx.Response(202,json=[]),httpx.Response(202,json={'status':'confirmed','operation_id':'45'}),
                     httpx.Response(202,json={'status':'accepted','operation_id':45}),
                     httpx.Response(202,json={'status':'accepted','operation_id':'18446744073709551616'}),
                     httpx.Response(202,json={'status':'accepted','operation_id':'45','client_request_id':'wrong'}),
                     httpx.Response(202,content=b'not json'),httpx.Response(202,content=b'x'*65537)]
        original=self.broker
        for response in responses:
            sent=[]
            def transport(req):
                if req.method=='POST':sent.append(req);return response
                return original(req)
            self.client.transport=httpx.MockTransport(transport)
            with self.subTest(response=response.status_code),self.assertRaises(UnknownOutcome):self.submit()
            self.assertEqual(len(sent),1)

    def test_post_timeout_is_unknown_and_not_retried(self):
        original = self.broker
        def timeout(req):
            if req.method == 'POST':
                self.posts.append(req)
                raise httpx.ReadTimeout('simulated timeout')
            return original(req)
        self.client.transport = httpx.MockTransport(timeout)
        with self.assertRaises(UnknownOutcome): self.submit()
        self.assertEqual(len(self.posts), 1)

    def test_snapshot_and_full_close_require_demo_and_close_ack_is_not_fill(self):
        snap=self.client.snapshot();self.assertEqual(snap['positions'][0]['position_id'],'7')
        result=self.client.close_position(request_id='1234567890abcdef',position_id='7')
        self.assertEqual(result['status'],'acknowledged');self.assertEqual(self.posts[-1].method,'DELETE')
        self.assertTrue(self.posts[-1].url.path.endswith('/positions/7'));self.assertEqual(self.posts[-1].content,b'')
        self.posts=[];self.demo=False
        with self.assertRaises(ExnessError):self.client.close_position(request_id='1234567890abcdef',position_id='7')
        with self.assertRaises(ExnessError):self.client.snapshot()
        self.assertFalse(self.posts)

    def test_pending_order_and_cancel_signed_correctly(self):
        result=self.client.place_pending(request_id='1234567890abcdef',instrument='EURUSD',side='buy',order_type='limit',volume='0.01',price='1.1',stop_loss_price='1.0',take_profit_price='1.2')
        self.assertEqual(result['status'],'acknowledged');self.assertTrue(self.posts[-1].url.path.endswith('/orders'));self.assertEqual(json.loads(self.posts[-1].content)['type'],'limit')
        self.client.cancel_order(request_id='1234567890abcdef',order_id='66')
        self.assertEqual(self.posts[-1].method,'DELETE');self.assertTrue(self.posts[-1].url.path.endswith('/orders/66'))
        self.posts.clear();self.demo=False
        with self.assertRaises(ExnessError):self.client.cancel_order(request_id='1234567890abcdef',order_id='66')
        with self.assertRaises(ExnessError):self.client.place_pending(request_id='1234567890abcdef',instrument='EURUSD',side='buy',order_type='stop',volume='0.01',price='1.1',stop_loss_price='1',take_profit_price='2')
        self.assertFalse(self.posts)

    def test_unknown_status_fails_closed(self):
        self.status='mystery'
        with self.assertRaises(ExnessError):self.client.operation_status('45')
