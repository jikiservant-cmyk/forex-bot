-- One-shot real-money authorization. Not a continuous automated system.
CREATE TABLE bot.customer_live_auto (
    owner_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    account_id text NOT NULL CHECK (account_id ~ '^[0-9]{1,20}$'),
    connection_revision uuid NOT NULL,
    authorization_id uuid NOT NULL UNIQUE,
    instrument text NOT NULL CHECK (instrument ~ '^[A-Za-z0-9._-]{1,11}$'),
    timeframe text NOT NULL CHECK (timeframe IN ('M5','M15','H1','H4')),
    side text NOT NULL CHECK (side IN ('buy','sell')),
    stop_loss_price text NOT NULL CHECK (length(stop_loss_price) BETWEEN 1 AND 21),
    take_profit_price text NOT NULL CHECK (length(take_profit_price) BETWEEN 1 AND 21),
    armed boolean NOT NULL DEFAULT false,
    next_run timestamptz NOT NULL DEFAULT now(),
    last_candle timestamptz,
    last_signal text CHECK (last_signal IN ('bullish','bearish','neutral')),
    last_status text NOT NULL DEFAULT 'waiting' CHECK (last_status IN ('waiting','attempted','blocked','stopped','stale')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX customer_live_auto_due ON bot.customer_live_auto (next_run) WHERE armed;
ALTER TABLE bot.customer_live_auto ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.customer_live_auto FROM PUBLIC, anon, authenticated;
