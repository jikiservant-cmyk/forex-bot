"""Authenticated, persistent paper-replay API. See README before deployment."""
from contextlib import asynccontextmanager
import logging
import os
import re
from pathlib import Path
from uuid import UUID
from decimal import Decimal, InvalidOperation

import httpx
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field

from paper import empty_dashboard
from strategy_preview import ema_preview, PreviewError
from redis_services import make_client, public_metadata, throttle, validate_redis_url, validate_isolation, throttle_exness_check, throttle_session_validation
from request_limits import RequestBodyLimit
from brokers.exness_demo import check_demo, read_demo_deals, check_live_read_only, read_live_deals, ExnessError, trusted_origin, load_private_key
from brokers.exness_demo_trading import DemoTradingClient, _decimal, validate_protection
from brokers.exness_live_trading import LiveTradingClient
from brokers.live_order_journal import submit as submit_live_order, recent as recent_live_orders, refresh as refresh_live_order, recover as recover_live_order, entry_control as live_entry_control, LiveJournalError
from brokers.exness_history import read_deals_page
from brokers.live_emergency import submit as submit_emergency, recent as recent_emergency, refresh as refresh_emergency
from brokers.customer_live_auto import arm as arm_live_auto, stop as stop_live_auto, status as live_auto_status, LiveAutoError
from brokers.customer_demo_auto import arm as arm_demo_auto, stop as stop_demo_auto, status as demo_auto_status, AutoError
from brokers.customer_observer import set_enabled as set_demo_observer, status as demo_observer_status, ObserverError
from brokers.customer_strategy import save as save_strategy_draft, get as get_strategy_draft, delete as delete_strategy_draft, StrategyDraftError
from brokers.customer_vault import VaultError, load_vault_key
from brokers.customer_connections import create as create_customer_connection, list_metadata as list_customer_connections, disconnect as disconnect_customer_connection, use_connection as use_customer_connection, use_demo_order_connection, use_live_order_connection
from brokers.demo_order_journal import submit as submit_demo_order, refresh as refresh_demo_order, recent as recent_demo_orders, recover_with_operation_id, set_entry_pause, get_entry_pause, set_entry_limits, get_entry_limits, JournalError

log = logging.getLogger('piplab')
ROOT = Path(__file__).parent
DATABASE_URL = os.getenv('DATABASE_URL', '')
SUPABASE_URL = os.getenv('SUPABASE_URL', '').rstrip('/')
SUPABASE_PUBLISHABLE_KEY = os.getenv('SUPABASE_PUBLISHABLE_KEY', '')
REDIS_URL = os.getenv('REDIS_URL', '')
CACHE_REDIS_URL = os.getenv('CACHE_REDIS_URL', '')
PIPLAB_ENV = os.getenv('PIPLAB_ENV', 'development')
RATE_LIMIT_SECRET = os.getenv('RATE_LIMIT_SECRET', '')
# Single-operator diagnostic only; never expose one operator's credentials to other users.
CUSTOMER_EXNESS_ENABLED = os.getenv('CUSTOMER_EXNESS_ENABLED', 'false')
CUSTOMER_DEMO_TRADING_ENABLED = os.getenv('CUSTOMER_DEMO_TRADING_ENABLED', 'false')
CUSTOMER_LIVE_TRADING_ENABLED = os.getenv('CUSTOMER_LIVE_TRADING_ENABLED', 'false')
CUSTOMER_DEMO_AUTO_ENABLED = os.getenv('CUSTOMER_DEMO_AUTO_ENABLED', 'false')
CUSTOMER_LIVE_AUTO_ENABLED = os.getenv('CUSTOMER_LIVE_AUTO_ENABLED', 'false')
CUSTOMER_LIVE_EMERGENCY_ENABLED = os.getenv('CUSTOMER_LIVE_EMERGENCY_ENABLED', 'false')
PIPLAB_BROKER_VAULT_KEY = os.getenv('PIPLAB_BROKER_VAULT_KEY', '')
EXNESS_DEMO_ENABLED = os.getenv('EXNESS_DEMO_ENABLED', 'false')
EXNESS_DEMO_TRADING_ENABLED = os.getenv('EXNESS_DEMO_TRADING_ENABLED', 'false')
EXNESS_DEMO_OWNER_ID = os.getenv('EXNESS_DEMO_OWNER_ID', '')
EXNESS_GATEWAY_URL = os.getenv('EXNESS_GATEWAY_URL', '')
EXNESS_DEMO_ACCOUNT_ID = os.getenv('EXNESS_DEMO_ACCOUNT_ID', '')
EXNESS_API_KEY = os.getenv('EXNESS_API_KEY', '')
EXNESS_PRIVATE_KEY = os.getenv('EXNESS_PRIVATE_KEY', '')
# Explicit, distinct configuration for live read-only access; disabled by default.
EXNESS_LIVE_READ_ENABLED = os.getenv('EXNESS_LIVE_READ_ENABLED', 'false')
EXNESS_LIVE_OWNER_ID = os.getenv('EXNESS_LIVE_OWNER_ID', '')
EXNESS_LIVE_GATEWAY_URL = os.getenv('EXNESS_LIVE_GATEWAY_URL', '')
EXNESS_LIVE_ACCOUNT_ID = os.getenv('EXNESS_LIVE_ACCOUNT_ID', '')
EXNESS_LIVE_API_KEY = os.getenv('EXNESS_LIVE_API_KEY', '')
EXNESS_LIVE_PRIVATE_KEY = os.getenv('EXNESS_LIVE_PRIVATE_KEY', '')
redis_client = None
cache_redis_client = None


def validate_config():
    if not DATABASE_URL or not SUPABASE_URL.startswith('https://') or not SUPABASE_PUBLISHABLE_KEY:
        raise RuntimeError('DATABASE_URL, https SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY are required')
    if not REDIS_URL or len(RATE_LIMIT_SECRET) < 32:
        raise RuntimeError('REDIS_URL and a RATE_LIMIT_SECRET of at least 32 characters are required')
    if PIPLAB_ENV not in ('development', 'production'):
        raise RuntimeError('PIPLAB_ENV must be development or production')
    try:
        validate_redis_url(REDIS_URL, production=PIPLAB_ENV == 'production')
        if CACHE_REDIS_URL:
            validate_redis_url(CACHE_REDIS_URL, production=PIPLAB_ENV == 'production')
            validate_isolation(REDIS_URL, CACHE_REDIS_URL)
    except ValueError as error:
        raise RuntimeError(str(error)) from None
    if CUSTOMER_EXNESS_ENABLED not in ('true', 'false'):
        raise RuntimeError('CUSTOMER_EXNESS_ENABLED must be true or false')
    if CUSTOMER_LIVE_TRADING_ENABLED not in ('true', 'false') or (CUSTOMER_LIVE_TRADING_ENABLED == 'true' and CUSTOMER_EXNESS_ENABLED != 'true'):
        raise RuntimeError('Customer real trading requires customer Exness')
    if CUSTOMER_LIVE_EMERGENCY_ENABLED not in ('true', 'false') or (CUSTOMER_LIVE_EMERGENCY_ENABLED == 'true' and CUSTOMER_EXNESS_ENABLED != 'true'):
        raise RuntimeError('Real emergency actions require customer Exness')
    if CUSTOMER_LIVE_AUTO_ENABLED not in ('true', 'false') or (CUSTOMER_LIVE_AUTO_ENABLED == 'true' and CUSTOMER_LIVE_TRADING_ENABLED != 'true'):
        raise RuntimeError('Real automation requires real trading')
    if CUSTOMER_DEMO_AUTO_ENABLED not in ('true', 'false') or (CUSTOMER_DEMO_AUTO_ENABLED == 'true' and CUSTOMER_DEMO_TRADING_ENABLED != 'true'):
        raise RuntimeError('Demo automation requires customer demo trading')
    if CUSTOMER_DEMO_TRADING_ENABLED not in ('true', 'false') or (CUSTOMER_DEMO_TRADING_ENABLED == 'true' and CUSTOMER_EXNESS_ENABLED != 'true'):
        raise RuntimeError('Customer demo trading requires customer Exness')
    if CUSTOMER_EXNESS_ENABLED == 'true':
        try:
            load_vault_key(PIPLAB_BROKER_VAULT_KEY)
        except VaultError:
            raise RuntimeError('Invalid broker vault key') from None
    if EXNESS_DEMO_TRADING_ENABLED not in ('true', 'false') or (EXNESS_DEMO_TRADING_ENABLED == 'true' and EXNESS_DEMO_ENABLED != 'true'):
        raise RuntimeError('Demo trading requires an enabled demo connection')
    if EXNESS_DEMO_ENABLED not in ('true', 'false'):
        raise RuntimeError('EXNESS_DEMO_ENABLED must be true or false')
    if EXNESS_DEMO_ENABLED == 'true':
        try:
            if str(UUID(EXNESS_DEMO_OWNER_ID)) != EXNESS_DEMO_OWNER_ID:
                raise ValueError
            trusted_origin(EXNESS_GATEWAY_URL)
            load_private_key(EXNESS_PRIVATE_KEY)
            if (not re.fullmatch(r'[0-9]{1,20}', EXNESS_DEMO_ACCOUNT_ID)
                    or int(EXNESS_DEMO_ACCOUNT_ID) > 2**64 - 1
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', EXNESS_API_KEY)):
                raise ValueError
        except (ValueError, ExnessError, TypeError):
            raise RuntimeError('Invalid Exness demo diagnostic configuration') from None


    if EXNESS_LIVE_READ_ENABLED not in ('true', 'false'):
        raise RuntimeError('EXNESS_LIVE_READ_ENABLED must be true or false')
    if EXNESS_LIVE_READ_ENABLED == 'true':
        try:
            if str(UUID(EXNESS_LIVE_OWNER_ID)) != EXNESS_LIVE_OWNER_ID:
                raise ValueError
            trusted_origin(EXNESS_LIVE_GATEWAY_URL)
            load_private_key(EXNESS_LIVE_PRIVATE_KEY)
            if (not re.fullmatch(r'[0-9]{1,20}', EXNESS_LIVE_ACCOUNT_ID)
                    or int(EXNESS_LIVE_ACCOUNT_ID) > 2**64 - 1
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', EXNESS_LIVE_API_KEY)):
                raise ValueError
        except (ValueError, ExnessError, TypeError):
            raise RuntimeError('Invalid Exness live read-only configuration') from None


def connect():
    return psycopg.connect(DATABASE_URL, connect_timeout=5)


def authenticated_user(token):
    # Network errors and invalid tokens both fail closed. This validates the
    # user against Supabase Auth, rather than trusting a decoded JWT payload.
    try:
        response = httpx.get(f'{SUPABASE_URL}/auth/v1/user', headers={
            'apikey': SUPABASE_PUBLISHABLE_KEY, 'Authorization': f'Bearer {token}'}, timeout=5)
        if response.status_code in (401, 403):
            raise HTTPException(401, 'Invalid or expired session')
        if response.status_code != 200:
            raise HTTPException(503, 'Authentication service unavailable')
        user = response.json()
        return str(UUID(user['id']))
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(503, 'Authentication service unavailable')


def current_user(request: Request, authorization: str = Header(default='')):
    if (not authorization.startswith('Bearer ') or len(authorization) > 8192
        or not authorization[7:] or any(c.isspace() for c in authorization[7:])):
        raise HTTPException(401, 'Sign in required')
    peer = request.client.host if request.client else 'unknown'
    throttle_session_validation(redis_client, RATE_LIMIT_SECRET, peer)
    return authenticated_user(authorization[7:])


def session_action(user_id, action=None):
    # Authentication happens before this function. The former replay was based
    # on generated prices and is disabled; existing saved replay rows are not
    # loaded or advanced. Broker account endpoints remain separate.
    if action is not None:
        raise HTTPException(410, 'Paper replay is unavailable; no market data is loaded.')
    return empty_dashboard()


@asynccontextmanager
async def lifespan(app):
    global redis_client, cache_redis_client
    validate_config()
    try:
        redis_client = make_client(REDIS_URL, production=PIPLAB_ENV == 'production')
        redis_client.ping()  # Refuse startup without shared throttling.
        if CACHE_REDIS_URL:
            cache_redis_client = make_client(CACHE_REDIS_URL, production=PIPLAB_ENV == 'production')
            # Cache availability is optional; operations fall back to constants.
        with connect() as conn:
            if CUSTOMER_EXNESS_ENABLED == 'true':
                conn.execute('SELECT connection_revision FROM bot.customer_exness_connections LIMIT 1')
                conn.execute('SELECT owner_id FROM bot.customer_demo_observers LIMIT 1')
                conn.execute('SELECT owner_id FROM bot.customer_demo_auto LIMIT 1')
                conn.execute('SELECT 1 FROM bot.live_order_intents LIMIT 1')
                conn.execute('SELECT 1 FROM bot.live_entry_controls LIMIT 1')
                conn.execute('SELECT 1 FROM bot.live_entry_control_events LIMIT 1')
            if CUSTOMER_LIVE_TRADING_ENABLED == 'true':
                conn.execute('SELECT 1 FROM bot.live_equity_observations LIMIT 1')
            if CUSTOMER_LIVE_EMERGENCY_ENABLED == 'true':
                conn.execute('SELECT 1 FROM bot.live_emergency_operations LIMIT 1')
            if CUSTOMER_LIVE_AUTO_ENABLED == 'true':
                conn.execute('SELECT 1 FROM bot.customer_live_auto LIMIT 1')
            if EXNESS_DEMO_TRADING_ENABLED == 'true' or CUSTOMER_EXNESS_ENABLED == 'true':
                conn.execute('SELECT 1 FROM bot.demo_order_intents LIMIT 1')
                conn.execute('SELECT 1 FROM bot.demo_entry_controls LIMIT 1')
                conn.execute('SELECT 1 FROM bot.demo_entry_control_events LIMIT 1')
                conn.execute('SELECT max_volume,daily_entry_limit FROM bot.demo_entry_controls LIMIT 1')
                conn.execute('SELECT 1 FROM bot.demo_entry_limit_events LIMIT 1')
                conn.execute('SELECT 1 FROM bot.demo_reconcile_schedule LIMIT 1')
        yield
    finally:
        if cache_redis_client is not None:
            cache_redis_client.close()
            cache_redis_client = None
        if redis_client is not None:
            redis_client.close()
            redis_client = None


app = FastAPI(title='PipLab', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(RequestBodyLimit, max_bytes=16384)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    # Validation errors may contain passwords, tokens, or arbitrary request body data.
    return JSONResponse(status_code=422, content={'detail': 'Invalid request'})


@app.middleware('http')
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return response


class AuthInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)


@app.post('/api/auth/{action}')
def auth(action: str, data: AuthInput, request: Request):
    if action not in ('login', 'signup'):
        raise HTTPException(404, 'Not found')
    client_ip = request.client.host if request.client else 'unknown'
    throttle(redis_client, RATE_LIMIT_SECRET, client_ip, data.email)
    suffix = 'token?grant_type=password' if action == 'login' else 'signup'
    try:
        response = httpx.post(f'{SUPABASE_URL}/auth/v1/{suffix}', headers={'apikey': SUPABASE_PUBLISHABLE_KEY},
                              json=data.model_dump(), timeout=10)
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, 'Authentication service unavailable')
    if response.status_code == 429:
        raise HTTPException(429, 'Too many authentication attempts. Please try again later.')
    if response.status_code >= 500 or response.status_code < 200 or 300 <= response.status_code < 400:
        raise HTTPException(503, 'Authentication service unavailable')
    if response.status_code >= 400:
        raise HTTPException(400 if action == 'signup' else 401, 'Authentication failed. Check your details or confirm your email.')
    if not isinstance(payload, dict):
        raise HTTPException(503, 'Authentication service unavailable')
    # Never log tokens. Signup may require email confirmation and return no session.
    return {'access_token': payload.get('access_token'), 'message': 'Check your email to confirm your account.' if not payload.get('access_token') else 'Signed in'}


@app.post('/api/session/logout')
def logout(request: Request, authorization: str = Header(default='')):
    # Revoke the current Supabase session, not other devices. A previously
    # issued access token can remain usable until expiration; see README.
    if (not authorization.startswith('Bearer ') or not authorization[7:] or len(authorization) > 8192
        or any(c.isspace() for c in authorization[7:])):
        raise HTTPException(401, 'Sign in required')
    throttle_session_validation(redis_client, RATE_LIMIT_SECRET, request.client.host if request.client else 'unknown')
    try:
        response = httpx.post(f'{SUPABASE_URL}/auth/v1/logout?scope=local',
                              headers={'apikey': SUPABASE_PUBLISHABLE_KEY, 'Authorization': authorization}, timeout=10)
    except httpx.HTTPError:
        raise HTTPException(503, 'Sign-out service unavailable') from None
    if response.status_code in (401, 403):
        raise HTTPException(401, 'Invalid or expired session')
    if response.status_code not in (200, 204):
        raise HTTPException(503, 'Sign-out service unavailable')
    return {'message': 'Session signed out'}


@app.get('/api/state')
def state(user_id: str = Depends(current_user)):
    return session_action(user_id)


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str = Field(max_length=30)
    risk_pct: float | None = None
    daily_limit: float | None = None


@app.post('/api/replay')
def replay(data: Action, user_id: str = Depends(current_user)):
    return session_action(user_id, data.model_dump(exclude_none=True))


class CustomerExnessInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    environment: str = Field(min_length=4, max_length=4)
    gateway: str = Field(min_length=1, max_length=255)
    account_id: str = Field(min_length=1, max_length=20)
    api_key: str = Field(min_length=1, max_length=256, repr=False)
    private_key: str = Field(min_length=1, max_length=4096, repr=False)


def _customer_exness_access():
    if CUSTOMER_EXNESS_ENABLED != 'true':
        raise HTTPException(404, 'Customer Exness connections unavailable')


@app.get('/api/customer/exness')
def customer_exness_list(request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        connections = list_customer_connections(connect, user_id)
        for item in connections:
            item['trading_enabled'] = (item['environment'] == 'demo' and CUSTOMER_DEMO_TRADING_ENABLED == 'true') or (item['environment'] == 'live' and CUSTOMER_LIVE_TRADING_ENABLED == 'true')
        return {'connections': connections}
    except psycopg.Error:
        raise HTTPException(503, 'Customer connections unavailable.') from None


@app.post('/api/customer/exness')
def customer_exness_connect(data: CustomerExnessInput, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    # Uvicorn must trust forwarding headers only from the deployment's actual
    # proxy; never trust arbitrary client-supplied forwarded headers.
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if data.environment not in ('demo', 'live'):
        raise HTTPException(422, 'Invalid request')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        key = load_vault_key(PIPLAB_BROKER_VAULT_KEY)
        result = create_customer_connection(connect, key, user_id, data.environment, data.gateway, data.account_id, data.api_key, data.private_key)
        result['trading_enabled'] = (data.environment == 'demo' and CUSTOMER_DEMO_TRADING_ENABLED == 'true') or (data.environment == 'live' and CUSTOMER_LIVE_TRADING_ENABLED == 'true')
        return result
    except (VaultError, psycopg.Error):
        raise HTTPException(503, 'Connection verification or secure storage unavailable.') from None


@app.delete('/api/customer/exness/{environment}')
def customer_exness_disconnect(environment: str, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if environment not in ('demo', 'live'):
        raise HTTPException(404, 'Connection unavailable')
    try:
        return disconnect_customer_connection(connect, user_id, environment)
    except (VaultError, psycopg.Error):
        raise HTTPException(503, 'Disconnection unavailable. Reconcile any unresolved operation first.') from None


class CustomerHistoryPageInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    start: str | None = Field(default=None, max_length=20)
    end: str | None = Field(default=None, max_length=20)
    cursor: str | None = Field(default=None, min_length=1, max_length=2048)
    connection_revision: str | None = Field(default=None, min_length=36, max_length=36)


@app.post('/api/customer/exness/{environment}/history/page')
def customer_exness_history(environment: str, data: CustomerHistoryPageInput, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if environment not in ('demo', 'live'):
        raise HTTPException(404, 'Account history unavailable')
    if data.cursor is None:
        if data.start is None or data.end is None or data.connection_revision is not None:
            raise HTTPException(422, 'Specify a UTC range.')
    else:
        if data.start is not None or data.end is not None or data.connection_revision is None:
            raise HTTPException(422, 'Specify a cursor and connection revision.')
        try:
            if str(UUID(data.connection_revision)) != data.connection_revision:
                raise ValueError
        except ValueError:
            raise HTTPException(422, 'Invalid connection revision.') from None
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        key = load_vault_key(PIPLAB_BROKER_VAULT_KEY)
        def read(gateway, account_id, api_key, private_key):
            return read_deals_page(gateway, account_id, api_key, private_key, expected_demo=(environment == 'demo'), start=data.start, end=data.end, cursor=data.cursor)
        result, revision = use_customer_connection(connect, key, user_id, environment, read, expected_revision=data.connection_revision)
        return {**result, 'connection_revision': revision}
    except (ExnessError, VaultError, psycopg.Error):
        raise HTTPException(503, 'Customer account history unavailable. Check the connection and provider limits; start a new search if it changed.') from None


class CustomerStrategyPreviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    instrument: str = Field(min_length=1, max_length=11, pattern=r'^[A-Za-z0-9._-]+$')
    timeframe: str = Field(min_length=2, max_length=3)


@app.get('/api/customer/exness/demo/strategy-draft')
def customer_strategy_draft_get(request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        return {'draft': get_strategy_draft(connect, user_id)}
    except psycopg.Error:
        raise HTTPException(503, 'Strategy draft unavailable.') from None


@app.put('/api/customer/exness/demo/strategy-draft')
def customer_strategy_draft_save(data: CustomerStrategyPreviewInput, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if data.timeframe not in ('M5', 'M15', 'H1', 'H4'):
        raise HTTPException(422, 'Invalid timeframe')
    try:
        return save_strategy_draft(connect, user_id, data.instrument, data.timeframe)
    except (StrategyDraftError, psycopg.Error):
        raise HTTPException(503, 'A saved demo connection and strategy storage are required.') from None


@app.delete('/api/customer/exness/demo/strategy-draft')
def customer_strategy_draft_delete(request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        return delete_strategy_draft(connect, user_id)
    except psycopg.Error:
        raise HTTPException(503, 'Strategy draft unavailable.') from None


class CustomerObserverInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool


@app.get('/api/customer/exness/demo/observer')
def customer_observer_get(request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        return demo_observer_status(connect, user_id)
    except psycopg.Error:
        raise HTTPException(503, 'Demo observer unavailable.') from None


@app.put('/api/customer/exness/demo/observer')
def customer_observer_set(data: CustomerObserverInput, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        return set_demo_observer(connect, user_id, data.enabled)
    except (ObserverError, psycopg.Error):
        raise HTTPException(503, 'A current saved demo draft is required.') from None


class CustomerDemoAutoInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    side: str = Field(min_length=3, max_length=4)
    stop_loss_price: str = Field(min_length=1, max_length=21)
    take_profit_price: str = Field(min_length=1, max_length=21)
    confirm_one_demo_order: bool


@app.get('/api/customer/exness/demo/automation')
def customer_demo_automation_status(request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        return demo_auto_status(connect, user_id)
    except psycopg.Error:
        raise HTTPException(503, 'Demo automation status unavailable.') from None


@app.post('/api/customer/exness/demo/automation/arm')
def customer_demo_automation_arm(data: CustomerDemoAutoInput, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if CUSTOMER_DEMO_TRADING_ENABLED != 'true' or CUSTOMER_DEMO_AUTO_ENABLED != 'true':
        raise HTTPException(404, 'Demo automation unavailable.')
    if data.confirm_one_demo_order is not True:
        raise HTTPException(422, 'Explicit one-shot demo order confirmation required.')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return arm_demo_auto(connect, user_id, data.side, data.stop_loss_price, data.take_profit_price)
    except AutoError:
        raise HTTPException(409, 'Demo automation cannot be armed. Check prices, saved draft and existing authorization.') from None
    except psycopg.Error:
        raise HTTPException(503, 'Demo automation unavailable.') from None


@app.post('/api/customer/exness/demo/automation/stop')
def customer_demo_automation_stop(request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    try:
        return stop_demo_auto(connect, user_id)
    except psycopg.Error:
        raise HTTPException(503, 'Demo automation stop unavailable. Manage exposure in Exness.') from None


@app.post('/api/customer/exness/demo/strategy-preview')
def customer_demo_strategy_preview(data: CustomerStrategyPreviewInput, request: Request, user_id: str = Depends(current_user)):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if data.timeframe not in ('M5', 'M15', 'H1', 'H4'):
        raise HTTPException(422, 'Invalid timeframe')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        key = load_vault_key(PIPLAB_BROKER_VAULT_KEY)
        def preview(gateway, account_id, api_key, private_key):
            broker = DemoTradingClient(gateway, account_id, api_key, private_key)
            sample = broker.recent_candles(data.instrument, data.timeframe)
            return ema_preview(sample['candles'], data.timeframe)
        result, _ = use_customer_connection(connect, key, user_id, 'demo', preview)
        return {**result, 'instrument': data.instrument, 'source':'exness_demo_bid'}
    except (ExnessError, VaultError, PreviewError, psycopg.Error):
        raise HTTPException(503, 'Demo strategy preview unavailable or market data is stale.') from None


@app.post('/api/exness/demo/check')
def exness_demo_check(user_id: str = Depends(current_user)):
    # Only a single preconfigured operator can initiate this diagnostic.
    # No browser-supplied secrets or account IDs, no stored broker connection.
    if EXNESS_DEMO_ENABLED != 'true' or user_id != EXNESS_DEMO_OWNER_ID:
        raise HTTPException(404, 'Demo connection unavailable')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        check_demo(EXNESS_GATEWAY_URL, EXNESS_DEMO_ACCOUNT_ID, EXNESS_API_KEY, EXNESS_PRIVATE_KEY)
    except ExnessError:
        raise HTTPException(503, 'Exness demo check failed. Review server configuration and account permissions.') from None
    return {'status': 'demo_verified', 'trading_enabled': EXNESS_DEMO_TRADING_ENABLED == 'true',
            'message': 'Demo account verified for this check. Trading requires separate enablement.'}


@app.post('/api/exness/demo/deals')
def exness_demo_deals(user_id: str = Depends(current_user)):
    if EXNESS_DEMO_ENABLED != 'true' or user_id != EXNESS_DEMO_OWNER_ID:
        raise HTTPException(404, 'Demo connection unavailable')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return read_demo_deals(EXNESS_GATEWAY_URL, EXNESS_DEMO_ACCOUNT_ID, EXNESS_API_KEY, EXNESS_PRIVATE_KEY)
    except ExnessError:
        raise HTTPException(503, 'Exness demo history unavailable. Review configuration and account permissions.') from None


class HistoryPageInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    start: str | None = Field(default=None, max_length=20)
    end: str | None = Field(default=None, max_length=20)
    cursor: str | None = Field(default=None, min_length=1, max_length=2048)


@app.post('/api/exness/{environment}/history/page')
def exness_history_page(environment: str, data: HistoryPageInput, user_id: str = Depends(current_user)):
    if environment == 'demo' and EXNESS_DEMO_ENABLED == 'true' and user_id == EXNESS_DEMO_OWNER_ID:
        config = (EXNESS_GATEWAY_URL, EXNESS_DEMO_ACCOUNT_ID, EXNESS_API_KEY, EXNESS_PRIVATE_KEY)
        expected_demo = True
    elif environment == 'live' and EXNESS_LIVE_READ_ENABLED == 'true' and user_id == EXNESS_LIVE_OWNER_ID:
        config = (EXNESS_LIVE_GATEWAY_URL, EXNESS_LIVE_ACCOUNT_ID, EXNESS_LIVE_API_KEY, EXNESS_LIVE_PRIVATE_KEY)
        expected_demo = False
    else:
        raise HTTPException(404, 'Account history unavailable')
    if (data.cursor is None and (data.start is None or data.end is None)) or (data.cursor is not None and (data.start is not None or data.end is not None)):
        raise HTTPException(422, 'Specify either a UTC range or a cursor.')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return read_deals_page(*config, expected_demo=expected_demo, start=data.start, end=data.end, cursor=data.cursor)
    except ExnessError:
        raise HTTPException(503, 'History unavailable. Check the UTC range, account permissions and provider limits.') from None


@app.post('/api/exness/demo/snapshot')
def exness_demo_snapshot(user_id: str = Depends(current_user)):
    """Read current demo exposure only; no orders are submitted by this route."""
    if EXNESS_DEMO_ENABLED != 'true' or user_id != EXNESS_DEMO_OWNER_ID:
        raise HTTPException(404, 'Demo connection unavailable')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        client = DemoTradingClient(EXNESS_GATEWAY_URL, EXNESS_DEMO_ACCOUNT_ID, EXNESS_API_KEY, EXNESS_PRIVATE_KEY)
        return client.snapshot()
    except ExnessError:
        raise HTTPException(503, 'Demo trading snapshot unavailable.') from None


class DemoCandlesInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    instrument: str = Field(min_length=1, max_length=11, pattern=r'^[A-Za-z0-9._-]+$')
    timeframe: str = Field(min_length=1, max_length=3)


@app.post('/api/exness/demo/candles')
def exness_demo_candles(data: DemoCandlesInput, user_id: str = Depends(current_user)):
    if EXNESS_DEMO_ENABLED != 'true' or user_id != EXNESS_DEMO_OWNER_ID:
        raise HTTPException(404, 'Demo connection unavailable')
    if data.timeframe not in ('M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'):
        raise HTTPException(422, 'Invalid request')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        client = DemoTradingClient(EXNESS_GATEWAY_URL, EXNESS_DEMO_ACCOUNT_ID, EXNESS_API_KEY, EXNESS_PRIVATE_KEY)
        return client.recent_candles(data.instrument, data.timeframe)
    except ExnessError:
        raise HTTPException(503, 'Demo market candles unavailable.') from None


class DemoOrderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str = Field(min_length=36, max_length=36)
    kind: str = Field(max_length=10)
    instrument: str | None = Field(default=None, max_length=11)
    side: str | None = Field(default=None, max_length=4)
    volume: str | None = Field(default=None, max_length=21)
    price: str | None = Field(default=None, max_length=21)
    stop_loss_price: str | None = Field(default=None, max_length=21)
    take_profit_price: str | None = Field(default=None, max_length=21)
    order_type: str | None = Field(default=None, max_length=5)
    order_id: str | None = Field(default=None, max_length=20)
    position_id: str | None = Field(default=None, max_length=20)


def _demo_trading_access(user_id):
    if EXNESS_DEMO_ENABLED != 'true' or EXNESS_DEMO_TRADING_ENABLED != 'true' or user_id != EXNESS_DEMO_OWNER_ID:
        raise HTTPException(404, 'Demo trading unavailable')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)


def _demo_trading_client():
    return DemoTradingClient(EXNESS_GATEWAY_URL, EXNESS_DEMO_ACCOUNT_ID, EXNESS_API_KEY, EXNESS_PRIVATE_KEY)


def _validated_demo_order(data):
    values = data.model_dump(exclude_none=True)
    request_id = values.pop('request_id')
    kind = values.get('kind')
    if str(UUID(request_id)) != request_id:
        raise ValueError
    shapes = {
        'market': {'kind','instrument','side','volume','stop_loss_price','take_profit_price'},
        'pending': {'kind','instrument','side','volume','price','order_type','stop_loss_price','take_profit_price'},
        'cancel': {'kind','order_id'},
        'close': {'kind','position_id'},
    }
    if kind not in shapes or set(values) != shapes[kind]:
        raise ValueError
    if kind in ('market', 'pending'):
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,11}', values['instrument']) or values['side'] not in ('buy', 'sell'):
            raise ValueError
        if kind == 'pending' and values['order_type'] not in ('limit', 'stop'):
            raise ValueError
        if Decimal(_decimal(values['volume'])) > Decimal('0.10'):
            raise ValueError
        for field in ('stop_loss_price','take_profit_price') + (('price',) if kind == 'pending' else ()):
            _decimal(values[field])
        validate_protection(values['side'], values['stop_loss_price'], values['take_profit_price'], values.get('price'))
        if kind == 'market':
            values.pop('kind')
    else:
        ident = values['order_id'] if kind == 'cancel' else values['position_id']
        if not re.fullmatch(r'[0-9]{1,20}', ident) or int(ident) > 2**64-1:
            raise ValueError
    return request_id, values


@app.post('/api/exness/demo/orders')
def create_demo_order(data: DemoOrderRequest, user_id: str = Depends(current_user)):
    _demo_trading_access(user_id)
    try:
        request_id, values = _validated_demo_order(data)
        return submit_demo_order(connect, _demo_trading_client(), user_id, request_id, values)
    except (ValueError, InvalidOperation, ExnessError):
        raise HTTPException(400, 'Invalid demo request or configuration.') from None
    except JournalError:
        raise HTTPException(409, 'Duplicate request or unresolved operation. Check demo operation history and reconcile before retrying.') from None
    except psycopg.Error:
        raise HTTPException(503, 'Demo order storage unavailable. Check operation history before any retry.') from None


@app.get('/api/exness/demo/orders')
def list_demo_orders(user_id: str = Depends(current_user)):
    _demo_trading_access(user_id)
    try:
        return {'items': recent_demo_orders(connect, user_id, EXNESS_DEMO_ACCOUNT_ID)}
    except (JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo order history unavailable.') from None


@app.post('/api/exness/demo/orders/{request_id}/refresh')
def refresh_demo_order_status(request_id: str, user_id: str = Depends(current_user)):
    _demo_trading_access(user_id)
    try:
        return refresh_demo_order(connect, _demo_trading_client(), user_id, request_id)
    except JournalError:
        raise HTTPException(404, 'Demo operation not found or status changed.') from None
    except (ExnessError, psycopg.Error):
        raise HTTPException(503, 'Demo operation status unavailable. Do not submit a replacement until reconciled.') from None


class DemoEntryControlInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    paused: bool


def _demo_control_access(user_id):
    # Stopping entries must remain available even when the broker check limiter
    # is exhausted. Auth and the exact configured owner are still required.
    if EXNESS_DEMO_ENABLED != 'true' or user_id != EXNESS_DEMO_OWNER_ID:
        raise HTTPException(404, 'Demo entry control unavailable')


@app.get('/api/exness/demo/entry-control')
def read_demo_entry_control(user_id: str = Depends(current_user)):
    _demo_control_access(user_id)
    try:
        return get_entry_pause(connect, user_id, EXNESS_DEMO_ACCOUNT_ID)
    except (JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo entry control unavailable.') from None


@app.post('/api/exness/demo/entry-control')
def update_demo_entry_control(data: DemoEntryControlInput, user_id: str = Depends(current_user)):
    _demo_control_access(user_id)
    try:
        return set_entry_pause(connect, user_id, EXNESS_DEMO_ACCOUNT_ID, data.paused)
    except (JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo entry control unavailable. Manage positions at Exness.') from None


class DemoRecoveryInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    operation_id: str = Field(min_length=1, max_length=20, pattern=r'^[0-9]{1,20}$')


@app.post('/api/exness/demo/orders/{request_id}/recover')
def recover_demo_operation(request_id: str, data: DemoRecoveryInput, user_id: str = Depends(current_user)):
    _demo_trading_access(user_id)
    try:
        return recover_with_operation_id(connect, _demo_trading_client(), user_id, request_id, data.operation_id)
    except JournalError:
        raise HTTPException(409, 'Recovery evidence did not match the unresolved request; no state was changed.') from None
    except (ExnessError, psycopg.Error):
        raise HTTPException(503, 'Broker verification unavailable. No state was changed; manage exposure in Exness.') from None


def _customer_demo_order_access(request, *, mutate=False, throttle=True):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if mutate and CUSTOMER_DEMO_TRADING_ENABLED != 'true':
        raise HTTPException(404, 'Customer demo trading unavailable')
    if throttle:
        return True
    return False


def _with_customer_demo_client(owner, operation):
    key = load_vault_key(PIPLAB_BROKER_VAULT_KEY)
    def use(gateway, account, api_key, private_key):
        return operation(DemoTradingClient(gateway, account, api_key, private_key))
    return use_demo_order_connection(connect, key, owner, use)


@app.post('/api/customer/exness/demo/orders')
def customer_demo_order(data: DemoOrderRequest, request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request, mutate=True)
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        request_id, values = _validated_demo_order(data)
        return _with_customer_demo_client(user_id, lambda client: submit_demo_order(connect, client, user_id, request_id, values))
    except (ValueError, InvalidOperation, ExnessError):
        raise HTTPException(400, 'Invalid demo request or configuration.') from None
    except JournalError:
        raise HTTPException(409, 'Duplicate or unresolved demo operation. Check history and reconcile before retrying.') from None
    except (VaultError, psycopg.Error):
        raise HTTPException(503, 'Demo order unavailable. Check operation history before retrying.') from None


@app.get('/api/customer/exness/demo/orders')
def customer_demo_orders(request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request, throttle=False)
    try:
        return {'items': _with_customer_demo_client(user_id, lambda client: recent_demo_orders(connect, user_id, client.account_id))}
    except (VaultError, ExnessError, JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo operation history unavailable.') from None


@app.post('/api/customer/exness/demo/orders/{request_id}/refresh')
def customer_demo_order_refresh(request_id: str, request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request)
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return _with_customer_demo_client(user_id, lambda client: refresh_demo_order(connect, client, user_id, request_id))
    except JournalError:
        raise HTTPException(404, 'Demo operation not found or status changed.') from None
    except (VaultError, ExnessError, psycopg.Error):
        raise HTTPException(503, 'Status unavailable. Do not submit a replacement until reconciled.') from None


@app.post('/api/customer/exness/demo/orders/{request_id}/recover')
def customer_demo_order_recover(request_id: str, data: DemoRecoveryInput, request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request)
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return _with_customer_demo_client(user_id, lambda client: recover_with_operation_id(connect, client, user_id, request_id, data.operation_id))
    except JournalError:
        raise HTTPException(409, 'Recovery evidence did not match; no state was changed.') from None
    except (VaultError, ExnessError, psycopg.Error):
        raise HTTPException(503, 'Recovery unavailable. Manage exposure in Exness.') from None


@app.get('/api/customer/exness/demo/entry-control')
def customer_demo_control_get(request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request, throttle=False)
    try:
        return _with_customer_demo_client(user_id, lambda client: get_entry_pause(connect, user_id, client.account_id))
    except (VaultError, ExnessError, JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo entry control unavailable.') from None


@app.post('/api/customer/exness/demo/entry-control')
def customer_demo_control_set(data: DemoEntryControlInput, request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request, throttle=False)
    try:
        return _with_customer_demo_client(user_id, lambda client: set_entry_pause(connect, user_id, client.account_id, data.paused))
    except (VaultError, ExnessError, JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo entry control unavailable. Manage exposure at Exness.') from None


class CustomerDemoEntryLimitsInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    max_volume: str = Field(min_length=1, max_length=21)
    daily_entry_limit: int = Field(ge=1, le=10)


@app.get('/api/customer/exness/demo/entry-limits')
def customer_demo_limits_get(request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request, throttle=False)
    try:
        return _with_customer_demo_client(user_id, lambda client: get_entry_limits(connect, user_id, client.account_id))
    except (VaultError, ExnessError, JournalError, psycopg.Error):
        raise HTTPException(503, 'Demo entry limits unavailable.') from None


@app.put('/api/customer/exness/demo/entry-limits')
def customer_demo_limits_set(data: CustomerDemoEntryLimitsInput, request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request, throttle=False)
    try:
        return _with_customer_demo_client(user_id, lambda client: set_entry_limits(connect, user_id, client.account_id, data.max_volume, data.daily_entry_limit))
    except JournalError:
        raise HTTPException(400, 'Invalid or unavailable demo entry limits.') from None
    except (VaultError, ExnessError, psycopg.Error):
        raise HTTPException(503, 'Demo entry limits unavailable.') from None


@app.post('/api/customer/exness/demo/snapshot')
def customer_demo_snapshot(request: Request, user_id: str = Depends(current_user)):
    _customer_demo_order_access(request)
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return _with_customer_demo_client(user_id, lambda client: client.snapshot())
    except (VaultError, ExnessError, psycopg.Error):
        raise HTTPException(503, 'Demo snapshot unavailable.') from None


class CustomerLiveOrderRequest(DemoOrderRequest):
    confirm_real_money: bool
    confirm_account_id: str = Field(min_length=1, max_length=20, pattern=r'^[0-9]{1,20}$')


class CustomerLiveControlInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    paused: bool
    confirm_real_money: bool = False
    confirm_account_id: str | None = Field(default=None, min_length=1, max_length=20, pattern=r'^[0-9]{1,20}$')


def _customer_live_access(request, *, mutate=False):
    _customer_exness_access()
    if request.url.scheme != 'https':
        raise HTTPException(400, 'A secure HTTPS connection is required.')
    if mutate and CUSTOMER_LIVE_TRADING_ENABLED != 'true':
        raise HTTPException(404, 'Real trading unavailable.')


def _with_customer_live_client(owner, operation, expected_account=None):
    key = load_vault_key(PIPLAB_BROKER_VAULT_KEY)
    def use(gateway, account, api_key, private_key):
        if expected_account is not None and expected_account != account:
            raise LiveJournalError('Account confirmation does not match')
        return operation(LiveTradingClient(gateway,account,api_key,private_key))
    return use_live_order_connection(connect, key, owner, use)


@app.post('/api/customer/exness/live/orders')
def customer_live_order(data: CustomerLiveOrderRequest, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request, mutate=True)
    if data.confirm_real_money is not True:
        raise HTTPException(422, 'Real-money confirmation required.')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        parsed=DemoOrderRequest(**data.model_dump(exclude={'confirm_real_money','confirm_account_id'}))
        request_id,values=_validated_demo_order(parsed)
        return _with_customer_live_client(user_id,lambda client:submit_live_order(connect,client,user_id,request_id,values),expected_account=data.confirm_account_id)
    except (ValueError, InvalidOperation, ExnessError):
        raise HTTPException(400, 'Invalid real-account request.') from None
    except LiveJournalError:
        raise HTTPException(409, 'Real request blocked: check entry pause, limits and unresolved operations.') from None
    except (VaultError,psycopg.Error):
        raise HTTPException(503, 'Real request unavailable. Check history and Exness before any retry.') from None


@app.get('/api/customer/exness/live/orders')
def customer_live_orders(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    try:
        return {'items':_with_customer_live_client(user_id,lambda client:recent_live_orders(connect,user_id,client.account_id))}
    except (VaultError,ExnessError,LiveJournalError,psycopg.Error):
        raise HTTPException(503, 'Real operation history unavailable.') from None


@app.post('/api/customer/exness/live/orders/{request_id}/refresh')
def customer_live_refresh(request_id: str, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    throttle_exness_check(redis_client,RATE_LIMIT_SECRET,user_id)
    try:
        return _with_customer_live_client(user_id,lambda client:refresh_live_order(connect,client,user_id,request_id))
    except LiveJournalError:
        raise HTTPException(409, 'Real operation unavailable or correlation failed.') from None
    except (VaultError,ExnessError,psycopg.Error):
        raise HTTPException(503, 'Status unavailable. Do not blindly retry; manage exposure in Exness.') from None


@app.post('/api/customer/exness/live/orders/{request_id}/recover')
def customer_live_recover(request_id: str, data: DemoRecoveryInput, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    throttle_exness_check(redis_client,RATE_LIMIT_SECRET,user_id)
    try:
        return _with_customer_live_client(user_id,lambda client:recover_live_order(connect,client,user_id,request_id,data.operation_id))
    except LiveJournalError:
        raise HTTPException(409, 'Recovery evidence did not match; no state changed.') from None
    except (VaultError,ExnessError,psycopg.Error):
        raise HTTPException(503, 'Real operation recovery unavailable. Manage exposure in Exness.') from None


@app.get('/api/customer/exness/live/entry-control')
def customer_live_control_get(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    try:
        return _with_customer_live_client(user_id,lambda client:live_entry_control(connect,user_id,client.account_id))
    except (VaultError,ExnessError,LiveJournalError,psycopg.Error):
        raise HTTPException(503, 'Real entry control unavailable.') from None


@app.post('/api/customer/exness/live/entry-control')
def customer_live_control_set(data: CustomerLiveControlInput, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request,mutate=not data.paused)
    if not data.paused and (not data.confirm_real_money or data.confirm_account_id is None):
        raise HTTPException(422, 'Real-money confirmation required to resume entries.')
    try:
        return _with_customer_live_client(user_id,lambda client:live_entry_control(connect,user_id,client.account_id,data.paused),expected_account=None if data.paused else data.confirm_account_id)
    except (VaultError,ExnessError,LiveJournalError,psycopg.Error):
        raise HTTPException(503, 'Real entry control unavailable. Manage exposure at Exness.') from None


@app.post('/api/customer/exness/live/emergency-pause')
def customer_live_emergency_pause(request: Request, user_id: str = Depends(current_user)):
    """Pause future PipLab entries first, then best-effort broker snapshot.

    This is NOT a broker kill switch: it never cancels/closes exposure and
    cannot stop an already-reserved or in-flight request.
    """
    _customer_live_access(request)
    try:
        _with_customer_live_client(user_id, lambda client: live_entry_control(connect,user_id,client.account_id,True))
    except (VaultError, ExnessError, LiveJournalError, psycopg.Error):
        raise HTTPException(503, 'Could not pause PipLab entries. Manage exposure directly at Exness.') from None
    snapshot = None
    try:
        throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
        snapshot = _with_customer_live_client(user_id, lambda client: client.snapshot())
    except (HTTPException, VaultError, ExnessError, LiveJournalError, psycopg.Error):
        pass
    return {'entries_paused': True, 'snapshot': snapshot,
            'message': 'Only new PipLab entries are paused. In-flight orders may continue; no broker orders or positions were closed. Manage exposure directly in Exness.'}


class EmergencyActionInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str = Field(min_length=36, max_length=36)
    account_id: str = Field(min_length=1, max_length=20, pattern=r'^[0-9]{1,20}$')
    kind: str = Field(min_length=5, max_length=6)
    target_id: str = Field(min_length=1, max_length=20, pattern=r'^[0-9]{1,20}$')
    confirm_real_emergency: bool

@app.post('/api/customer/exness/live/emergency-operations')
def customer_live_emergency_action(data: EmergencyActionInput, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    if CUSTOMER_LIVE_EMERGENCY_ENABLED != 'true':raise HTTPException(404, 'Emergency actions unavailable.')
    if data.confirm_real_emergency is not True:raise HTTPException(422, 'Explicit confirmation required.')
    throttle_exness_check(redis_client,RATE_LIMIT_SECRET,user_id)
    try:
        return _with_customer_live_client(user_id,lambda client:submit_emergency(connect,client,user_id,data.request_id,data.kind,data.target_id),expected_account=data.account_id)
    except LiveJournalError:raise HTTPException(409,'Emergency action blocked or unresolved. Manage exposure directly at Exness.') from None
    except (VaultError,ExnessError,psycopg.Error):raise HTTPException(503,'Emergency action unavailable. Manage exposure directly at Exness.') from None

@app.get('/api/customer/exness/live/emergency-operations')
def customer_live_emergency_history(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    try:return {'items':_with_customer_live_client(user_id,lambda client:recent_emergency(connect,user_id,client.account_id))}
    except (VaultError,ExnessError,LiveJournalError,psycopg.Error):raise HTTPException(503,'Emergency history unavailable.') from None

@app.post('/api/customer/exness/live/emergency-operations/{request_id}/refresh')
def customer_live_emergency_refresh(request_id: str, data: DemoRecoveryInput, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    throttle_exness_check(redis_client,RATE_LIMIT_SECRET,user_id)
    try:return _with_customer_live_client(user_id,lambda client:refresh_emergency(connect,client,user_id,request_id,data.operation_id))
    except LiveJournalError:raise HTTPException(409,'Emergency correlation failed; manage exposure directly at Exness.') from None
    except (VaultError,ExnessError,psycopg.Error):raise HTTPException(503,'Emergency status unavailable; manage exposure directly at Exness.') from None


class CustomerLiveAutoInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    account_id: str = Field(min_length=1, max_length=20, pattern=r'^[0-9]{1,20}$')
    instrument: str = Field(min_length=1, max_length=11, pattern=r'^[A-Za-z0-9._-]+$')
    timeframe: str = Field(min_length=2, max_length=3)
    side: str = Field(min_length=3, max_length=4)
    stop_loss_price: str = Field(min_length=1, max_length=21)
    take_profit_price: str = Field(min_length=1, max_length=21)
    confirm_one_real_order: bool

@app.get('/api/customer/exness/live/automation')
def customer_live_automation_status(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    try:return live_auto_status(connect,user_id)
    except psycopg.Error:raise HTTPException(503, 'Real automation unavailable.') from None

@app.post('/api/customer/exness/live/automation/arm')
def customer_live_automation_arm(data: CustomerLiveAutoInput, request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request,mutate=True)
    if CUSTOMER_LIVE_AUTO_ENABLED != 'true':raise HTTPException(404, 'Real automation unavailable.')
    if data.confirm_one_real_order is not True:raise HTTPException(422, 'Explicit real-money confirmation required.')
    throttle_exness_check(redis_client,RATE_LIMIT_SECRET,user_id)
    try:return arm_live_auto(connect,user_id,data.account_id,data.instrument,data.timeframe,data.side,data.stop_loss_price,data.take_profit_price)
    except LiveAutoError:raise HTTPException(409, 'Real automation blocked. Check account, pause, parameters and active authorizations.') from None
    except psycopg.Error:raise HTTPException(503, 'Real automation unavailable.') from None

@app.post('/api/customer/exness/live/automation/stop')
def customer_live_automation_stop(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    try:return stop_live_auto(connect,user_id)
    except psycopg.Error:raise HTTPException(503, 'Stop unavailable. Manage exposure at Exness.') from None


@app.get('/api/customer/exness/live/risk-monitor')
def customer_live_risk_monitor_status(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    try:
        with connect() as conn:
            row=conn.execute("""SELECT m.last_status,m.last_check,(m.connection_revision=c.connection_revision),
                   (m.last_check>=clock_timestamp()-interval '3 minutes')
                   FROM bot.customer_exness_connections c LEFT JOIN bot.live_risk_monitor m ON m.owner_id=c.owner_id
                   WHERE c.owner_id=%s AND c.environment='live'""",(user_id,)).fetchone()
        if not row or row[2] is not True:return {'status':'not_observed','last_check':None,'recent':False}
        return {'status':row[0], 'last_check':row[1].isoformat() if row[1] else None,'recent':row[3] is True}
    except psycopg.Error:raise HTTPException(503,'Risk monitor status unavailable.') from None


@app.post('/api/customer/exness/live/snapshot')
def customer_live_snapshot(request: Request, user_id: str = Depends(current_user)):
    _customer_live_access(request)
    throttle_exness_check(redis_client,RATE_LIMIT_SECRET,user_id)
    try:
        return _with_customer_live_client(user_id,lambda client:client.snapshot())
    except (VaultError,ExnessError,psycopg.Error):
        raise HTTPException(503, 'Real snapshot unavailable.') from None


@app.post('/api/exness/live/check')
def exness_live_check(user_id: str = Depends(current_user)):
    if EXNESS_LIVE_READ_ENABLED != 'true' or user_id != EXNESS_LIVE_OWNER_ID:
        raise HTTPException(404, 'Live account read-only access unavailable')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        check_live_read_only(EXNESS_LIVE_GATEWAY_URL, EXNESS_LIVE_ACCOUNT_ID, EXNESS_LIVE_API_KEY, EXNESS_LIVE_PRIVATE_KEY)
    except ExnessError:
        raise HTTPException(503, 'Exness live account check failed.') from None
    return {'status': 'live_verified', 'trading_enabled': False, 'message': 'Real account verified for read-only access; trading is disabled.'}


@app.post('/api/exness/live/deals')
def exness_live_deals(user_id: str = Depends(current_user)):
    if EXNESS_LIVE_READ_ENABLED != 'true' or user_id != EXNESS_LIVE_OWNER_ID:
        raise HTTPException(404, 'Live account read-only access unavailable')
    throttle_exness_check(redis_client, RATE_LIMIT_SECRET, user_id)
    try:
        return read_live_deals(EXNESS_LIVE_GATEWAY_URL, EXNESS_LIVE_ACCOUNT_ID, EXNESS_LIVE_API_KEY, EXNESS_LIVE_PRIVATE_KEY)
    except ExnessError:
        raise HTTPException(503, 'Exness live account history unavailable.') from None


@app.get('/api/market/metadata')
def market_metadata():
    return public_metadata(cache_redis_client)


@app.get('/api/billing')
def billing(user_id: str = Depends(current_user)):
    return {'enabled': False, 'message': 'Billing is not configured; no payments are accepted.'}


@app.get('/')
@app.get('/login')
def index():
    return FileResponse(ROOT / 'static/index.html')


@app.get('/fonts/{font}')
def font_file(font: str):
    if font not in ('geist-sans.woff2', 'geist-mono.woff2'):
        raise HTTPException(404, 'Not found')
    return FileResponse(ROOT / 'static' / 'fonts' / font, media_type='font/woff2')


@app.get('/{asset}')
def static(asset: str):
    if asset not in ('app.js', 'style.css'):
        raise HTTPException(404, 'Not found')
    return FileResponse(ROOT / 'static' / asset)
