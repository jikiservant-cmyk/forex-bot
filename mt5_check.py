"""Check a quote from an already signed-in local MT5 demo terminal (Windows only)."""
import argparse
from datetime import datetime, timezone
import sys

from brokers.mt5_demo import MT5ProbeError, inspect_demo_quote


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--terminal', required=True, help='Full path to the broker MT5 terminal executable')
    parser.add_argument('--login', required=True, type=int, help='Expected DEMO account number')
    parser.add_argument('--server', required=True, help='Exact broker demo server name')
    parser.add_argument('--symbol', default='EURUSD', help='Exact broker symbol, including suffix')
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.exit(2, 'MT5 diagnostic requires Windows and the broker MT5 terminal.\n')
    try:
        import MetaTrader5 as mt5
    except ImportError:
        parser.exit(2, 'Install MetaTrader5 for the Windows Python environment first.\n')
    try:
        quote = inspect_demo_quote(mt5, terminal_path=args.terminal, login=args.login, server=args.server, symbol=args.symbol)
    except MT5ProbeError as error:
        parser.exit(1, f'Diagnostic failed: {error}\n')
    timestamp = datetime.fromtimestamp(quote.timestamp_ms / 1000, tz=timezone.utc).isoformat()
    print(f'Demo connection verified. {quote.symbol}: bid={quote.bid} ask={quote.ask} at {timestamp}')
    print('Read-only check: no order was submitted. The web dashboard is not connected to MT5.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
