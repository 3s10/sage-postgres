-- 08_retention.sql
-- Optional per-fact expiry to bound unbounded memory growth (Fable review M-5).
-- Additive and opt-in: expires_at defaults NULL, so nothing expires until a
-- caller sets it. Deleting a fact cascades to its embedding via the composite FK.

ALTER TABLE facts ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

COMMENT ON COLUMN facts.expires_at IS
    'Optional expiry. NULL = keep forever. Rows past this are removed by prune_expired_facts().';

-- Partial index: only rows that actually have an expiry are indexed, so the
-- prune scan stays cheap regardless of how many NULL (permanent) facts exist.
CREATE INDEX IF NOT EXISTS idx_facts_expires_at
    ON facts (profile_id, expires_at)
    WHERE expires_at IS NOT NULL;

-- Per-tenant prune. Runs inside the caller's RLS context (app.current_profile_id
-- must be set for the current transaction, exactly as the app's db_transaction()
-- does), so it only ever deletes the current tenant's expired rows — it relies on
-- RLS for scoping rather than any BYPASSRLS privilege. Returns the row count.
-- Embeddings are removed automatically by ON DELETE CASCADE.
CREATE OR REPLACE FUNCTION prune_expired_facts()
RETURNS BIGINT AS $$
DECLARE
    deleted BIGINT;
BEGIN
    DELETE FROM facts
    WHERE expires_at IS NOT NULL
      AND expires_at < NOW();
    GET DIAGNOSTICS deleted = ROW_COUNT;
    RETURN deleted;
END;
$$ LANGUAGE plpgsql
SET search_path = public, pg_temp;

COMMENT ON FUNCTION prune_expired_facts() IS
    'Delete this tenant''s expired facts (RLS-scoped). Call within a transaction '
    'that has set app.current_profile_id. An operator iterates profiles and calls '
    'this per tenant on a schedule (cron/pg_cron/systemd timer).';

-- sage_app runs entirely inside per-tenant transactions, so it may prune its own
-- tenant's expired rows. (07_roles.sql revokes blanket EXECUTE; grant explicitly.)
GRANT EXECUTE ON FUNCTION prune_expired_facts() TO sage_app;
