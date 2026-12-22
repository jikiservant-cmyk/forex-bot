import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import redis
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app
from redis_services import PUBLIC_METADATA, digest, make_client, public_metadata, throttle, throttle_exness_check, throttle_session_validation, validate_redis_url, validate_isolation


class RedisConfigTests(unittest.TestCase):
    def test_invalid_url_is_rejected(self):
        for url in ('', 'https://example.com', 'redis://'):
            with self.assertRaises(ValueError):
                make_client(url)

    def test_production_requires_tls_password_and_no_query_overrides(self):
        for url in ('redis://:secret@example.com:6379/0', 'rediss://example.com/0',
                    'rediss://:secret@example.com/0?ssl_cert_reqs=none',
                    'rediss://:secret@example.com/0?ssl_check_hostname=false',
                    'rediss://:secret@example.com:99999/0'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_redis_url(url, production=True)
        validate_redis_url('rediss://user:secret@example.com:6379/0', production=True)

    def test_cache_separate_endpoint_required(self):
        with self.assertRaises(ValueError):
            validate_isolation('redis://localhost:6379/0', 'redis://localhost:6379/1')
        validate_isolation('redis://localhost:6379/0', 'redis://localhost:6380/0')

    def test_malformed_counter_fails_closed(self):
        for response in ((1, -1), (0, 5), ('garbage', 5), (1, 301)):
            with self.subTest(response=response), self.assertRaises(HTTPException) as error:
                throttle(unittest.mock.Mock(eval=unittest.mock.Mock(return_value=response)), 's'*32, 'ip', 'email')
            self.assertEqual(error.exception.status_code, 503)

    def test_missing_limiter_fails_closed(self):
        with self.assertRaises(HTTPException) as error:
            throttle(None, 's' * 32, '127.0.0.1', 'a@example.com')
        self.assertEqual(error.exception.status_code, 503)

    def test_cache_falls_back_during_outage(self):
        client = redis.Redis(unix_socket_path='/tmp/nonexistent-piplab-redis.sock', socket_connect_timeout=.1)
        self.assertEqual(public_metadata(client), PUBLIC_METADATA)


@unittest.skipUnless(os.getenv('REDIS_TEST_SOCKET'), 'Set REDIS_TEST_SOCKET to an isolated Redis test server')
class RealRedisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.redis = redis.Redis(unix_socket_path=os.environ['REDIS_TEST_SOCKET'], decode_responses=True)
        cls.redis.ping()
        cls.secret = 'test-only-secret-' * 4
        cls.old_client, cls.old_cache, cls.old_secret = app.redis_client, app.cache_redis_client, app.RATE_LIMIT_SECRET
        app.redis_client, app.cache_redis_client, app.RATE_LIMIT_SECRET = cls.redis, cls.redis, cls.secret
        cls.client = TestClient(app.app)

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        app.redis_client, app.cache_redis_client, app.RATE_LIMIT_SECRET = cls.old_client, cls.old_cache, cls.old_secret
        cls.redis.close()

    def setUp(self):
        keys = list(self.redis.scan_iter('piplab:v1:*'))
        if keys:
            self.redis.delete(*keys)

    def test_real_atomic_limit_under_concurrency(self):
        def attempt(i):
            try:
                throttle(self.redis, self.secret, '192.0.2.11', f'user{i}@example.test')
                return 200
            except HTTPException as e:
                return e.status_code
        with ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(attempt, range(40)))
        self.assertEqual(results.count(200), 20)
        self.assertEqual(results.count(429), 20)
        key = 'piplab:v1:auth:ip:' + digest(self.secret, '192.0.2.11')
        self.assertGreater(self.redis.ttl(key), 0)
        self.assertLessEqual(self.redis.ttl(key), 300)
        self.assertFalse(any('user' in key or '192.0.2.11' in key for key in self.redis.scan_iter('piplab:v1:*')))

    def test_missing_ttl_is_repaired(self):
        key = 'piplab:v1:auth:ip:' + digest(self.secret, '192.0.2.22')
        self.redis.set(key, '2')
        throttle(self.redis, self.secret, '192.0.2.22', 'some@example.test')
        self.assertGreater(self.redis.ttl(key), 0)
        self.assertLessEqual(self.redis.ttl(key), 300)

    def test_session_checks_are_limited_before_auth_and_logout_upstream(self):
        from fastapi import HTTPException
        key='piplab:v1:session:ip:'+digest(self.secret,'testclient')
        self.redis.set(key,'599',ex=60)
        with patch('app.authenticated_user',return_value='user-a') as auth:
            self.assertEqual(self.client.get('/api/state',headers={'Authorization':'Bearer token'}).status_code,200)
            blocked=self.client.get('/api/state',headers={'Authorization':'Bearer token'})
            self.assertEqual(blocked.status_code,429);self.assertIn('retry-after',blocked.headers)
            self.assertEqual(auth.call_count,1)
        with patch('app.httpx.post') as logout:
            self.assertEqual(self.client.post('/api/session/logout',headers={'Authorization':'Bearer token'}).status_code,429)
            logout.assert_not_called()
        self.assertFalse(any('testclient' in k for k in self.redis.scan_iter('piplab:v1:*')))
        with self.assertRaises(HTTPException) as error:throttle_session_validation(None,self.secret,'ip')
        self.assertEqual(error.exception.status_code,503)

    def test_session_checks_fail_closed_on_corrupt_counter(self):
        key='piplab:v1:session:ip:'+digest(self.secret,'testclient')
        self.redis.lpush(key,'bad')
        with patch('app.authenticated_user') as auth:
            self.assertEqual(self.client.get('/api/state',headers={'Authorization':'Bearer token'}).status_code,503)
            auth.assert_not_called()

    def test_exness_diagnostic_rate_limit(self):
        for _ in range(3):
            throttle_exness_check(self.redis, self.secret, 'owner-one')
        with self.assertRaises(HTTPException) as error:
            throttle_exness_check(self.redis, self.secret, 'owner-one')
        self.assertEqual(error.exception.status_code, 429)
        throttle_exness_check(self.redis, self.secret, 'owner-two')
        with self.assertRaises(HTTPException) as error:
            throttle_exness_check(None, self.secret, 'owner-one')
        self.assertEqual(error.exception.status_code, 503)

    def test_account_limit_normalizes_email_across_addresses(self):
        for i in range(10):
            throttle(self.redis, self.secret, f'192.0.2.{i}', 'User@Example.test')
        with self.assertRaises(HTTPException) as error:
            throttle(self.redis, self.secret, '192.0.2.99', ' user@example.test ')
        self.assertEqual(error.exception.status_code, 429)
        self.assertGreater(int(error.exception.headers['Retry-After']), 0)

    def test_api_limits_login_and_signup_before_upstream(self):
        fake_response = unittest.mock.Mock(status_code=400)
        fake_response.json.return_value = {}
        with patch('app.httpx.post', return_value=fake_response) as upstream:
            for i in range(10):
                response = self.client.post('/api/auth/login' if i % 2 else '/api/auth/signup',
                                            json={'email':'user@example.test', 'password':'long-password'},
                                            headers={'X-Forwarded-For': f'192.0.2.{i}'})
                self.assertIn(response.status_code, (400, 401))
            blocked = self.client.post('/api/auth/login', json={'email':'user@example.test', 'password':'long-password'})
            self.assertEqual(blocked.status_code, 429)
            self.assertIn('retry-after', blocked.headers)
            self.assertEqual(upstream.call_count, 10)

    def test_cache_validates_contents_and_expires(self):
        key = 'piplab:v1:public:market_metadata'
        self.redis.set(key, '{"mode":"live"}')
        self.assertEqual(public_metadata(self.redis), PUBLIC_METADATA)
        self.assertEqual(self.client.get('/api/market/metadata').json(), PUBLIC_METADATA)
        self.assertGreater(self.redis.ttl(key), 0)
        self.assertLessEqual(self.redis.ttl(key), 300)

    def test_wrong_type_limiter_key_fails_closed(self):
        key = 'piplab:v1:auth:ip:' + digest(self.secret, '192.0.2.44')
        self.redis.lpush(key, 'wrong-type')
        with self.assertRaises(HTTPException) as error:
            throttle(self.redis, self.secret, '192.0.2.44', 'a@example.test')
        self.assertEqual(error.exception.status_code, 503)

    def test_cache_outage_does_not_use_limiter_instance(self):
        bad = redis.Redis(unix_socket_path='/tmp/nonexistent-piplab-redis.sock', socket_connect_timeout=.1)
        with patch.object(app, 'cache_redis_client', bad):
            self.assertEqual(self.client.get('/api/market/metadata').json(), PUBLIC_METADATA)
        self.assertIsNone(self.redis.get('piplab:v1:public:market_metadata'))

    def test_redis_failure_prevents_auth_upstream(self):
        bad_client = redis.Redis(unix_socket_path='/tmp/nonexistent-piplab-redis.sock')
        with patch.object(app, 'redis_client', bad_client), patch('app.httpx.post') as upstream:
            r = self.client.post('/api/auth/login', json={'email':'a@example.test', 'password':'password1'})
            self.assertEqual(r.status_code, 503)
            upstream.assert_not_called()
