-- Demo-only account entry gate. Does not modify or close broker exposure.
CREATE TABLE bot.demo_entry_controls (
    account_id text PRIMARY KEY CHECK (account_id ~ '^[0-9]{1,20}$'),
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    entries_paused boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bot.demo_entry_control_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id text NOT NULL REFERENCES bot.demo_entry_controls(account_id),
    owner_id uuid NOT NULL REFERENCES auth.users(id),
    entries_paused boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE bot.demo_entry_controls ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.demo_entry_control_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bot.demo_entry_controls, bot.demo_entry_control_events FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE bot.demo_entry_control_events_id_seq FROM PUBLIC, anon, authenticated;
