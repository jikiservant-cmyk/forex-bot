"""Najiki notification verification only. Does not accept money or grant access."""
import hashlib
import hmac
import re
import time


def verify_najiki_notification(secret: str, body: bytes, timestamp: str, signature: str, *, now_ms: int | None = None) -> bool:
    """Verify Najiki's exact t=<unix milliseconds>,v=<sha256 hex> contract."""
    if not secret or not isinstance(body, bytes) or not re.fullmatch(r'[1-9][0-9]{0,15}', timestamp or ''):
        return False
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if abs(now_ms - int(timestamp)) > 300_000:
        return False
    digest = hmac.new(secret.encode('utf-8'), timestamp.encode('ascii') + b'.' + body, hashlib.sha256).hexdigest()
    if not isinstance(signature, str) or not re.fullmatch(r't=[1-9][0-9]{0,15},v=[0-9a-f]{64}', signature):
        return False
    return hmac.compare_digest(f't={timestamp},v={digest}', signature)
