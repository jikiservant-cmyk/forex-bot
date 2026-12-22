-- Demo trading work-in-progress. All application objects remain in bot.
-- This is not a multi-tenant credential vault or permission to trade live.
CREATE TABLE bot.demo_order_intents (
    request_id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    account_id text NOT NULL CHECK (account_id ~ '^[0-9]{1,20}$'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    state text NOT NULL CHECK (state IN ('reserved', 'unknown', 'acknowledged', 'pending', 'confirmed', 'rejected', 'failed', 'preflight_failed')),
    operation_id text CHECK (operation_id IS NULL OR operation_id ~ '^[0-9]{1,20}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- Fail closed after a crash, timeout or ambiguous broker response. Do not
-- submit another request on this account until the earlier result is reconciled.
CREATE UNIQUE INDEX demo_order_one_unresolved_per_account ON bot.demo_order_intents (account_id)
    WHERE state IN ('reserved', 'unknown', 'acknowledged', 'pending');
CREATE INDEX demo_order_owner_created ON bot.demo_order_intents (owner_id, created_at DESC);
ALTER TABLE bot.demo_order_intents ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.demo_order_intents FROM PUBLIC, anon, authenticated;
