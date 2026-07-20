# Fix R-S5: Block remote LLM URLs by default

**Issue ID:** R-S5  
**Branch:** `fix/llm-url-local-guard`

## Problem

The consolidation worker sends episodic message text to `SAGE_LLM_URL`. A typo
pointing at a cloud API would exfiltrate user content.

## Fix

`assert_llm_url_allowed()` in `sage_llm.py` — allow loopback/private hosts only.
Set `SAGE_LLM_ALLOW_REMOTE=1` to override (document in RUNBOOK).

## Verify

```bash
PYTHONPATH=src pytest tests/test_sage_llm.py -q
```
