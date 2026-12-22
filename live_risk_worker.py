"""Run one opt-in bounded batch of real-account risk observations."""
import os
import sys
import psycopg
from brokers.customer_vault import load_vault_key,VaultError
from brokers.live_risk_monitor import run_batch

def main():
    if any(os.getenv(flag)!='true' for flag in ('CUSTOMER_EXNESS_ENABLED','CUSTOMER_LIVE_RISK_WORKER_ENABLED')):
        print('Real risk monitoring disabled.',file=sys.stderr);return 2
    try:
        key=load_vault_key(os.environ['PIPLAB_BROKER_VAULT_KEY']);dsn=os.environ['DATABASE_URL']
        if not dsn:raise ValueError
        result=run_batch(lambda:psycopg.connect(dsn,connect_timeout=10),key)
    except (KeyError,ValueError,VaultError,psycopg.Error):
        print('Real risk monitoring unavailable; manage exposure at Exness.',file=sys.stderr);return 1
    print(f'Real risk snapshots processed: {len(result)}. Verify worker scheduling and broker exposure independently.')
    return 0
if __name__=='__main__':sys.exit(main())
