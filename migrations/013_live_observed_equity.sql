-- Observation-based guard, not complete account-wide daily P&L.
CREATE TABLE bot.live_equity_observations (
    account_id text NOT NULL CHECK (account_id ~ '^[0-9]{1,20}$'),
    utc_day date NOT NULL,
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    high_water numeric(30,10) NOT NULL CHECK (high_water > 0),
    last_equity numeric(30,10) NOT NULL CHECK (last_equity > 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(account_id,utc_day)
);
ALTER TABLE bot.live_equity_observations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.live_equity_observations FROM PUBLIC, anon, authenticated;
