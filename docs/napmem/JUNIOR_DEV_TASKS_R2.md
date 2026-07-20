# NapMem Round 2 Tasks — Junior Developer Checklist

> **Full guide:** [`JUNIOR_DEV_FULL_GUIDE_R2.md`](JUNIOR_DEV_FULL_GUIDE_R2.md)  
> **Fix details:** [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md)

Merge **top to bottom**. Each row is one PR.

| # | PR | Branch | Issue | Done |
|---|---|---|---|---|
| 10 | [#23](https://github.com/3s10/sage-postgres/pull/23) | `fix/napmem-schema-grants` | R-S1, R-S2 | [ ] |
| 11 | [#24](https://github.com/3s10/sage-postgres/pull/24) | `fix/stats-profile-storage` | R-S3 | [ ] |
| 12 | [#25](https://github.com/3s10/sage-postgres/pull/25) | `fix/sanitize-tool-errors` | R-S4 | [ ] |
| 13 | [#26](https://github.com/3s10/sage-postgres/pull/26) | `fix/llm-url-local-guard` | R-S5 | [ ] |
| 14 | [#27](https://github.com/3s10/sage-postgres/pull/27) | `fix/embedding-validation-parity` | R-R1 | [ ] |
| 15 | [#28](https://github.com/3s10/sage-postgres/pull/28) | `fix/message-reasoning-max-length` | R-R2 | [ ] |
| 16 | [#29](https://github.com/3s10/sage-postgres/pull/29) | `fix/worker-batch-robustness` | R-R3, R-R4 | [ ] |
| 17 | [#30](https://github.com/3s10/sage-postgres/pull/30) | `fix/hybrid-fts-single-parse` | R-E1 | [ ] |
| 18 | [#31](https://github.com/3s10/sage-postgres/pull/31) | `fix/client-prefetch-warnings` | R-R5 | [ ] |

## Before every PR review

```bash
git fetch origin
git checkout <branch>
$env:PYTHONPATH = "src"   # PowerShell
python -m pytest tests/test_phase0_harness.py -q
```

## After PR #23 merges on production

```bash
# Apply grants migration (safe on live DB — GRANT only)
psql "$SAGE_SCHEMA_DSN" -f schema/14_napmem_grants.sql
```

## PR template (copy into review)

```
## Issue
R-XX — <title>

## What changed
- file: one-line why

## How I tested
<paste pytest output>

## Junior dev checklist
- [ ] verify step from FIX_PLAN_R2.md passes
- [ ] definition of done met
```
