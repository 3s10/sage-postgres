-- 11_tracks.sql
-- Topic tracks + profile doc (NapMem Phase 3).

CREATE TABLE IF NOT EXISTS topic_tracks (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,                       -- short ("OpenScan trays", "GRC pipeline")
    summary TEXT NOT NULL DEFAULT '',          -- 1-3 sentences; what listings show
    narrative TEXT NOT NULL DEFAULT '',        -- evolving story; <= 4000 chars (worker-enforced)
    record_ids UUID[] NOT NULL DEFAULT '{}',   -- provenance: supporting fact ids
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'merged')),
    merged_into UUID NULL REFERENCES topic_tracks(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_tracks_profile ON topic_tracks(profile_id, status);

ALTER TABLE topic_tracks ENABLE ROW LEVEL SECURITY;
ALTER TABLE topic_tracks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS topic_tracks_rls ON topic_tracks;
CREATE POLICY topic_tracks_rls ON topic_tracks FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

-- Profile doc lives on the tenant row: one per profile by definition.
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS profile_doc TEXT NOT NULL DEFAULT '';
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS profile_doc_updated_at TIMESTAMPTZ NULL;
