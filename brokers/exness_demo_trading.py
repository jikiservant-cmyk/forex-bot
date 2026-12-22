"""Experimental Exness demo trading adapter used by the single-operator demo workflow.

Callers MUST durably record each unique client request ID and payload before
calling and reconcile ambiguous outcomes. Never retry an unknown outcome with
a new ID. An ACK is not a fill. This module has only been tested with mocks.
"""
import hashlib
import json
import re
import time
import math
from datetime import datetime, timezone
from urllib.parse import urlencode
from decimal import Decimal, InvalidOperation

import httpx
from brokers.exness_demo import ExnessError, b64, load_private_key, trusted_origin, headers


class UnknownOutcome(ExnessError):
    """A submission may have reached the broker; reconcile before resubmission."""


def _uint64(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[0-9]{1,20}', value)) and int(value) <= 2**64 - 1


def _decimal(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,10})?', value):
        raise ExnessError('Invalid positive decimal')
    try:
        if Decimal(value) <= 0:
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ExnessError('Invalid positive decimal') from None
    return value


def validate_protection(side, stop_loss, take_profit, entry_price=None):
    """Reject internally inverted protection; not a live price guarantee."""
    stop = Decimal(_decimal(stop_loss))
    target = Decimal(_decimal(take_profit))
    price = Decimal(_decimal(entry_price)) if entry_price is not None else None
    if side == 'buy':
        valid = stop < target and (price is None or stop < price < target)
    elif side == 'sell':
        valid = target < stop and (price is None or target < price < stop)
    else:
        valid = False
    if not valid:
        raise ExnessError('Invalid protection price ordering')


def _mutation_headers(api_key, key, method, path, body, request_id):
    timestamp = int(time.time() * 1000)
    payload = {'api_key': api_key, 'idempotency_key': request_id, 'timestamp': timestamp,
               'sign_version': 1, 'method': method, 'path': path,
               'body_hash': b64(hashlib.sha256(body).digest())}
    signed = json.dumps(payload, separators=(',', ':'), ensure_ascii=True).encode()
    return {'EXN-API-KEY': api_key, 'EXN-IDEMPOTENCY-KEY': request_id,
            'EXN-TIMESTAMP': str(timestamp), 'EXN-SIGN-VERSION': '1',
            'EXN-DATA': b64(signed), 'EXN-SIGN': b64(key.sign(signed)),
            'Content-Type': 'application/json', 'User-Agent': 'PipLab-demo-trading/0.1'}


class DemoTradingClient:
    """One configured account; every call re-discovers and confirms demo mode."""
    def __init__(self, gateway, account_id, api_key, private_key, transport=None):
        self.gateway = trusted_origin(gateway)
        if not _uint64(account_id) or not isinstance(api_key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', api_key):
            raise ExnessError('Invalid account credentials')
        self.account_id, self.api_key, self.key = account_id, api_key, load_private_key(private_key)
        self.transport = transport

    def _get(self, client, origin, path):
        try:
            with client.stream('GET', origin + path, headers=headers(self.api_key, self.key, path)) as response:
                if response.status_code != 200:
                    raise ExnessError('Exness read request failed')
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 1024 * 1024:
                        raise ExnessError('Exness response too large')
                obj = json.loads(data)
                if not isinstance(obj, dict):
                    raise ValueError
                return obj
        except (httpx.HTTPError, ValueError, TypeError):
            raise ExnessError('Exness read request failed') from None

    def _demo_access(self, client):
        account = self.account_id
        discovery = self._get(client, self.gateway, '/v1/trading/access-point?account_id=' + account)
        if discovery.get('account_id') != account:
            raise ExnessError('Discovery account mismatch')
        access = trusted_origin(discovery.get('access_point'))
        details = self._get(client, access, '/v1/configuration/accounts/' + account + '/account')
        if details.get('account_id') != account or details.get('is_demo') is not True:
            raise ExnessError('Account is not confirmed as demo')
        return access

    def _validate_conditions(self, client, access, instrument, volume, prices, order_type):
        path = '/v1/configuration/accounts/' + self.account_id + '/instruments/' + instrument + '/conditions'
        condition = self._get(client, access, path)
        try:
            if (condition['instrument'] != instrument or condition['trade_mode'] != 'enabled'
                    or not isinstance(condition['order_types'], list) or order_type not in condition['order_types']):
                raise ValueError
            digits = condition['point_digits']
            if type(digits) is not int or not 0 <= digits <= 10:
                raise ValueError
            low, high, step = (Decimal(_decimal(condition[k])) for k in ('volume_min', 'volume_max', 'volume_step'))
            requested = Decimal(volume)
            if low > high or requested < low or requested > high or (requested - low) % step != 0:
                raise ValueError
            if any(len(value.partition('.')[2]) > digits for value in prices):
                raise ValueError
        except (KeyError, ValueError, TypeError, InvalidOperation):
            raise ExnessError('Instrument conditions do not permit this order') from None

    def open_market(self, *, request_id, instrument, side, volume, stop_loss_price, take_profit_price):
        """Submit once; return ACK operation ID, not a confirmed trade.

        The caller is responsible for durable idempotency, provider-specific
        instrument conditions/rates, risk controls, and reconciliation.
        """
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', request_id):
            raise ExnessError('Invalid client request ID')
        if not isinstance(instrument, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,11}', instrument) or side not in ('buy', 'sell'):
            raise ExnessError('Invalid instrument or side')
        validate_protection(side, stop_loss_price, take_profit_price)
        payload = {'instrument': instrument, 'side': side, 'volume': _decimal(volume),
                   'stop_loss_price': _decimal(stop_loss_price), 'take_profit_price': _decimal(take_profit_price)}
        body = json.dumps(payload, separators=(',', ':'), ensure_ascii=True).encode()
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            self._validate_conditions(client, access, instrument, volume, (stop_loss_price, take_profit_price), 'market')
            path = '/v1/trading/accounts/' + self.account_id + '/positions'
            return self._mutate(client, access, 'POST', path, body, request_id)

    def place_pending(self, *, request_id, instrument, side, order_type, volume, price, stop_loss_price, take_profit_price):
        """Submit one demo limit or stop order. ACK is not confirmation."""
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', request_id):
            raise ExnessError('Invalid client request ID')
        if not isinstance(instrument, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,11}', instrument) or side not in ('buy', 'sell') or order_type not in ('limit', 'stop'):
            raise ExnessError('Invalid instrument, side or order type')
        validate_protection(side, stop_loss_price, take_profit_price, price)
        payload = {'instrument':instrument, 'side':side, 'type':order_type, 'volume':_decimal(volume),
                   'price':_decimal(price), 'stop_loss_price':_decimal(stop_loss_price), 'take_profit_price':_decimal(take_profit_price)}
        body = json.dumps(payload, separators=(',', ':'), ensure_ascii=True).encode()
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            self._validate_conditions(client, access, instrument, volume, (price, stop_loss_price, take_profit_price), order_type)
            path = '/v1/trading/accounts/' + self.account_id + '/orders'
            return self._mutate(client, access, 'POST', path, body, request_id)

    def cancel_order(self, *, request_id, order_id):
        """Cancel a demo pending order. ACK is not cancellation confirmation."""
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', request_id) or not _uint64(order_id):
            raise ExnessError('Invalid cancel request')
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            path = '/v1/trading/accounts/' + self.account_id + '/orders/' + order_id
            return self._mutate(client, access, 'DELETE', path, b'', request_id)

    def _mutate(self, client, access, method, path, body, request_id):
        try:
            with client.stream(method, access + path, content=body,
                               headers=_mutation_headers(self.api_key, self.key, method, path, body, request_id)) as response:
                # A missing/malformed ACK or transport error may still mean execution.
                if response.status_code != 202:
                    raise UnknownOutcome('Order outcome unknown; reconcile at Exness before any retry')
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 65536:
                        raise UnknownOutcome('Order outcome unknown; reconcile at Exness before any retry')
                data = json.loads(raw)
                if not isinstance(data, dict) or data.get('status') != 'accepted' or not _uint64(data.get('operation_id')):
                    raise ValueError
                echoed = data.get('client_request_id')
                if echoed is not None and echoed != request_id:
                    raise ValueError
                return {'status': 'acknowledged', 'operation_id': data['operation_id'], 'request_id': request_id}
        except UnknownOutcome:
            raise
        except (httpx.HTTPError, ValueError, TypeError):
            raise UnknownOutcome('Order outcome unknown; reconcile at Exness before any retry') from None

    def close_position(self, *, request_id, position_id):
        """Submit a full demo position close; ACK is not confirmation.

        Not wired to the journal or app. A caller must persist an intent before
        submission and reconcile unknown outcomes without duplicating it.
        """
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', request_id) or not _uint64(position_id):
            raise ExnessError('Invalid close request')
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            path = '/v1/trading/accounts/' + self.account_id + '/positions/' + position_id
            return self._mutate(client, access, 'DELETE', path, b'', request_id)

    def snapshot(self):
        """Return validated, bounded current demo positions and orders.

        A snapshot alone does not prove an unknown historical order was never
        executed: an opened position might already have closed.
        """
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            data = self._get(client, access, '/v1/trading/accounts/' + self.account_id + '/snapshot')
            result = {}
            for key, ident in (('positions', 'position_id'), ('orders', 'order_id')):
                records = data.get(key)
                if not isinstance(records, list) or len(records) > 1000:
                    raise ExnessError('Invalid trading snapshot')
                filtered = []
                for item in records:
                    if not isinstance(item, dict) or not _uint64(item.get(ident)):
                        raise ExnessError('Invalid trading snapshot')
                    row = {ident: item[ident]}
                    for field in ('instrument', 'direction', 'volume', 'state', 'order_type', 'open_price', 'price'):
                        value = item.get(field)
                        if value is not None:
                            if not isinstance(value, str) or len(value) > 80:
                                raise ExnessError('Invalid trading snapshot')
                            row[field] = value
                    filtered.append(row)
                result[key] = filtered
            if not isinstance(data.get('account_state'), dict):
                raise ExnessError('Invalid trading snapshot')
            state = {}
            for field in ('balance', 'equity', 'used_margin', 'free_margin'):
                value = data['account_state'].get(field)
                if value is not None:
                    if not isinstance(value, str) or not re.fullmatch(r'[+-]?[0-9]{1,20}(?:\.[0-9]{1,10})?', value):
                        raise ExnessError('Invalid trading snapshot')
                    state[field] = value
            result['account_state'] = state
            return result

    def recent_candles(self, instrument, timeframe):
        """Read a bounded recent demo-account bid candle sample; never place orders."""
        if not isinstance(instrument, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,11}', instrument):
            raise ExnessError('Invalid instrument')
        if timeframe not in ('M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'):
            raise ExnessError('Invalid timeframe')
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            limits = self._get(client, access, '/v1/configuration/accounts/' + self.account_id + '/limits')
            try:
                methods = limits['limits']['rest']['methods']
                if not isinstance(methods, list) or any(not isinstance(item, dict) for item in methods):
                    raise ValueError
                matches = [item for item in methods if item.get('api_operation_id') == 'getCandleHistory']
                if len(matches) != 1:
                    raise ValueError
                maximum = matches[0]['limits']['max_candles_per_request']
                if type(maximum) is not int or maximum < 1:
                    raise ValueError
                count = min(50, maximum)
            except (KeyError, ValueError, TypeError):
                raise ExnessError('Candle limit unavailable') from None
            start = datetime.now(timezone.utc).replace(microsecond=0).strftime('%Y-%m-%dT%H:%M:%SZ')
            query = urlencode({'instrument': instrument, 'timeframe': timeframe, 'price_type':'bid', 'from':start, 'count':str(-count)})
            data = self._get(client, access, '/v1/market-data/accounts/' + self.account_id + '/candles?' + query)
            candles = data.get('candles')
            if not isinstance(candles, list) or len(candles) > count:
                raise ExnessError('Invalid candle response')
            output = []
            previous = None
            for item in candles:
                if not isinstance(item, dict):
                    raise ExnessError('Invalid candle response')
                try:
                    timestamp = item['time']
                    if not isinstance(timestamp, str) or len(timestamp) > 80:
                        raise ValueError
                    parsed = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                    if parsed.tzinfo is None or (previous is not None and parsed <= previous):
                        raise ValueError
                    previous = parsed
                    row = {'time': timestamp}
                    for field in ('open', 'high', 'low', 'close', 'volume'):
                        value = item[field]
                        if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or value > 1e15:
                            raise ValueError
                        row[field] = value
                    if min(row['open'], row['high'], row['low'], row['close']) <= 0 or row['low'] > min(row['open'], row['close']) or row['high'] < max(row['open'], row['close']) or row['high'] < row['low']:
                        raise ValueError
                    output.append(row)
                except (KeyError, ValueError, TypeError, OverflowError):
                    raise ExnessError('Invalid candle response') from None
            return {'source': 'exness_demo_bid', 'instrument': instrument, 'timeframe': timeframe,
                    'requested_count': count, 'candles': output, 'may_include_incomplete': True}

    def operation_status(self, operation_id):
        """Look up one broker operation without inferring fill from ACK."""
        if not _uint64(operation_id):
            raise ExnessError('Invalid operation ID')
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=self.transport) as client:
            access = self._demo_access(client)
            data = self._get(client, access, '/v1/trading/accounts/' + self.account_id + '/operations/' + operation_id)
            if data.get('operation_id') != operation_id or data.get('status') not in ('pending', 'confirmed', 'rejected', 'failed'):
                raise ExnessError('Invalid operation status')
            result = {'operation_id': operation_id, 'status': data['status']}
            # Recovery requires broker-provided correlation; these fields are
            # optional in Exness's contract and must never be invented.
            for field in ('client_request_id', 'request_type'):
                value = data.get(field)
                if value is not None:
                    if not isinstance(value, str) or len(value) > 128:
                        raise ExnessError('Invalid operation status')
                    result[field] = value
            code = data.get('error_code')
            if type(code) is int:
                result['error_code'] = code
            return result
