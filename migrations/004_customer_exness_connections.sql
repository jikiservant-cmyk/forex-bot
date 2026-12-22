-- Encrypted customer Exness metadata; credentials and all bot objects stay in bot.
CREATE TABLE bot.customer_exness_connections (
    owner_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    environment text NOT NULL CHECK (environment IN ('demo','live')),
    account_id text NOT NULL CHECK (account_id ~ '^[0-9]{1,20}$'),
    gateway text NOT NULL CHECK (length(gateway) BETWEEN 1 AND 255),
    credential_ciphertext bytea NOT NULL CHECK (octet_length(credential_ciphertext) BETWEEN 29 AND 8192),
    key_version integer NOT NULL CHECK (key_version = 1),
    verified_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id, environment)
);
ALTER TABLE bot.customer_exness_connections ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.customer_exness_connections FROM PUBLIC, anon, authenticated;
