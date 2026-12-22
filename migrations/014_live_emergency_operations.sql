-- Explicit, individually confirmed emergency actions; separate from entry barrier.
CREATE TABLE bot.live_emergency_operations (
    request_id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    account_id text NOT NULL CHECK (account_id ~ '^[0-9]{1,20}$'),
    kind text NOT NULL CHECK (kind IN ('cancel','close')),
    target_id text NOT NULL CHECK (target_id ~ '^[0-9]{1,20}$'),
    state text NOT NULL CHECK (state IN ('reserved','unknown','acknowledged','pending','confirmed','rejected','failed','preflight_failed')),
    operation_id text CHECK (operation_id IS NULL OR operation_id ~ '^[0-9]{1,20}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX live_emergency_one_unresolved_per_account ON bot.live_emergency_operations(account_id)
    WHERE state IN ('reserved','unknown','acknowledged','pending');
CREATE INDEX live_emergency_owner_created ON bot.live_emergency_operations(owner_id,created_at DESC);
ALTER TABLE bot.live_emergency_operations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.live_emergency_operations FROM PUBLIC, anon, authenticated;
