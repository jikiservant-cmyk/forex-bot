"""One bounded batch of opt-in one-shot REAL strategy authorizations."""
import os
import sys
import psycopg
from brokers.customer_vault import load_vault_key,VaultError
from brokers.customer_live_auto import run_batch

def main():
    if any(os.getenv(flag) != 'true' for flag in ('CUSTOMER_EXNESS_ENABLED','CUSTOMER_LIVE_TRADING_ENABLED','CUSTOMER_LIVE_AUTO_ENABLED','CUSTOMER_LIVE_AUTO_WORKER_ENABLED')):
        print('Real automation disabled.',file=sys.stderr);return 2
    try:
        key=load_vault_key(os.environ['PIPLAB_BROKER_VAULT_KEY']);dsn=os.environ['DATABASE_URL']
        if not dsn:raise ValueError
        result=run_batch(lambda:psycopg.connect(dsn,connect_timeout=10),key)
    except (KeyError,ValueError,VaultError,psycopg.Error):
        print('Real automation unavailable. Check Exness and operation history.',file=sys.stderr);return 1
    print(f'Real automation processed {len(result)} authorizations; check operation history.')
    return 0

if __name__=='__main__':sys.exit(main())
