-- Tenant-scoped operation identifiers. A request/authorization id is unique per
-- owner, never database-wide: one tenant must not be able to occupy or block
-- another tenant's operation identity in bot.demo_order_intents,
-- bot.live_order_intents or bot.live_emergency_operations.
ALTER TABLE bot.demo_reconcile_schedule DROP CONSTRAINT demo_reconcile_schedule_request_id_fkey;
ALTER TABLE bot.live_reconcile_schedule DROP CONSTRAINT live_reconcile_schedule_request_id_fkey;

ALTER TABLE bot.demo_order_intents DROP CONSTRAINT demo_order_intents_pkey;
ALTER TABLE bot.demo_order_intents ADD PRIMARY KEY (owner_id, request_id);
ALTER TABLE bot.live_order_intents DROP CONSTRAINT live_order_intents_pkey;
ALTER TABLE bot.live_order_intents ADD PRIMARY KEY (owner_id, request_id);
ALTER TABLE bot.live_emergency_operations DROP CONSTRAINT live_emergency_operations_pkey;
ALTER TABLE bot.live_emergency_operations ADD PRIMARY KEY (owner_id, request_id);

-- Reconciliation schedules key on the same tenant-scoped identity.
ALTER TABLE bot.demo_reconcile_schedule ADD COLUMN owner_id uuid REFERENCES auth.users(id);
UPDATE bot.demo_reconcile_schedule s SET owner_id=i.owner_id FROM bot.demo_order_intents i WHERE s.request_id=i.request_id;
ALTER TABLE bot.demo_reconcile_schedule ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE bot.demo_reconcile_schedule DROP CONSTRAINT demo_reconcile_schedule_pkey;
ALTER TABLE bot.demo_reconcile_schedule ADD PRIMARY KEY (owner_id, request_id);
ALTER TABLE bot.demo_reconcile_schedule ADD CONSTRAINT demo_reconcile_schedule_owner_request_fkey
    FOREIGN KEY (owner_id, request_id) REFERENCES bot.demo_order_intents(owner_id, request_id) ON DELETE CASCADE;

ALTER TABLE bot.live_reconcile_schedule ADD COLUMN owner_id uuid REFERENCES auth.users(id);
UPDATE bot.live_reconcile_schedule s SET owner_id=i.owner_id FROM bot.live_order_intents i WHERE s.request_id=i.request_id;
ALTER TABLE bot.live_reconcile_schedule ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE bot.live_reconcile_schedule DROP CONSTRAINT live_reconcile_schedule_pkey;
ALTER TABLE bot.live_reconcile_schedule ADD PRIMARY KEY (owner_id, request_id);
ALTER TABLE bot.live_reconcile_schedule ADD CONSTRAINT live_reconcile_schedule_owner_request_fkey
    FOREIGN KEY (owner_id, request_id) REFERENCES bot.live_order_intents(owner_id, request_id) ON DELETE CASCADE;
