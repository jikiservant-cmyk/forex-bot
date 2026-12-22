"""Fetch real candle history through the signed Exness REST API.

UNTESTED against real Exness: no live call has ever been made from this
codebase. Reuses the request signing and host validation from
`brokers.exness_demo`. This is a READ-ONLY market-data pull; it never places
orders. Provider quotas and history-window limits apply; failures raise
ExnessError and are never retried blindly.
"""
import json
from datetime import datetime
from urllib.parse import urlencode

import httpx

from backtest.candles import Candle
from brokers.exness_demo import ExnessError, headers, load_private_key, trusted_origin

TIMEFRAME_STEP = {'M1': 60, 'M5': 300, 'M15': 900, 'M30': 1800, 'H1': 3600, 'H4': 14400, 'D1': 86400}
MAX_PAGES = 500


class ExnessCandleSource:
    """One configured account; read-only signed market-data pulls."""

    def __init__(self, gateway, account_id, api_key, private_key, transport=None):
        self.gateway = trusted_origin(gateway)
        self.account_id = account_id
        self.api_key = api_key
        self.key = load_private_key(private_key)
        self.transport = transport

    def _get(self, client, origin, path):
        try:
            with client.stream('GET', origin + path,
                               headers=headers(self.api_key, self.key, path)) as response:
                if response.status_code != 200:
                    raise ExnessError('Exness read request failed')
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 4 * 1024 * 1024:
                        raise ExnessError('Exness response too large')
                obj = json.loads(data)
                if not isinstance(obj, dict):
                    raise ValueError
                return obj
        except (httpx.HTTPError, ValueError, TypeError):
            raise ExnessError('Exness read request failed') from None

    def fetch(self, instrument, timeframe, start, end):
        """Ascending bid candles for [start, end] via documented getCandleHistory
        paging (`from` + `count` forward). Raises instead of silently returning a
        partial span when the page cap is hit."""
        if timeframe not in TIMEFRAME_STEP:
            raise ExnessError('Invalid timeframe')
        if not isinstance(instrument, str) or not 1 <= len(instrument) <= 11:
            raise ExnessError('Invalid instrument')
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            raise ExnessError('Invalid time range')
        candles = []
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False,
                          transport=self.transport) as client:
            discovery = self._get(client, self.gateway,
                                  '/v1/trading/access-point?account_id=' + self.account_id)
            if discovery.get('account_id') != self.account_id:
                raise ExnessError('Discovery account mismatch')
            access = trusted_origin(discovery.get('access_point'))
            try:
                limits = self._get(client, access,
                                   '/v1/configuration/accounts/' + self.account_id + '/limits')
                methods = limits['limits']['rest']['methods']
                matches = [m for m in methods if isinstance(m, dict)
                           and m.get('api_operation_id') == 'getCandleHistory']
                if len(matches) != 1:
                    raise ValueError
                per_request = matches[0]['limits']['max_candles_per_request']
                if type(per_request) is not int or per_request < 1:
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise ExnessError('Candle limit unavailable') from None
            cursor = start
            for _ in range(MAX_PAGES):
                query = urlencode({'instrument': instrument, 'timeframe': timeframe,
                                   'price_type': 'bid',
                                   'from': cursor.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                   'count': str(per_request)})
                data = self._get(client, access,
                                 '/v1/market-data/accounts/' + self.account_id + '/candles?' + query)
                rows = data.get('candles')
                if not isinstance(rows, list) or len(rows) > per_request:
                    raise ExnessError('Invalid candle response')
                if not rows:
                    break
                previous = None
                for item in rows:
                    try:
                        timestamp = item['time']
                        parsed = datetime.fromisoformat(str(timestamp).replace('Z', '+00:00'))
                        if parsed.tzinfo is None or (previous is not None and parsed <= previous):
                            raise ValueError
                        previous = parsed
                        values = [float(item[f]) for f in ('open', 'high', 'low', 'close')]
                        if min(values) <= 0:
                            raise ValueError
                        if values[2] > min(values[0], values[3]) or values[1] < max(values[0], values[3]) or values[1] < values[2]:
                            raise ValueError
                    except (KeyError, TypeError, ValueError, OverflowError):
                        raise ExnessError('Invalid candle response') from None
                    candles.append(Candle(parsed, values[0], values[1], values[2], values[3]))
                last = candles[-1].time
                if last >= end:
                    break
                cursor = last
            else:
                raise ExnessError('Candle pagination exceeded the page cap')
        return [c for c in candles if start <= c.time <= end]
