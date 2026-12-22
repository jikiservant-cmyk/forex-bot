"""Bounded, read-only, per-page Exness history for one preconfigured owner.

No storage, automatic pagination, order execution or replay integration.
"""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
import httpx
from brokers.exness_demo import ExnessError, trusted_origin
from brokers.exness_demo_trading import DemoTradingClient, _uint64

PAGE_SIZE = 50


def parse_utc(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', value):
        raise ExnessError('Invalid UTC timestamp')
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        raise ExnessError('Invalid UTC timestamp') from None


def _utc(value):
    return value.strftime('%Y-%m-%dT%H:%M:%SZ')


def read_deals_page(gateway, account_id, api_key, private_key, *, expected_demo, start=None, end=None, cursor=None, transport=None, now=None):
    if type(expected_demo) is not bool:
        raise ExnessError('Invalid environment')
    if cursor is not None:
        if start is not None or end is not None or not isinstance(cursor, str) or not 1 <= len(cursor) <= 2048 or any(not 32 <= ord(c) <= 126 for c in cursor):
            raise ExnessError('Invalid cursor')
    else:
        start_time, end_time = parse_utc(start), parse_utc(end)
        now = datetime.now(timezone.utc) if now is None else now
        if now.tzinfo is None or start_time >= end_time or start_time >= now or end_time > now:
            raise ExnessError('Invalid time range')
    reader = DemoTradingClient(gateway, account_id, api_key, private_key, transport=transport)
    with httpx.Client(timeout=10, follow_redirects=False, trust_env=False, transport=transport) as client:
        get = reader._get
        discovery = get(client, reader.gateway, '/v1/trading/access-point?account_id=' + account_id)
        if discovery.get('account_id') != account_id:
            raise ExnessError('Discovery account mismatch')
        access = trusted_origin(discovery.get('access_point'))
        account = get(client, access, '/v1/configuration/accounts/' + account_id + '/account')
        if account.get('account_id') != account_id or account.get('is_demo') is not expected_demo:
            raise ExnessError('Account environment mismatch')
        if cursor is None:
            limits = get(client, access, '/v1/configuration/accounts/' + account_id + '/limits')
            try:
                methods = limits['limits']['rest']['methods']
                if not isinstance(methods, list) or any(not isinstance(m, dict) for m in methods):
                    raise ValueError
                matches = [m for m in methods if m.get('api_operation_id') == 'getDealsHistory']
                if len(matches) != 1:
                    raise ValueError
                values = matches[0]['limits']
                age, window = values['history_age_days'], values['history_range_days']
                if type(age) is not int or type(window) is not int or not 1 <= age <= 100000 or not 1 <= window <= 100000:
                    raise ValueError
                if now - start_time > timedelta(days=age) or end_time - start_time > timedelta(days=window):
                    raise ValueError
            except (KeyError, TypeError, ValueError, OverflowError):
                raise ExnessError('History range exceeds available provider limits or limits unavailable') from None
            query = urlencode({'from': _utc(start_time), 'to': _utc(end_time), 'limit': str(PAGE_SIZE)})
        else:
            # The cursor encodes the provider's original range. Never combine
            # it with range filters; the provider validates its own cursor.
            query = urlencode({'cursor': cursor, 'limit': str(PAGE_SIZE)})
        data = get(client, access, '/v1/history/accounts/' + account_id + '/deals?' + query)
        records = data.get('items')
        if not isinstance(records, list) or len(records) > PAGE_SIZE:
            raise ExnessError('Invalid history response')
        items = []
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get('deal'), dict):
                raise ExnessError('Invalid history response')
            deal = record['deal']
            if not isinstance(record.get('event_time'), str) or len(record['event_time']) > 80 or not _uint64(deal.get('deal_id')):
                raise ExnessError('Invalid history response')
            if not isinstance(deal.get('type'), str) or not 1 <= len(deal['type']) <= 80:
                raise ExnessError('Invalid history response')
            row = {'event_time': record['event_time'], 'deal_id': deal['deal_id'], 'type': deal['type']}
            for field in ('order_id', 'position_id'):
                value = deal.get(field)
                if value is not None:
                    if not _uint64(value):
                        raise ExnessError('Invalid history response')
                    row[field] = value
            for field in ('instrument', 'direction', 'volume', 'price', 'commission', 'swap'):
                value = deal.get(field)
                if value is not None:
                    if not isinstance(value, str) or len(value) > 80:
                        raise ExnessError('Invalid history response')
                    row[field] = value
            profit = deal.get('profit')
            if profit is not None:
                if not isinstance(profit, dict) or not all(isinstance(profit.get(k), str) and len(profit[k]) <= 80 for k in ('amount', 'currency')):
                    raise ExnessError('Invalid history response')
                row['profit'] = {'amount': profit['amount'], 'currency': profit['currency']}
            items.append(row)
        next_cursor = data.get('next_cursor')
        has_more = data.get('has_more', bool(next_cursor))
        if type(has_more) is not bool or (next_cursor is not None and (not isinstance(next_cursor, str) or not 1 <= len(next_cursor) <= 2048 or any(not 32 <= ord(c) <= 126 for c in next_cursor))) or (has_more and not next_cursor) or (not has_more and next_cursor is not None) or (cursor is not None and next_cursor == cursor):
            raise ExnessError('Invalid history pagination')
        return {'source': 'exness_demo' if expected_demo else 'exness_live', 'items': items,
                'has_more': has_more, 'next_cursor': next_cursor,
                'page_size': PAGE_SIZE, 'complete_history': False}
