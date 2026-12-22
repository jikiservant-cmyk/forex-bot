"""Run a single bounded batch of read-only demo operation status checks."""
import os
import sys
import psycopg
from brokers.customer_vault import load_vault_key, VaultError
from brokers.demo_reconciliation import run_batch


def main():
    if os.getenv('CUSTOMER_EXNESS_ENABLED') != 'true' or os.getenv('CUSTOMER_DEMO_RECONCILE_WORKER_ENABLED') != 'true':
        print('Demo reconciliation disabled.', file=sys.stderr);return 2
    try:
        key=load_vault_key(os.getenv('PIPLAB_BROKER_VAULT_KEY',''))
        dsn=os.environ['DATABASE_URL']
        if not dsn:raise ValueError
        result=run_batch(lambda:psycopg.connect(dsn,connect_timeout=10),key)
    except (KeyError,ValueError,VaultError,psycopg.Error):
        print('Demo reconciliation unavailable; inspect the journal and Exness.',file=sys.stderr);return 1
    print(f'Demo reconciliation batch checked: {len(result)}; no orders submitted.')
    return 0

if __name__=='__main__':sys.exit(main())
