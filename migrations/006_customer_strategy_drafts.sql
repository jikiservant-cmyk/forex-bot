-- A research draft is not an authorization to trade and cannot enable execution.
CREATE TABLE bot.customer_strategy_drafts (
    owner_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    connection_revision uuid NOT NULL,
    instrument text NOT NULL CHECK (instrument ~ '^[A-Za-z0-9._-]{1,11}$'),
    timeframe text NOT NULL CHECK (timeframe IN ('M5','M15','H1','H4')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE bot.customer_strategy_drafts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.customer_strategy_drafts FROM PUBLIC, anon, authenticated;
