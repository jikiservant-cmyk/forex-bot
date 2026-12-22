-- PipLab-side DEMO entry caps, not broker-wide exposure or loss limits.
ALTER TABLE bot.demo_entry_controls
    ADD COLUMN max_volume numeric(12,10) NOT NULL DEFAULT 0.10 CHECK (max_volume > 0 AND max_volume <= 0.10),
    ADD COLUMN daily_entry_limit integer NOT NULL DEFAULT 10 CHECK (daily_entry_limit BETWEEN 1 AND 10);
CREATE TABLE bot.demo_entry_limit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id text NOT NULL REFERENCES bot.demo_entry_controls(account_id),
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    max_volume numeric(12,10) NOT NULL CHECK (max_volume > 0 AND max_volume <= 0.10),
    daily_entry_limit integer NOT NULL CHECK (daily_entry_limit BETWEEN 1 AND 10),
    created_at timestamptz NOT NULL DEFAULT now()
);
-- Poll schedule is advisory: it never changes an order state on its own.
CREATE TABLE bot.demo_reconcile_schedule (
    request_id uuid PRIMARY KEY REFERENCES bot.demo_order_intents(request_id) ON DELETE CASCADE,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 20),
    next_check timestamptz NOT NULL DEFAULT now(),
    last_check timestamptz,
    status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting','pending','unavailable','complete','manual_required'))
);
ALTER TABLE bot.demo_entry_limit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.demo_reconcile_schedule ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.demo_entry_limit_events, bot.demo_reconcile_schedule FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE bot.demo_entry_limit_events_id_seq FROM PUBLIC, anon, authenticated;
