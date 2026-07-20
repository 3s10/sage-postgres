# Doc R3-S3: api_key_hash app-boundary accepted risk

**Issue ID:** R3-S3  
**Branch:** `docs/auth-hash-boundary`

## Problem

Argon2 hashes cross from Postgres into Python for verification.

## This PR

Documents accepted risk + upgrade path in `SECURITY_REVIEW.md`. No code change.

## Definition of done

- [ ] Round 3 S3 section exists in SECURITY_REVIEW
- [ ] Upgrade path lists pg_argon2 / sidecar / short-lived tokens
- [ ] Verify commands documented for junior devs
