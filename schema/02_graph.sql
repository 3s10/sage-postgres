-- 02_graph.sql
-- LEGACY / QUARANTINED: NapMem does not use nodes/edges. Tables remain for
-- optional v1 migrate (--include-graph) and historical data. No runtime API
-- reads or writes this store; deletion is a separate decision.

-- Graph store: nodes and edges with RLS.

CREATE TABLE IF NOT EXISTS nodes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id TEXT,                      -- original SQLite ID for idempotent migration
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    node_type TEXT NOT NULL CHECK (node_type IN ('entity', 'concept', 'event', 'document')),
    label TEXT NOT NULL,
    properties JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(id, profile_id),              -- REQUIRED for composite FK from edges
    UNIQUE(source_id, profile_id)
);

CREATE TABLE IF NOT EXISTS edges (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id TEXT,                      -- original SQLite ID
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    from_node_id UUID NOT NULL,          -- renamed from source_node_id for clarity
    to_node_id UUID NOT NULL,            -- renamed from target_node_id for clarity
    edge_type TEXT NOT NULL,
    weight REAL DEFAULT 1.0 CHECK (weight >= 0.0 AND weight <= 1.0),
    properties JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- Composite FKs enforce: edge nodes must belong to same tenant
    FOREIGN KEY (from_node_id, profile_id) REFERENCES nodes(id, profile_id) ON DELETE CASCADE,
    FOREIGN KEY (to_node_id, profile_id) REFERENCES nodes(id, profile_id) ON DELETE CASCADE,
    UNIQUE(source_id, profile_id)
);
ALTER TABLE nodes ENABLE ROW LEVEL SECURITY;
ALTER TABLE nodes FORCE ROW LEVEL SECURITY;
ALTER TABLE edges ENABLE ROW LEVEL SECURITY;
ALTER TABLE edges FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS nodes_rls ON nodes;
CREATE POLICY nodes_rls ON nodes FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

DROP POLICY IF EXISTS edges_rls ON edges;
CREATE POLICY edges_rls ON edges FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

CREATE INDEX IF NOT EXISTS idx_nodes_profile ON nodes(profile_id);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(profile_id, node_type);
CREATE INDEX IF NOT EXISTS idx_nodes_source ON nodes(source_id, profile_id);
CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_node_id);
CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_node_id);
CREATE INDEX IF NOT EXISTS idx_edges_profile ON edges(profile_id);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source_id, profile_id);
