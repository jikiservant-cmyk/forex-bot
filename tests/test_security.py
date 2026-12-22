import hashlib
import hmac
import unittest
from unittest.mock import patch

from billing import verify_najiki_notification


class BillingVerificationTests(unittest.TestCase):
    def test_signed_message_and_replay_window(self):
        body = b'{"status":"success"}'
        timestamp = '1800000000000'
        digest = hmac.new(b'test-secret', timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
        signature = f't={timestamp},v={digest}'
        verify = lambda b, t, s, n: verify_najiki_notification('test-secret', b, t, s, now_ms=n)
        self.assertTrue(verify(body, timestamp, signature, int(timestamp)))
        self.assertTrue(verify(body, timestamp, signature, int(timestamp) + 300000))
        self.assertFalse(verify(body, timestamp, signature, int(timestamp) + 300001))
        self.assertFalse(verify(body + b' ', timestamp, signature, int(timestamp)))
        self.assertFalse(verify(body, timestamp, 't=1,v=é', int(timestamp)))
        self.assertFalse(verify(body, str(int(timestamp) + 1), signature, int(timestamp)))
        self.assertFalse(verify_najiki_notification('', body, timestamp, signature, now_ms=int(timestamp)))


class ApiSecurityTests(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app import app
        self.app = app
        self.client = TestClient(app)  # no lifespan: tests do not touch a real database
        self.limiter = patch('app.throttle_session_validation')
        self.limiter.start()

    def tearDown(self):
        self.app.dependency_overrides.clear()
        self.limiter.stop()
        self.client.close()

    def test_protected_routes_reject_missing_token(self):
        self.assertEqual(self.client.get('/api/state').status_code, 401)
        self.assertEqual(self.client.post('/api/replay', json={'action': 'play'}).status_code, 401)
        self.assertEqual(self.client.get('/api/billing').status_code, 401)

    def test_malformed_user_identity_from_auth_is_rejected(self):
        import httpx
        for user in ({'id': "x' OR true --"}, {'id': None}, {}, []):
            with self.subTest(user=user), patch('app.httpx.get', return_value=httpx.Response(200, json=user)):
                response = self.client.get('/api/state', headers={'Authorization': 'Bearer arbitrary'})
                self.assertEqual(response.status_code, 503)

    def test_auth_service_failure_fails_closed(self):
        from app import current_user
        import httpx
        with patch('app.httpx.get', side_effect=httpx.ConnectError('offline')):
            response = self.client.get('/api/state', headers={'Authorization':'Bearer arbitrary'})
        self.assertEqual(response.status_code, 503)

    def test_owner_comes_from_verified_token_not_body(self):
        from app import current_user
        self.app.dependency_overrides[current_user] = lambda: 'user-a'
        with patch('app.session_action', return_value={'status':'paused'}) as action:
            self.assertEqual(self.client.get('/api/state').status_code, 200)
            action.assert_called_once_with('user-a')
        response = self.client.post('/api/replay', json={'action':'reset','owner_id':'user-b'})
        self.assertEqual(response.status_code, 422)

    def test_billing_is_disabled(self):
        from app import current_user
        self.app.dependency_overrides[current_user] = lambda: 'user-a'
        self.assertFalse(self.client.get('/api/billing').json()['enabled'])
        self.assertNotEqual(self.client.post('/api/webhooks/najiki', json={}).status_code, 200)

    def test_unknown_static_path_not_served(self):
        self.assertEqual(self.client.get('/.env').status_code, 404)
        self.assertEqual(self.client.get('/paper.py').status_code, 404)


if __name__ == '__main__':
    unittest.main()
