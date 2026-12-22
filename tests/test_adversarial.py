"""Focused application-layer checks; not a substitute for a deployed penetration test."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
import app


class AdversarialTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app.app)

    def tearDown(self):
        app.app.dependency_overrides.clear()
        self.client.close()

    def test_validation_does_not_echo_password_or_unknown_fields(self):
        secret = 'private-secret'
        for body in ({'email':'a','password':'short'}, {'email':'person@example.test','password':secret,'extra':secret}):
            response = self.client.post('/api/auth/login', json=body)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn(secret, response.text)
            self.assertNotIn('short', response.text)

    def test_unauthorized_protected_calls_have_no_data(self):
        for method, path in [('GET','/api/state'), ('GET','/api/billing'), ('POST','/api/replay'), ('POST','/api/session/logout')]:
            response = self.client.request(method, path, json={'action':'step'} if path.endswith('replay') else None)
            self.assertEqual(response.status_code, 401, path)

    def test_every_registered_private_api_route_requires_authentication(self):
        # Enumerate routes so newly added endpoints cannot silently omit auth.
        for route in app.app.routes:
            path = getattr(route, 'path', '')
            if not path.startswith('/api/') or path.startswith('/api/auth/') or path == '/api/market/metadata':
                continue
            for method in sorted(getattr(route, 'methods', [])):
                resolved = path.replace('{environment}', 'demo').replace('{request_id}', '123e4567-e89b-42d3-a456-426614174000')
                self.assertNotIn('{', resolved, f'Add a safe test value for {path}')
                with self.subTest(method=method, path=resolved):
                    response = self.client.request(method, resolved, json={} if method in ('POST','PUT','PATCH') else None)
                    self.assertEqual(response.status_code, 401)

    def test_extra_owner_does_not_override_authenticated_user(self):
        app.app.dependency_overrides[app.current_user] = lambda: 'owner-a'
        with patch('app.session_action') as action:
            result = self.client.post('/api/replay', json={'action':'step','owner_id':'owner-b'})
        self.assertEqual(result.status_code, 422)
        action.assert_not_called()

    def test_private_files_and_openapi_are_not_exposed(self):
        for path in ('/.env','/app.py','/openapi.json','/docs','/migrations/001_bot_schema.sql','/%2e%2e/app.py'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_security_headers(self):
        r = self.client.get('/')
        self.assertEqual(r.headers['cache-control'], 'no-store')
        self.assertEqual(r.headers['x-frame-options'], 'DENY')
        self.assertIn("frame-ancestors 'none'", r.headers['content-security-policy'])


if __name__ == '__main__':
    unittest.main()

class BodyLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_chunked_body_limit_and_early_reject(self):
        import httpx
        async def chunks():
            for _ in range(5):
                yield b'x' * 4096
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            with patch('app.httpx.post') as upstream:
                response = await client.post('/api/auth/login', content=chunks(), headers={'Content-Type':'application/json'})
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.headers.get('cache-control'), 'no-store')
            upstream.assert_not_called()

    async def test_conflicting_transfer_framing_is_rejected(self):
        import httpx
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            with patch('app.httpx.post') as upstream:
                response=await client.post('/api/auth/login', content=b'{}', headers={'Content-Length':'2','Transfer-Encoding':'chunked'})
            self.assertEqual(response.status_code,400)
            upstream.assert_not_called()
            response=await client.request('GET','/api/market/metadata',content=b'{}',headers={'Content-Length':'2','Transfer-Encoding':'chunked'})
            self.assertEqual(response.status_code,400)

    async def test_forged_content_length_is_not_trusted(self):
        import httpx
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            response = await client.post('/api/auth/login', content=b'x'*20000, headers={'Content-Length':'1'})
            self.assertEqual(response.status_code, 413)
            response = await client.post('/api/auth/login', content=b'{}', headers={'Content-Length':'1'})
            self.assertEqual(response.status_code, 400)
            response = await client.post('/api/auth/login', content=b'{}', headers={'Content-Length':'20000'})
            self.assertEqual(response.status_code, 413)
