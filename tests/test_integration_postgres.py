"""Integration tests with real local PostgreSQL and simulated Supabase Auth.

Install test dependencies from requirements-dev.txt. This does not contact
Supabase or Najiki, and is not a production/staging end-to-end test.
"""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

try:
    import pgserver
    import psycopg
    from fastapi.testclient import TestClient
    import app as backend
except ImportError:
    pgserver = None

USER_A = '901d0229-08b4-41d7-9f1d-000000000001'
USER_B = '901d0229-08b4-41d7-9f1d-000000000002'


@unittest.skipIf(pgserver is None, 'Install requirements-dev.txt for local PostgreSQL integration tests')
class PostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='piplab-test-pg-')
        cls.pg = pgserver.get_server(Path(cls.temp.name) / 'data', cleanup_mode='delete')
        cls.uri = cls.pg.get_uri()
        cls.original_url = backend.DATABASE_URL
        backend.DATABASE_URL = cls.uri
        with psycopg.connect(cls.uri, autocommit=True) as conn:
            conn.execute('CREATE ROLE anon; CREATE ROLE authenticated; CREATE SCHEMA auth; CREATE TABLE auth.users (id uuid PRIMARY KEY)')
            conn.execute(Path('migrations/001_bot_schema.sql').read_text())
            conn.execute('INSERT INTO auth.users(id) VALUES (%s), (%s)', (USER_A, USER_B))
        # Only the remote Auth service is mocked. PostgreSQL and all app routing,
        # transactions, serialization, tenant scoping and risk logic are real.
        cls.auth = patch('app.authenticated_user', side_effect=lambda token: {'token-a': USER_A, 'token-b': USER_B}[token])
        cls.auth.start()
        cls.session_limiter = patch('app.throttle_session_validation')
        cls.session_limiter.start()
        cls.client = TestClient(backend.app)

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.auth.stop()
        cls.session_limiter.stop()
        backend.DATABASE_URL = cls.original_url
        cls.pg.cleanup()
        cls.temp.cleanup()

    def setUp(self):
        with psycopg.connect(self.uri) as conn:
            conn.execute('TRUNCATE bot.workspaces CASCADE')

    def get(self, token):
        return self.client.get('/api/state', headers={'Authorization': f'Bearer {token}'})

    def action(self, token, action, **extra):
        return self.client.post('/api/replay', headers={'Authorization': f'Bearer {token}'}, json={'action': action, **extra})

    def test_empty_state_does_not_create_workspace_or_replay(self):
        for user in ('token-a', 'token-b'):
            self.assertEqual(self.get(user).json(), {'available': False, 'status': 'no_data', 'history': [], 'trades': []})
            self.assertEqual(self.action(user, 'step').status_code, 410)
        with psycopg.connect(self.uri) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM bot.workspaces').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT count(*) FROM bot.replays').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT count(*) FROM bot.audit_events').fetchone()[0], 0)

    def test_existing_replay_is_not_loaded_or_modified(self):
        with psycopg.connect(self.uri) as conn:
            wid = conn.execute('INSERT INTO bot.workspaces(owner_id) VALUES (%s) RETURNING id', (USER_A,)).fetchone()[0]
            conn.execute("INSERT INTO bot.replays(workspace_id, state) VALUES (%s, %s)", (wid, psycopg.types.json.Jsonb({'old': 'synthetic'})))
        self.assertEqual(self.get('token-a').json()['history'], [])
        self.assertEqual(self.action('token-a', 'reset').status_code, 410)
        with psycopg.connect(self.uri) as conn:
            self.assertEqual(conn.execute('SELECT state FROM bot.replays').fetchone()[0], {'old': 'synthetic'})

    def test_owner_injection_rejected(self):
        response = self.action('token-a', 'step', owner_id=USER_B)
        self.assertEqual(response.status_code, 422)

    def test_actual_role_cannot_query_bot_schema(self):
        with psycopg.connect(self.uri) as conn:
            conn.execute('SET ROLE authenticated')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute('SELECT * FROM bot.workspaces')

