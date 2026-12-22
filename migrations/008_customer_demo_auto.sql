-- One-shot demo automation authorization, independent from observation mode.
CREATE TABLE bot.customer_demo_auto (
    owner_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    connection_revision uuid NOT NULL,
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
    request_id uuid,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX customer_demo_auto_due ON bot.customer_demo_auto (next_run) WHERE armed;
ALTER TABLE bot.customer_demo_auto ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.customer_demo_auto FROM PUBLIC, anon, authenticated;
