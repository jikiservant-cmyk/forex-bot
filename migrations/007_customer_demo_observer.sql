-- Demo-only read-only observation schedule. It cannot authorize orders.
CREATE TABLE bot.customer_demo_observers (
    owner_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    connection_revision uuid NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    next_run timestamptz NOT NULL DEFAULT now(),
    last_run timestamptz,
    last_status text NOT NULL DEFAULT 'not_run' CHECK (last_status IN ('not_run','ok','unavailable','connection_changed')),
    last_signal text CHECK (last_signal IN ('bullish','bearish','neutral')),
    last_candle timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX customer_demo_observers_due ON bot.customer_demo_observers (next_run) WHERE enabled;
ALTER TABLE bot.customer_demo_observers ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.customer_demo_observers FROM PUBLIC, anon, authenticated;
