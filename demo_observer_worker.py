"""One bounded batch of demo-only observations. Invoke externally, not an order worker."""
import os
import sys
import psycopg
from brokers.customer_vault import load_vault_key, VaultError
from brokers.customer_observer import run_batch


def main():
    if os.getenv('CUSTOMER_EXNESS_ENABLED') != 'true' or os.getenv('CUSTOMER_DEMO_OBSERVER_WORKER_ENABLED') != 'true':
        print('Demo observer disabled.', file=sys.stderr)
        return 2
    try:
        key = load_vault_key(os.getenv('PIPLAB_BROKER_VAULT_KEY', ''))
        dsn = os.environ['DATABASE_URL']
        if not dsn:
            raise ValueError
        result = run_batch(lambda: psycopg.connect(dsn, connect_timeout=10), key)
    except (KeyError, VaultError, ValueError, psycopg.Error):
        print('Demo observer unavailable.', file=sys.stderr)
        return 1
    # Only aggregate counts; never log owners, credentials or broker responses.
    print(f'Demo observation batch processed: {len(result)}; orders submitted: 0')
    return 0


if __name__ == '__main__':
    sys.exit(main())
