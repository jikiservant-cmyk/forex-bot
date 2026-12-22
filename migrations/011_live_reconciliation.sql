-- Read-only polling schedule. Never infers a reserved/unknown outcome.
CREATE TABLE bot.live_reconcile_schedule (
    request_id uuid PRIMARY KEY REFERENCES bot.live_order_intents(request_id) ON DELETE CASCADE,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 20),
    next_check timestamptz NOT NULL DEFAULT now(),
    last_check timestamptz,
    status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting','pending','unavailable','complete','manual_required'))
);
ALTER TABLE bot.live_reconcile_schedule ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.live_reconcile_schedule FROM PUBLIC, anon, authenticated;
