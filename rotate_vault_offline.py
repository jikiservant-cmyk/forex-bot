"""Offline maintenance only: stop every app and worker first, then rotate keys.

Read keys from the environment/secret manager, never command-line arguments.
Keep backups and both keys securely until restore and all services are verified.
"""
import os
import sys
import psycopg
from brokers.customer_vault import VaultError, load_vault_key
from brokers.vault_rotation import rotate_all


def main():
    if os.getenv('PIPLAB_VAULT_ROTATION_OFFLINE_CONFIRMED') != 'true':
        print('Rotation disabled: stop all app and worker processes first.', file=sys.stderr)
        return 2
    try:
        old = load_vault_key(os.environ['PIPLAB_BROKER_VAULT_KEY'])
        new = load_vault_key(os.environ['PIPLAB_BROKER_VAULT_NEW_KEY'])
        dsn = os.environ['DATABASE_URL']
        if not dsn: raise ValueError
        count = rotate_all(lambda: psycopg.connect(dsn, connect_timeout=10), old, new)
    except (KeyError, ValueError, VaultError, psycopg.Error):
        print('Rotation failed; transaction rolled back. Verify configuration and backups.', file=sys.stderr)
        return 1
    print(f'Rotated {count} connections. Update all services to the new key before restarting.')
    return 0

if __name__ == '__main__': sys.exit(main())
