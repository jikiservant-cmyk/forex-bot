"""Experimental read-only Exness diagnostics; no order submission.

Demo and live accounts must use distinct explicit entry points and credentials.
"""
import base64
import hashlib
import json
import re
import time
from urllib.parse import urlsplit, urlencode
from datetime import datetime, timedelta, timezone

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class ExnessError(Exception):
    """Safe-to-display error without upstream data or credentials."""


def trusted_origin(value):
    if not isinstance(value, str) or not value or len(value) > 255:
        raise ExnessError('Invalid Exness host')
    try:
        u = urlsplit(value)
        host = (u.hostname or '').lower()
        if (u.scheme != 'https' or not host or u.username or u.password or u.port not in (None, 443)
                or u.path not in ('', '/') or u.query or u.fragment
                or not any(host == suffix or host.endswith('.' + suffix) for suffix in ('exness.com', 'exness-api.com'))):
            raise ExnessError('Untrusted Exness host')
    except ValueError:
        raise ExnessError('Invalid Exness host') from None
    return 'https://' + host


def load_private_key(value):
    try:
        if value.startswith('-----BEGIN '):
            key = serialization.load_pem_private_key(value.encode(), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError
            return key
        # Exness generated keys are 64-byte seed || public key in hex.
        if not re.fullmatch(r'[0-9a-fA-F]{128}', value):
            raise ValueError
        raw = bytes.fromhex(value)
        key = Ed25519PrivateKey.from_private_bytes(raw[:32])
        public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        if public != raw[32:]:
            raise ValueError
        return key
    except (ValueError, TypeError):
        raise ExnessError('Invalid Ed25519 private key') from None


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def headers(api_key, private_key, path, now_ms=None):
    timestamp = int(time.time() * 1000) if now_ms is None else now_ms
    payload = {'api_key': api_key, 'idempotency_key': '', 'timestamp': timestamp,
               'sign_version': 1, 'method': 'GET', 'path': path,
               'body_hash': b64(hashlib.sha256(b'').digest())}
    raw = json.dumps(payload, separators=(',', ':'), ensure_ascii=True).encode()
    return {'EXN-API-KEY': api_key, 'EXN-IDEMPOTENCY-KEY': '', 'EXN-TIMESTAMP': str(timestamp),
            'EXN-SIGN-VERSION': '1', 'EXN-DATA': b64(raw), 'EXN-SIGN': b64(private_key.sign(raw)),
            'User-Agent': 'PipLab-demo-diagnostic/0.1'}


def _read_demo(gateway, account_id, api_key, private_key, transport, include_deals, expected_demo=True):
    gateway = trusted_origin(gateway)
    if not isinstance(account_id, str) or not re.fullmatch(r'[0-9]{1,20}', account_id) or int(account_id) > 2**64 - 1:
        raise ExnessError('Invalid account ID')
    if not isinstance(api_key, str) or not 1 <= len(api_key) <= 256 or not re.fullmatch(r'[A-Za-z0-9_-]+', api_key):
        raise ExnessError('Invalid API key identifier')
    key = load_private_key(private_key)
    try:
        with httpx.Client(timeout=10, follow_redirects=False, transport=transport, trust_env=False) as client:
            def get(origin, path):
                # Cap the untrusted response before parsing; never log the body.
                with client.stream('GET', origin + path, headers=headers(api_key, key, path)) as response:
                    if response.status_code != 200:
                        raise ExnessError(f'Exness request failed (HTTP {response.status_code})')
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > 1024 * 1024:
                            raise ExnessError('Exness response too large')
                    data = json.loads(content)
                if not isinstance(data, dict):
                    raise ExnessError('Invalid Exness response')
                return data
            discovery = get(gateway, '/v1/trading/access-point?account_id=' + account_id)
            if discovery.get('account_id') != account_id:
                raise ExnessError('Discovery account mismatch')
            access_point = trusted_origin(discovery.get('access_point'))
            result = get(access_point, '/v1/configuration/accounts/' + account_id + '/account')
            if result.get('account_id') != account_id:
                raise ExnessError('Account mismatch')
            if result.get('is_demo') is not expected_demo:
                raise ExnessError('Account environment mismatch; stopped')
            if not include_deals:
                return {'status': 'demo_verified' if expected_demo else 'live_verified', 'trading_enabled': False}
            limits = get(access_point, '/v1/configuration/accounts/' + account_id + '/limits')
            try:
                methods = limits['limits']['rest']['methods']
                if not isinstance(methods, list) or any(not isinstance(item, dict) for item in methods):
                    raise ValueError
                matches = [item for item in methods if item.get('api_operation_id') == 'getDealsHistory']
                if len(matches) != 1:
                    raise ValueError
                constraints = matches[0]['limits']
                age, window = constraints['history_age_days'], constraints['history_range_days']
                if type(age) not in (int, float) or type(window) not in (int, float) or not 0 < age <= 100000 or not 0 < window <= 100000:
                    raise ValueError
                seconds = min(3600, int(age * 86400 / 2), int(window * 86400 / 2))
                if seconds < 1:
                    raise ValueError
            except (KeyError, TypeError, ValueError, OverflowError):
                raise ExnessError('Exness history limits unavailable') from None
            end = datetime.now(timezone.utc).replace(microsecond=0)
            begin = end - timedelta(seconds=seconds)
            utc = lambda dt: dt.strftime('%Y-%m-%dT%H:%M:%SZ')
            query = urlencode({'from': utc(begin), 'to': utc(end), 'limit': '25'})
            data = get(access_point, '/v1/history/accounts/' + account_id + '/deals?' + query)
            records = data.get('items')
            if not isinstance(records, list) or len(records) > 25:
                raise ExnessError('Invalid Exness history response')
            items = []
            for record in records:
                if not isinstance(record, dict) or not isinstance(record.get('deal'), dict):
                    raise ExnessError('Invalid Exness history response')
                deal = record['deal']
                if not isinstance(record.get('event_time'), str) or not isinstance(deal.get('type'), str):
                    raise ExnessError('Invalid Exness history response')
                row = {'event_time': record['event_time'], 'type': deal['type']}
                for name in ('instrument', 'direction', 'volume', 'price'):
                    value = deal.get(name)
                    if value is not None:
                        if not isinstance(value, str) or len(value) > 80:
                            raise ExnessError('Invalid Exness history response')
                        row[name] = value
                if len(row['event_time']) > 80 or len(row['type']) > 80:
                    raise ExnessError('Invalid Exness history response')
                items.append(row)
            has_more = data.get('has_more', False)
            next_cursor = data.get('next_cursor')
            if not isinstance(has_more, bool) or (next_cursor is not None and (not isinstance(next_cursor, str) or len(next_cursor) > 4096)):
                raise ExnessError('Invalid Exness history response')
            return {'source': 'exness_demo' if expected_demo else 'exness_live', 'range_from': utc(begin), 'range_to': utc(end),
                    'items': items, 'has_more': has_more or bool(next_cursor)}
    except ExnessError:
        raise
    except (httpx.HTTPError, ValueError, TypeError):
        raise ExnessError('Exness connection failed or returned invalid data') from None


def check_demo(gateway, account_id, api_key, private_key, transport=None):
    """Verify a demo account without returning account data."""
    return _read_demo(gateway, account_id, api_key, private_key, transport, False)


def read_demo_deals(gateway, account_id, api_key, private_key, transport=None):
    """Read a bounded first page after demo verification and provider limit discovery."""
    return _read_demo(gateway, account_id, api_key, private_key, transport, True)


def check_live_read_only(gateway, account_id, api_key, private_key, transport=None):
    """Verify real account identity; never sends orders."""
    return _read_demo(gateway, account_id, api_key, private_key, transport, False, expected_demo=False)


def read_live_deals(gateway, account_id, api_key, private_key, transport=None):
    """Return bounded recent real-account activity; never sends orders."""
    return _read_demo(gateway, account_id, api_key, private_key, transport, True, expected_demo=False)
