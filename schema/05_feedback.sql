-- 05_feedback.sql
-- Feedback store with RLS.

CREATE TABLE IF NOT EXISTS feedback (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    fact_id UUID,
    conversation_id UUID,
    message_id UUID,
    query TEXT NOT NULL,
    expected_result TEXT,
    actual_result TEXT,
    rating INTEGER CHECK (rating >= 1 AND rating <= 5),
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (fact_id, profile_id) REFERENCES facts(id, profile_id) ON DELETE SET NULL,
    FOREIGN KEY (conversation_id, profile_id) REFERENCES conversations(id, profile_id) ON DELETE SET NULL,
    FOREIGN KEY (message_id, profile_id) REFERENCES messages(id, profile_id) ON DELETE SET NULL
);

ALTER TABLE feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE feedback FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS feedback_rls ON feedback;
CREATE POLICY feedback_rls ON feedback FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

CREATE INDEX IF NOT EXISTS idx_feedback_profile ON feedback(profile_id);
CREATE INDEX IF NOT EXISTS idx_feedback_fact ON feedback(fact_id, profile_id) WHERE fact_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_feedback_conv ON feedback(conversation_id, profile_id) WHERE conversation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_feedback_msg ON feedback(message_id, profile_id) WHERE message_id IS NOT NULL;
