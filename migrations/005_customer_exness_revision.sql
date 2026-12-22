-- Connection identity for detecting stale cursors after reconnect/replacement.
ALTER TABLE bot.customer_exness_connections
    ADD COLUMN connection_revision uuid NOT NULL DEFAULT gen_random_uuid();
