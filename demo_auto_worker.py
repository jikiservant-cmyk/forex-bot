"""One bounded batch of one-shot DEMO strategy authorizations."""
import os
import sys
import psycopg
from brokers.customer_vault import load_vault_key, VaultError
from brokers.customer_demo_auto import run_batch


def main():
    if any(os.getenv(flag) != 'true' for flag in ('CUSTOMER_EXNESS_ENABLED','CUSTOMER_DEMO_TRADING_ENABLED','CUSTOMER_DEMO_AUTO_ENABLED','CUSTOMER_DEMO_AUTO_WORKER_ENABLED')):
        print('Demo automation disabled.', file=sys.stderr);return 2
    try:
        key=load_vault_key(os.getenv('PIPLAB_BROKER_VAULT_KEY',''))
        dsn=os.environ['DATABASE_URL']
        if not dsn:raise ValueError
        result=run_batch(lambda:psycopg.connect(dsn,connect_timeout=10),key)
    except (KeyError, ValueError, VaultError, psycopg.Error):
        print('Demo automation unavailable; check operation history before retrying.',file=sys.stderr);return 1
    print(f'Demo automation batch processed: {len(result)}; check individual journal states for outcomes.')
    return 0

if __name__=='__main__':sys.exit(main())
