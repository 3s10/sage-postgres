-- 17_active_retrieval.sql
-- Keep ANN search on active facts only (NapMem supersede lifecycle).
--
-- A denormalized ``active`` flag on fact_embeddings_384 lets Postgres build a
-- *partial* HNSW index. Without it, superseded embeddings still compete in the
-- ANN candidate set and are only filtered after the join to facts.status.

ALTER TABLE fact_embeddings_384
    ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;

-- Backfill from facts.status (idempotent).
UPDATE fact_embeddings_384 fe
SET active = (f.status = 'active')
FROM facts f
WHERE fe.fact_id = f.id AND fe.profile_id = f.profile_id
  AND fe.active IS DISTINCT FROM (f.status = 'active');

CREATE OR REPLACE FUNCTION sage_sync_embedding_active()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status THEN
        UPDATE fact_embeddings_384
        SET active = (NEW.status = 'active'), updated_at = NOW()
        WHERE fact_id = NEW.id AND profile_id = NEW.profile_id;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_facts_sync_embedding_active ON facts;
CREATE TRIGGER trg_facts_sync_embedding_active
    AFTER UPDATE OF status ON facts
    FOR EACH ROW
    EXECUTE FUNCTION sage_sync_embedding_active();

-- Partial HNSW: only active rows. Existing full index remains for rollback;
-- queries that filter ``fe.active`` can use this one.
CREATE INDEX IF NOT EXISTS idx_fact_embeddings_384_hnsw_active
    ON fact_embeddings_384
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64)
    WHERE active;

-- Hot filters for unfiltered typed retrieval.
CREATE INDEX IF NOT EXISTS idx_facts_active_type
    ON facts (profile_id, fact_type)
    WHERE status = 'active';
