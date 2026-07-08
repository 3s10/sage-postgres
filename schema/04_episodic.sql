-- 04_episodic.sql
-- Episodic store: conversations, messages, attachments with RLS.

CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    hermes_session_id TEXT,              -- maps to Hermes sessions.id
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    title TEXT,
    source TEXT NOT NULL DEFAULT 'cli',
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ,
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(id, profile_id),               -- REQUIRED for composite FK from messages/feedback
    UNIQUE(hermes_session_id, profile_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    conversation_id UUID NOT NULL,
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    sequence_number INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    content TEXT,
    tool_call_id TEXT,
    tool_name TEXT,
    tool_calls JSONB,
    token_count INTEGER,
    finish_reason TEXT,
    reasoning TEXT,
    metadata JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(id, profile_id),              -- REQUIRED for composite FK from attachments/feedback
    FOREIGN KEY (conversation_id, profile_id) REFERENCES conversations(id, profile_id) ON DELETE CASCADE,
    UNIQUE(conversation_id, sequence_number)
);

CREATE TABLE IF NOT EXISTS message_attachments (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    message_id UUID NOT NULL,
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    content_type TEXT NOT NULL,
    filename TEXT,
    size_bytes INTEGER,
    sha256 TEXT NOT NULL,
    data BYTEA,
    external_uri TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (message_id, profile_id) REFERENCES messages(id, profile_id) ON DELETE CASCADE,
    UNIQUE(message_id, filename)
);

ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations FORCE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages FORCE ROW LEVEL SECURITY;
ALTER TABLE message_attachments ENABLE ROW LEVEL SECURITY;
ALTER TABLE message_attachments FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS conversations_rls ON conversations;
CREATE POLICY conversations_rls ON conversations FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

DROP POLICY IF EXISTS messages_rls ON messages;
CREATE POLICY messages_rls ON messages FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

DROP POLICY IF EXISTS message_attachments_rls ON message_attachments;
CREATE POLICY message_attachments_rls ON message_attachments FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

CREATE INDEX IF NOT EXISTS idx_conversations_profile ON conversations(profile_id);
CREATE INDEX IF NOT EXISTS idx_conversations_hermes ON conversations(hermes_session_id);
CREATE INDEX IF NOT EXISTS idx_conversations_started ON conversations(profile_id, started_at);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_messages_sequence ON messages(conversation_id, sequence_number);
CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_attachments_message ON message_attachments(message_id);
CREATE INDEX IF NOT EXISTS idx_attachments_sha256 ON message_attachments(sha256);
