"""Single-operator demo probe API tests; Supabase/Exness are simulated."""
import unittest
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from fastapi import HTTPException
import app
from brokers.exness_demo import ExnessError


class ExnessAppTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app.app)
        self.owner = str(uuid4())
        self.other = str(uuid4())

    def tearDown(self):
        app.app.dependency_overrides.clear()
        self.client.close()

    def post(self):
        return self.client.post('/api/exness/demo/check', headers={'Authorization': 'Bearer fake'})

    def test_requires_authentication(self):
        self.assertEqual(self.client.post('/api/exness/demo/check').status_code, 401)

    def test_disabled_and_other_user_rejected_before_broker_and_rate_limit(self):
        app.app.dependency_overrides[app.current_user] = lambda: self.other
        with patch.object(app,'EXNESS_DEMO_ENABLED','true'), patch.object(app,'EXNESS_DEMO_OWNER_ID',self.owner), patch('app.check_demo') as broker, patch('app.throttle_exness_check') as limiter:
            self.assertEqual(self.post().status_code,404)
            broker.assert_not_called(); limiter.assert_not_called()
        app.app.dependency_overrides[app.current_user] = lambda: self.owner
        with patch.object(app,'EXNESS_DEMO_ENABLED','false'), patch('app.check_demo') as broker:
            self.assertEqual(self.post().status_code,404); broker.assert_not_called()

    def test_owner_verification_and_no_secrets_in_response(self):
        app.app.dependency_overrides[app.current_user] = lambda: self.owner
        with patch.object(app,'EXNESS_DEMO_ENABLED','true'), patch.object(app,'EXNESS_DEMO_OWNER_ID',self.owner), patch.object(app,'EXNESS_API_KEY','sensitive-key'), patch.object(app,'EXNESS_PRIVATE_KEY','sensitive-private'), patch('app.throttle_exness_check') as limiter, patch('app.check_demo',return_value={'status':'demo_verified'} ) as broker:
            response=self.post()
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['status'],'demo_verified')
        self.assertFalse(response.json()['trading_enabled'])
        self.assertNotIn('sensitive',response.text)
        limiter.assert_called_once()
        broker.assert_called_once()

    def test_demo_snapshot_owner_only_and_redacted_failures(self):
        app.app.dependency_overrides[app.current_user] = lambda: self.other
        with patch.object(app, 'EXNESS_DEMO_ENABLED', 'true'), patch.object(app, 'EXNESS_DEMO_OWNER_ID', self.owner), patch('app.DemoTradingClient') as cls, patch('app.throttle_exness_check') as limiter:
            self.assertEqual(self.client.post('/api/exness/demo/snapshot').status_code, 404)
            cls.assert_not_called(); limiter.assert_not_called()
            app.app.dependency_overrides[app.current_user] = lambda: self.owner
            cls.return_value.snapshot.return_value = {'positions': [], 'orders': [], 'account_state': {}}
            self.assertEqual(self.client.post('/api/exness/demo/snapshot').status_code, 200)
            cls.return_value.snapshot.side_effect = ExnessError('private-data')
            response = self.client.post('/api/exness/demo/snapshot')
            self.assertEqual(response.status_code, 503); self.assertNotIn('private-data', response.text)

    def test_rate_limit_and_broker_failure_fail_closed(self):
        app.app.dependency_overrides[app.current_user] = lambda: self.owner
        with patch.object(app,'EXNESS_DEMO_ENABLED','true'), patch.object(app,'EXNESS_DEMO_OWNER_ID',self.owner):
            with patch('app.throttle_exness_check',side_effect=HTTPException(429,'Too many')), patch('app.check_demo') as broker:
                self.assertEqual(self.post().status_code,429); broker.assert_not_called()
            with patch('app.throttle_exness_check'), patch('app.check_demo',side_effect=ExnessError('sensitive internal detail')):
                r=self.post(); self.assertEqual(r.status_code,503); self.assertNotIn('sensitive',r.text)


class ExnessIntegratedTests(unittest.TestCase):
    @unittest.skipUnless(__import__('os').getenv('REDIS_TEST_SOCKET'), 'Requires isolated Redis')
    def test_authenticated_request_to_signed_mock_exness_with_real_redis(self):
        import os
        import redis
        import httpx
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from brokers.exness_demo import check_demo
        owner = str(uuid4())
        private = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        redis_client = redis.Redis(unix_socket_path=os.environ['REDIS_TEST_SOCKET'], decode_responses=True)
        requests = []
        def fake_broker(req):
            requests.append(req)
            if req.url.path.endswith('access-point'):
                return httpx.Response(200,json={'account_id':'123','access_point':'https://ap.exness.com'})
            return httpx.Response(200,json={'account_id':'123','is_demo':True})
        def run_probe(*args):
            return check_demo(*args, transport=httpx.MockTransport(fake_broker))
        values = {'EXNESS_DEMO_ENABLED':'true','EXNESS_DEMO_OWNER_ID':owner,'EXNESS_GATEWAY_URL':'https://gateway.exness.com','EXNESS_DEMO_ACCOUNT_ID':'123','EXNESS_API_KEY':'mock-api','EXNESS_PRIVATE_KEY':private,'RATE_LIMIT_SECRET':'s'*32,'redis_client':redis_client}
        try:
            with patch.multiple(app, **values), patch('app.authenticated_user',return_value=owner), patch('app.check_demo',side_effect=run_probe):
                client=TestClient(app.app)
                try:
                    result=client.post('/api/exness/demo/check',headers={'Authorization':'Bearer mock-session'})
                    self.assertEqual(result.status_code,200)
                    self.assertEqual(result.json()['status'],'demo_verified')
                    self.assertEqual([r.method for r in requests], ['GET','GET'])
                    self.assertNotIn('mock-api', result.text)
                    self.assertNotIn('PRIVATE', result.text)
                finally:
                    client.close()
        finally:
            redis_client.close()


if __name__=='__main__':
    unittest.main()
