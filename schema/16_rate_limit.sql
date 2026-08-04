-- 16_rate_limit.sql
-- Shared sliding-window rate limit hits for multi-replica SAGE deployments (R8-S4).
-- Not tenant data: bucket_key is opaque (e.g. pid:<uuid>, authfail:<ip>).
-- ponytail: Postgres instead of Redis — already deployed, no new dependency.

CREATE TABLE IF NOT EXISTS rate_limit_hits (
    bucket_key TEXT NOT NULL,
    hit_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_rate_limit_hits_bucket_time
    ON rate_limit_hits (bucket_key, hit_at DESC);

COMMENT ON TABLE rate_limit_hits IS
    'Sliding-window rate limit events when SAGE_RATE_LIMIT_BACKEND=postgres';

GRANT SELECT, INSERT, DELETE ON rate_limit_hits TO sage_app;
