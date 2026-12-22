-- All application objects belong to bot. No objects or policies are added to public.
CREATE SCHEMA IF NOT EXISTS bot;
REVOKE ALL ON SCHEMA bot FROM PUBLIC, anon, authenticated;

-- A workspace is owned by a Supabase Auth user; the initial model is one per user.
CREATE TABLE bot.workspaces (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_id uuid NOT NULL UNIQUE REFERENCES auth.users(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bot.replays (
  workspace_id uuid PRIMARY KEY REFERENCES bot.workspaces(id) ON DELETE CASCADE,
  state jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bot.audit_events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  workspace_id uuid NOT NULL REFERENCES bot.workspaces(id) ON DELETE CASCADE,
  action text NOT NULL CHECK (length(action) BETWEEN 1 AND 80),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX bot_audit_workspace_created_idx ON bot.audit_events(workspace_id, created_at DESC);
-- Billing is deliberately disabled until the Najiki account, product catalog,
-- settlement verification and operational controls have been configured.
CREATE TABLE bot.billing_events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  workspace_id uuid NOT NULL REFERENCES bot.workspaces(id) ON DELETE CASCADE,
  provider text NOT NULL CHECK (provider = 'najiki'),
  provider_reference text NOT NULL,
  status text NOT NULL CHECK (status IN ('pending', 'success', 'failed')),
  amount_minor bigint NOT NULL CHECK (amount_minor > 0),
  currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (provider, provider_reference)
);
ALTER TABLE bot.workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.replays ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE bot.billing_events ENABLE ROW LEVEL SECURITY;
-- No browser role receives direct privileges: the server authenticates every
-- request and scopes all SQL by the verified user. Deny by default under RLS.
REVOKE ALL ON ALL TABLES IN SCHEMA bot FROM PUBLIC, anon, authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA bot FROM PUBLIC, anon, authenticated;
