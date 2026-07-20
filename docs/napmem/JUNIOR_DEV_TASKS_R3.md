# NapMem Round 3 Tasks — Junior Developer Checklist

> **Full guide:** [`JUNIOR_DEV_FULL_GUIDE_R3.md`](JUNIOR_DEV_FULL_GUIDE_R3.md)  
> **Fix details:** [`FIX_PLAN_R3.md`](FIX_PLAN_R3.md)

Merge **top to bottom**.

| # | PR | Branch | Issue | Done |
|---|---|---|---|---|
| 1 | [#33](https://github.com/3s10/sage-postgres/pull/33) | `fix/reconcile-malformed-skip` | R3-R1 | [ ] |
| 2 | [#34](https://github.com/3s10/sage-postgres/pull/34) | `fix/worker-batch-rollback` | R3-R2 | [ ] |
| 3 | [#35](https://github.com/3s10/sage-postgres/pull/35) | `fix/episodic-sync-warnings` | R3-R3 | [ ] |
| 4 | [#36](https://github.com/3s10/sage-postgres/pull/36) | `fix/get-messages-profile-scope` | R3-R4 | [ ] |
| 5 | [#37](https://github.com/3s10/sage-postgres/pull/37) | `fix/memory-context-untrusted-framing` | R3-S1 | [ ] |
| 6 | [#38](https://github.com/3s10/sage-postgres/pull/38) | `fix/store-embedding-guard` | R3-S2 | [ ] |
| 7 | [#39](https://github.com/3s10/sage-postgres/pull/39) | `docs/auth-hash-boundary` | R3-S3 | [ ] |
| 8 | [#40](https://github.com/3s10/sage-postgres/pull/40) | `docs/sage-env-key-hardening` | R3-S4 | [ ] |
| 9 | [#41](https://github.com/3s10/sage-postgres/pull/41) | `fix/trusted-proxy-xff` | R3-S5 | [ ] |
| 10 | [#42](https://github.com/3s10/sage-postgres/pull/42) | `fix/llm-remote-guard-warning` | R3-S6 | [ ] |
| 11 | [#43](https://github.com/3s10/sage-postgres/pull/43) | `fix/legacy-turn-facts-warning` | R3-P1 | [ ] |
| 12 | [#44](https://github.com/3s10/sage-postgres/pull/44) | `fix/worker-advisory-lock-scope` | R3-P2 | [ ] |
| 13 | [#45](https://github.com/3s10/sage-postgres/pull/45) | `docs/rate-limit-scaling` | R3-P3 | [ ] |
| 14 | [#46](https://github.com/3s10/sage-postgres/pull/46) | `fix/batch-store-chunking` | R3-P4 | [ ] |
| 15 | [#47](https://github.com/3s10/sage-postgres/pull/47) | `fix/stats-storage-complete` | R3-P5 | [ ] |
| 16 | [#48](https://github.com/3s10/sage-postgres/pull/48) | `docs/napmem-review-r3` | doc pack | [ ] |

## Before every PR review

```powershell
git fetch origin
git checkout <branch>
$env:PYTHONPATH = "src"
python -m pytest tests/test_phase0_harness.py -q
```

## PR template

```
## Issue
R3-XX — <title>

## What changed
- file: one-line why

## How I tested
<paste pytest output>

## Junior dev checklist
- [ ] verify step from FIX_PLAN_R3.md passes
- [ ] definition of done met
```
