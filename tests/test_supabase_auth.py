"""Supabase Auth contract tests using simulated upstream responses."""
import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
import app as backend


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(backend.app)
        self.limiter = patch('app.throttle_session_validation')
        self.limiter.start()

    def tearDown(self):
        self.limiter.stop()
        self.client.close()

    def test_logout_is_local_and_passes_user_token(self):
        with patch('app.httpx.post', return_value=httpx.Response(204)) as request:
            result = self.client.post('/api/session/logout', headers={'Authorization':'Bearer token-one'})
        self.assertEqual(result.status_code, 200)
        self.assertTrue(request.call_args.args[0].endswith('/auth/v1/logout?scope=local'))
        self.assertEqual(request.call_args.kwargs['headers']['Authorization'], 'Bearer token-one')
        self.assertNotIn('token-one', result.text)

    def test_logout_errors_fail_closed_and_missing_bearer(self):
        self.assertEqual(self.client.post('/api/session/logout').status_code, 401)
        for status, expected in ((401, 401), (403, 401), (429, 503), (500, 503), (302, 503)):
            with self.subTest(status=status), patch('app.httpx.post', return_value=httpx.Response(status)):
                self.assertEqual(self.client.post('/api/session/logout', headers={'Authorization':'Bearer x'}).status_code, expected)
        with patch('app.httpx.post', side_effect=httpx.ConnectError('offline')):
            self.assertEqual(self.client.post('/api/session/logout', headers={'Authorization':'Bearer x'}).status_code, 503)

    def test_auth_outage_is_not_reported_as_invalid_login(self):
        body = {'email':'demo@example.com','password':'password123'}
        with patch('app.throttle'), patch('app.httpx.post', return_value=httpx.Response(503,json={'error':'sensitive'})):
            response = self.client.post('/api/auth/login', json=body)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('sensitive', response.text)

    def test_supabase_user_status_classification(self):
        for upstream, expected in ((401,401),(403,401),(429,503),(500,503)):
            with self.subTest(upstream=upstream), patch('app.httpx.get', return_value=httpx.Response(upstream)):
                self.assertEqual(self.client.get('/api/state', headers={'Authorization':'Bearer x'}).status_code, expected)


if __name__ == '__main__':
    unittest.main()
