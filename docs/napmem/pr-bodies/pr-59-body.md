## Summary

- Fail closed at import when `SAGE_ENV=production` and operator sets PII off, embedding verify off, or non-loopback bind
- Reject `budget_chars=0` on `/memory/context` in production (DoS/exfil backstop)
- Add `tests/test_production_guards.py` and implementer doc `docs/napmem/pr-r8-s1-production-guards.md`

## Motivation

R8 adversarial review found three misconfigs that only logged warnings. Production should refuse to start or serve unsafe requests.

## Test plan

- [ ] `PYTHONPATH=src python -m pytest tests/test_production_guards.py -q`
- [ ] Existing suite still green: `python -m pytest tests/test_context_budget.py -q`
- [ ] Deploy script: with `SAGE_ENV=production` and valid `.env`, server starts on loopback
