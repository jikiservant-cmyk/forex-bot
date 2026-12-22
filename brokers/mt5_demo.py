"""Read-only local MT5 demo diagnostic. Never submits, modifies or cancels orders.

One MT5 terminal is a shared stateful resource. This is a local single-operator
probe, not a multi-tenant service or a gateway for executing trades.
"""
from dataclasses import dataclass
import math
import time


class MT5ProbeError(Exception):
    """A safe, non-sensitive failure suitable for presenting to an operator."""


@dataclass(frozen=True)
class DemoQuote:
    symbol: str
    bid: float
    ask: float
    timestamp_ms: int


def inspect_demo_quote(mt5, *, terminal_path, login, server, symbol, max_age_seconds=30, now_ms=None):
    """Read one quote only after checking the connected account is the expected demo.

    No login credentials are supplied or persisted. The user must already be
    logged into the specified terminal. This function does not expose any MT5
    trading method. A demo check is not an execution safety guarantee.
    """
    if not terminal_path or not isinstance(login, int) or isinstance(login, bool) or login <= 0 or not server or not symbol:
        raise MT5ProbeError('Specify a terminal path, expected account number, server and broker symbol.')
    if not isinstance(max_age_seconds, (int, float)) or isinstance(max_age_seconds, bool) or not 0 < max_age_seconds <= 300:
        raise MT5ProbeError('Maximum quote age must be between 0 and 300 seconds.')
    if len(symbol) > 64 or len(server) > 255 or any(ord(c) < 32 for c in symbol + server):
        raise MT5ProbeError('Invalid server or symbol.')

    try:
        if not mt5.initialize(terminal_path, timeout=10000):
            raise MT5ProbeError('Could not initialize the specified MT5 terminal.')
        def check_account():
            terminal = mt5.terminal_info()
            account = mt5.account_info()
            if terminal is None or not getattr(terminal, 'connected', False) or account is None:
                raise MT5ProbeError('MT5 is not connected to a broker account.')
            if getattr(account, 'trade_mode', None) != mt5.ACCOUNT_TRADE_MODE_DEMO:
                raise MT5ProbeError('Refusing access: the connected account is not a demo account.')
            if getattr(account, 'login', None) != login or getattr(account, 'server', None) != server:
                raise MT5ProbeError('Connected account or server does not match the expected demo account.')
        check_account()
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise MT5ProbeError('No quote is available. Check the exact symbol and Market Watch in MT5.')
        check_account()  # Abort if the terminal switched accounts during the read.
        try:
            bid, ask, timestamp = float(tick.bid), float(tick.ask), int(tick.time_msc)
        except (AttributeError, TypeError, ValueError, OverflowError):
            raise MT5ProbeError('MT5 returned an invalid quote.')
        if not (math.isfinite(bid) and math.isfinite(ask) and 0 < bid <= ask and timestamp > 0):
            raise MT5ProbeError('MT5 returned an invalid quote.')
        current = int(time.time() * 1000) if now_ms is None else now_ms
        age = current - timestamp
        if age < -5000 or age > max_age_seconds * 1000:
            raise MT5ProbeError('Quote is stale or the terminal clock differs from the system clock.')
        return DemoQuote(symbol, bid, ask, timestamp)
    except MT5ProbeError:
        raise
    except Exception:
        # Do not include terminal errors or credentials in logs/output.
        raise MT5ProbeError('MT5 diagnostic failed. Check the terminal and connection.') from None
    finally:
        # Safe even if initialize failed; do not let cleanup mask the result.
        try:
            mt5.shutdown()
        except Exception:
            pass
