-- Advisory polling state; does not prove a worker is running.
CREATE TABLE bot.live_risk_monitor (
    owner_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    connection_revision uuid NOT NULL,
    next_check timestamptz NOT NULL DEFAULT now(),
    last_check timestamptz,
    last_status text NOT NULL DEFAULT 'waiting' CHECK (last_status IN ('waiting','ok','blocked'))
);
CREATE INDEX live_risk_monitor_due ON bot.live_risk_monitor(next_check);
ALTER TABLE bot.live_risk_monitor ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.live_risk_monitor FROM PUBLIC, anon, authenticated;
