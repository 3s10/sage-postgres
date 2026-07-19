-- 10_records.sql
-- Typed memory records + provenance + worker checkpoint (NapMem Phase 2b).

-- 1. Widen the fact_type CHECK: keep every existing value, add the paper's
--    event/preference/instruction taxonomy. The inline CHECK in 03_semantic.sql
--    auto-names as facts_fact_type_check.
ALTER TABLE facts DROP CONSTRAINT IF EXISTS facts_fact_type_check;
ALTER TABLE facts ADD CONSTRAINT facts_fact_type_check CHECK (fact_type IN (
    'agent_memory', 'user_profile', 'evidence', 'concept', 'document',
    'fact', 'event', 'preference', 'instruction'
));

-- 2. Provenance + reconciliation lifecycle. Superseded facts are never
--    deleted: they drop out of retrieval (status filter) but keep pointing
--    at their replacement, so every automated merge/update is reversible.
ALTER TABLE facts ADD COLUMN IF NOT EXISTS source_message_ids UUID[] NOT NULL DEFAULT '{}';
ALTER TABLE facts ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'superseded'));
ALTER TABLE facts ADD COLUMN IF NOT EXISTS superseded_by UUID NULL REFERENCES facts(id);

CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(profile_id, status);

-- 3. Consolidation worker checkpoint: one row per profile, advanced in the
--    same transaction as the writes it describes (crash-safe resume).
CREATE TABLE IF NOT EXISTS consolidation_state (
    profile_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    last_message_created_at TIMESTAMPTZ NOT NULL DEFAULT 'epoch',
    records_since_topic_update INT NOT NULL DEFAULT 0,
    records_since_profile_update INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE consolidation_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE consolidation_state FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS consolidation_state_rls ON consolidation_state;
CREATE POLICY consolidation_state_rls ON consolidation_state FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);
