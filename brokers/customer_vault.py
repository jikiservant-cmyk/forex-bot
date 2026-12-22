"""Experimental server-side Exness credential vault; not a managed KMS.

Ciphertext is bound to owner, environment, account and gateway. No credential
is returned by the API. Store the master key outside this database and backups.
"""
import base64
import binascii
import json
import os
import re
from uuid import UUID
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from brokers.exness_demo import ExnessError, load_private_key, trusted_origin


class VaultError(Exception):
    pass


def load_vault_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}=?', value):
        raise VaultError('Invalid vault key')
    try:
        key = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    except (ValueError, binascii.Error):
        raise VaultError('Invalid vault key') from None
    if len(key) != 32 or base64.urlsafe_b64encode(key).rstrip(b'=').decode() != value.rstrip('='):
        raise VaultError('Invalid vault key')
    return key


def _identity(owner_id, environment, account_id, gateway):
    try:
        if not isinstance(owner_id, str) or str(UUID(owner_id)) != owner_id:
            raise ValueError
        if environment not in ('demo', 'live') or not isinstance(account_id, str) or not re.fullmatch(r'[0-9]{1,20}', account_id) or int(account_id) > 2**64 - 1:
            raise ValueError
        origin = trusted_origin(gateway)
        if origin != gateway:
            raise ValueError
        return json.dumps(['piplab-exness-v1', owner_id, environment, account_id, gateway], separators=(',', ':')).encode()
    except (ValueError, ExnessError, TypeError, AttributeError):
        raise VaultError('Invalid connection identity') from None


def seal(key, owner_id, environment, account_id, gateway, api_key, private_key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise VaultError('Invalid vault key')
    aad = _identity(owner_id, environment, account_id, gateway)
    try:
        if not isinstance(api_key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', api_key) or not isinstance(private_key, str) or len(private_key) > 4096:
            raise ValueError
        load_private_key(private_key)
    except (ValueError, ExnessError, TypeError):
        raise VaultError('Invalid Exness credentials') from None
    raw = json.dumps({'api_key': api_key, 'private_key': private_key}, separators=(',', ':')).encode()
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, raw, aad)


def unseal(key, owner_id, environment, account_id, gateway, ciphertext):
    if not isinstance(key, bytes) or len(key) != 32:
        raise VaultError('Invalid vault key')
    aad = _identity(owner_id, environment, account_id, gateway)
    try:
        if not isinstance(ciphertext, bytes) or not 29 <= len(ciphertext) <= 8192:
            raise ValueError
        raw = AESGCM(key).decrypt(ciphertext[:12], ciphertext[12:], aad)
        obj = json.loads(raw)
        if not isinstance(obj, dict) or set(obj) != {'api_key', 'private_key'} or any(not isinstance(v, str) for v in obj.values()):
            raise ValueError
        return obj
    except (InvalidTag, ValueError, TypeError, UnicodeDecodeError):
        raise VaultError('Credentials unavailable') from None
