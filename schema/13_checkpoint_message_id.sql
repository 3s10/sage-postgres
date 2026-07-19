-- 13_checkpoint_message_id.sql
-- NapMem worker: composite checkpoint (created_at, message_id) for tie-break safety.

ALTER TABLE consolidation_state
    ADD COLUMN IF NOT EXISTS last_message_id UUID NOT NULL
    DEFAULT '00000000-0000-0000-0000-000000000000';

COMMENT ON COLUMN consolidation_state.last_message_id IS
    'Composite cursor with last_message_created_at; avoids skipping messages that share a timestamp.';
