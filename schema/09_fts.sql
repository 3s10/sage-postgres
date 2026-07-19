-- 09_fts.sql
-- Full-text search support for hybrid retrieval (NapMem Phase 1).
-- Generated column: to_tsvector with an explicit config is IMMUTABLE, which is
-- what makes GENERATED ALWAYS legal here. 'english' matches the corpus language.
-- left(text, 65536) is belt-and-braces: StoreRequest.text is already capped.

ALTER TABLE facts
    ADD COLUMN IF NOT EXISTS text_tsv tsvector
    GENERATED ALWAYS AS (to_tsvector('english', left(text, 65536))) STORED;

CREATE INDEX IF NOT EXISTS idx_facts_tsv ON facts USING GIN (text_tsv);
