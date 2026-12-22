-- Separate manual live-account journal. No strategy worker uses these tables.
CREATE TABLE bot.live_entry_controls (
    account_id text PRIMARY KEY CHECK (account_id ~ '^[0-9]{1,20}$'),
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    entries_paused boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bot.live_entry_control_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id text NOT NULL REFERENCES bot.live_entry_controls(account_id),
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    entries_paused boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bot.live_order_intents (
    request_id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    account_id text NOT NULL CHECK (account_id ~ '^[0-9]{1,20}$'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    state text NOT NULL CHECK (state IN ('reserved','unknown','acknowledged','pending','confirmed','rejected','failed','preflight_failed')),
    operation_id text CHECK (operation_id IS NULL OR operation_id ~ '^[0-9]{1,20}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX live_order_one_unresolved_per_account ON bot.live_order_intents (account_id)
    WHERE state IN ('reserved','unknown','acknowledged','pending');
CREATE INDEX live_order_owner_created ON bot.live_order_intents (owner_id,created_at DESC);
ALTER TABLE bot.live_entry_controls ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.live_entry_control_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.live_order_intents ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.live_entry_controls, bot.live_entry_control_events, bot.live_order_intents FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE bot.live_entry_control_events_id_seq FROM PUBLIC, anon, authenticated;
