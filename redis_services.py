"""Redis-backed authentication throttling and public-data cache.

Never store access tokens, passwords, identities in plaintext, or tenant data here.
"""
import hashlib
import hmac
import json
from urllib.parse import urlsplit

import redis
from fastapi import HTTPException

# Atomic increment + expiry; avoids permanent counters on worker interruption.
COUNTER_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
  ttl = redis.call('TTL', KEYS[1])
end
return {count, ttl}
"""
PUBLIC_METADATA = {'instrument': None, 'timeframe_minutes': None,
                   'data_source': None, 'mode': 'unavailable'}


def validate_redis_url(url, *, production=False):
    try:
        parsed = urlsplit(url)
        port = parsed.port or 6379
        if (parsed.scheme not in ('redis', 'rediss') or not parsed.hostname
                or parsed.query or parsed.fragment or not 1 <= port <= 65535):
            raise ValueError
        if parsed.path not in ('', '/') and (not parsed.path[1:].isdigit() or '/' in parsed.path[1:]):
            raise ValueError
        if production and (parsed.scheme != 'rediss' or not parsed.password):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Invalid Redis URL or insecure production configuration') from None
    return parsed


def make_client(url, *, production=False):
    parsed = validate_redis_url(url, production=production)
    kwargs = {'socket_connect_timeout': 2, 'socket_timeout': 2,
              'health_check_interval': 30, 'decode_responses': True}
    if parsed.scheme == 'rediss':
        kwargs.update(ssl_cert_reqs='required', ssl_check_hostname=True)
    return redis.Redis.from_url(url, **kwargs)


def validate_isolation(limiter_url, cache_url):
    """Best-effort check, not proof of physical or operational isolation."""
    if not cache_url:
        return
    limiter, cache = validate_redis_url(limiter_url), validate_redis_url(cache_url)
    if (limiter.hostname.lower(), limiter.port or 6379) == (cache.hostname.lower(), cache.port or 6379):
        raise ValueError('Cache and authentication Redis must use separate endpoints')


def digest(secret, value):
    return hmac.new(secret.encode('utf-8'), value.encode('utf-8'), hashlib.sha256).hexdigest()


def throttle(client, secret, ip, email):
    """Fixed-window limits shared by login and signup across all app workers.

    Identity identifiers are HMACed; the key must be private and stable. Per-IP
    and per-account limits are intentionally independent; limits count successes
    as well as failures. With a proxy, request.client MUST be configured by a
    trusted proxy, never by accepting arbitrary forwarded headers.
    """
    if not secret or len(secret) < 32 or client is None:
        raise HTTPException(503, 'Authentication protection unavailable')
    keys = [(f'piplab:v1:auth:ip:{digest(secret, ip)}', 20, 300),
            (f'piplab:v1:auth:account:{digest(secret, email.strip().casefold())}', 10, 900)]
    try:
        for key, maximum, window in keys:
            count, ttl = client.eval(COUNTER_SCRIPT, 1, key, window)
            count, ttl = int(count), int(ttl)
            if count < 1 or ttl < 1 or ttl > window:
                raise HTTPException(503, 'Authentication protection unavailable')
            if count > maximum:
                raise HTTPException(429, 'Too many attempts. Please try again later.',
                                    headers={'Retry-After': str(max(1, int(ttl)))})
    except (redis.exceptions.RedisError, ValueError, TypeError, OverflowError):
        raise HTTPException(503, 'Authentication protection unavailable') from None


def public_metadata(client):
    """Cache public empty-state metadata. Redis is optional here."""
    key = 'piplab:v1:public:market_metadata'
    try:
        if client:
            raw = client.get(key)
            if raw:
                value = json.loads(raw)
                # Cache contents are not an authority. Never serve unrecognized data.
                if value == PUBLIC_METADATA:
                    return value
            client.set(key, json.dumps(PUBLIC_METADATA, separators=(',', ':')), ex=300)
    except (redis.exceptions.RedisError, ValueError, TypeError):
        pass
    return dict(PUBLIC_METADATA)


def throttle_exness_check(client, secret, user_id):
    """Bound diagnostic calls per operator across workers; fail closed on Redis failure."""
    if client is None or not secret or len(secret) < 32:
        raise HTTPException(503, 'Connection protection unavailable')
    key = f'piplab:v1:exness:check:{digest(secret, user_id)}'
    try:
        count, ttl = client.eval(COUNTER_SCRIPT, 1, key, 60)
        count, ttl = int(count), int(ttl)
        if count < 1 or ttl < 1 or ttl > 60:
            raise HTTPException(503, 'Connection protection unavailable')
        if count > 3:
            raise HTTPException(429, 'Too many connection checks. Try again later.',
                                headers={'Retry-After': str(ttl)})
    except (redis.exceptions.RedisError, TypeError, ValueError, OverflowError):
        raise HTTPException(503, 'Connection protection unavailable') from None


def throttle_session_validation(client, secret, ip):
    """Bound token-validation requests by trusted ASGI peer IP across workers.

    This is a broad availability control, not DDoS protection. Shared NATs
    share a bucket. Never rely on untrusted forwarded headers for the peer IP.
    """
    if client is None or not secret or len(secret) < 32:
        raise HTTPException(503, 'Authentication protection unavailable')
    key = f'piplab:v1:session:ip:{digest(secret, ip)}'
    try:
        count, ttl = client.eval(COUNTER_SCRIPT, 1, key, 60)
        count, ttl = int(count), int(ttl)
        if count < 1 or not 1 <= ttl <= 60:
            raise HTTPException(503, 'Authentication protection unavailable')
        if count > 600:
            raise HTTPException(429, 'Too many session checks. Try again later.', headers={'Retry-After':str(ttl)})
    except (redis.exceptions.RedisError, TypeError, ValueError, OverflowError):
        raise HTTPException(503, 'Authentication protection unavailable') from None
