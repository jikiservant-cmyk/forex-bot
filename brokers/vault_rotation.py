"""Offline atomic master-key rotation. All app/worker processes MUST be stopped.

This is not managed KMS, credential revocation, or a zero-downtime rotation.
Never log keys, ciphertext, plaintext credentials or SQL parameters.
"""
import hmac
from brokers.customer_vault import VaultError, seal, unseal


def rotate_all(connect, old_key, new_key):
    if not isinstance(old_key, bytes) or not isinstance(new_key, bytes) or len(old_key) != 32 or len(new_key) != 32:
        raise VaultError('Invalid vault keys')
    if hmac.compare_digest(old_key, new_key):
        raise VaultError('New key must differ')
    count = 0
    # Exclusive table lock blocks concurrent DB access while re-encrypting, but
    # does NOT prevent old-key processes resuming afterwards. Stop them first.
    with connect() as conn:
        conn.execute('LOCK TABLE bot.customer_exness_connections IN ACCESS EXCLUSIVE MODE')
        rows = conn.execute('''SELECT owner_id,environment,account_id,gateway,credential_ciphertext,key_version
                               FROM bot.customer_exness_connections ORDER BY owner_id,environment''').fetchall()
        for owner, env, account, gateway, ciphertext, version in rows:
            if version != 1:
                raise VaultError('Unsupported key version')
            owner = str(owner)
            data = unseal(old_key, owner, env, account, gateway, bytes(ciphertext))
            encrypted = seal(new_key, owner, env, account, gateway, data['api_key'], data['private_key'])
            conn.execute('''UPDATE bot.customer_exness_connections SET credential_ciphertext=%s,updated_at=now()
                            WHERE owner_id=%s AND environment=%s''', (encrypted, owner, env))
            count += 1
    return count
