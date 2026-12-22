import base64
import json
import unittest

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from brokers.exness_demo import ExnessError, check_demo, trusted_origin


def decode(value):
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


class ExnessDemoTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()).decode()
        self.calls = []

    def run_check(self, handler, **overrides):
        args = dict(gateway='https://gateway.exness.com', account_id='123', api_key='test-key', private_key=self.pem)
        args.update(overrides)
        return check_demo(**args, transport=httpx.MockTransport(handler))

    def handler(self, request):
        self.calls.append(request)
        self.assertEqual(request.method, 'GET')
        signed = decode(request.headers['EXN-DATA'])
        self.key.public_key().verify(decode(request.headers['EXN-SIGN']), signed)
        data = json.loads(signed)
        self.assertEqual(data['path'], request.url.raw_path.decode())
        self.assertEqual(data['body_hash'], '47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU')
        self.assertEqual(request.headers['EXN-IDEMPOTENCY-KEY'], '')
        if request.url.path == '/v1/trading/access-point':
            return httpx.Response(200, json={'account_id': '123', 'access_point': 'https://ap.exness.com'})
        return httpx.Response(200, json={'account_id': '123', 'is_demo': True, 'balance': '999', 'private': 'not-returned'})

    def test_full_two_request_flow_and_signature(self):
        result = self.run_check(self.handler)
        self.assertEqual(result, {'status': 'demo_verified', 'trading_enabled': False})
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1].url.host, 'ap.exness.com')

    def test_live_missing_and_non_boolean_demo_fail(self):
        for demo in (False, None, 'true', 1):
            def handler(req):
                if 'access-point' in req.url.path:
                    return httpx.Response(200, json={'account_id': '123', 'access_point': 'https://ap.exness.com'})
                return httpx.Response(200, json={'account_id': '123', 'is_demo': demo})
            with self.subTest(demo=demo), self.assertRaises(ExnessError):
                self.run_check(handler)

    def test_host_and_response_attacks_rejected(self):
        for host in ('http://exness.com', 'https://evil-exness.com', 'https://exness.com.evil.test', 'https://user@exness.com', 'https://exness.com:444', 'https://exness.com/x'):
            with self.subTest(host=host), self.assertRaises(ExnessError):
                trusted_origin(host)
        for body in ({'account_id':'999','access_point':'https://ap.exness.com'}, {'account_id':'123','access_point':'https://evil.test'}):
            with self.assertRaises(ExnessError):
                self.run_check(lambda req: httpx.Response(200, json=body))

    def test_redirect_and_errors_are_not_followed_or_leaked(self):
        for response in (httpx.Response(302, headers={'location':'https://evil.test'}), httpx.Response(401, text='secret upstream detail')):
            with self.assertRaises(ExnessError) as caught:
                self.run_check(lambda req: response)
            self.assertNotIn('secret', str(caught.exception))

    def test_input_validation_before_request(self):
        for overrides in ({'account_id':'../1'}, {'account_id':'18446744073709551616'}, {'private_key':'bad'}, {'api_key':'x\ny'}):
            with self.subTest(overrides=overrides), self.assertRaises(ExnessError):
                self.run_check(lambda req: self.fail('request sent'), **overrides)

    def test_generated_hex_key(self):
        raw = self.key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        raw += self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.run_check(self.handler, private_key=raw.hex())
        with self.assertRaises(ExnessError):
            self.run_check(self.handler, private_key=(raw[:32] + b'\x00'*32).hex())


if __name__ == '__main__':
    unittest.main()
