-- 03_semantic.sql
-- Semantic store: facts and embeddings with HNSW index.

CREATE TABLE IF NOT EXISTS facts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id TEXT,                      -- original hash or ID for idempotency
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    fact_type TEXT NOT NULL CHECK (fact_type IN ('agent_memory', 'user_profile', 'evidence', 'concept', 'document')),
    text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    source TEXT,
    confidence REAL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(profile_id, text_hash)
);

-- Enable composite FK: facts must have UNIQUE(id, profile_id)
-- No ADD CONSTRAINT IF NOT EXISTS in Postgres; guard for re-runs
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'facts_unique_id_profile' AND conrelid = 'facts'::regclass
    ) THEN
        ALTER TABLE facts ADD CONSTRAINT facts_unique_id_profile
            UNIQUE(id, profile_id);
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS fact_embeddings_384 (
    fact_id UUID NOT NULL,
    profile_id UUID NOT NULL,
    embedding VECTOR(384) NOT NULL,
    model_version TEXT NOT NULL DEFAULT 'all-MiniLM-L6-v2',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (fact_id, profile_id),
    FOREIGN KEY (fact_id, profile_id) REFERENCES facts(id, profile_id) ON DELETE CASCADE
);

ALTER TABLE facts ENABLE ROW LEVEL SECURITY;
ALTER TABLE facts FORCE ROW LEVEL SECURITY;
ALTER TABLE fact_embeddings_384 ENABLE ROW LEVEL SECURITY;
ALTER TABLE fact_embeddings_384 FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS facts_rls ON facts;
CREATE POLICY facts_rls ON facts FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

DROP POLICY IF EXISTS fact_embeddings_384_rls ON fact_embeddings_384;
CREATE POLICY fact_embeddings_384_rls ON fact_embeddings_384 FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

CREATE INDEX IF NOT EXISTS idx_facts_profile ON facts(profile_id);
CREATE INDEX IF NOT EXISTS idx_facts_type ON facts(profile_id, fact_type);
CREATE INDEX IF NOT EXISTS idx_facts_hash ON facts(profile_id, text_hash);

CREATE INDEX IF NOT EXISTS idx_fact_embeddings_384_hnsw ON fact_embeddings_384
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_fact_embeddings_profile ON fact_embeddings_384(profile_id);
