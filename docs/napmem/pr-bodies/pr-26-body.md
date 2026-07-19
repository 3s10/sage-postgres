## Summary

Fixes **R-S5 / S-M2**: consolidation worker refuses public LLM URLs by default.

## Problem (with example)

The worker sends raw user/assistant message text to `SAGE_LLM_URL`. A misconfigured URL (e.g. `https://api.openai.com/...`) would exfiltrate episodic PII to a cloud API.

## Fix

Add `assert_llm_url_allowed()` in `sage_llm.py`:
- Allow loopback, localhost, private IP ranges
- Reject public hosts unless `SAGE_LLM_ALLOW_REMOTE=1`

Called at start of every `chat_json()` invocation.

## Files changed

| File | Change |
|---|---|
| `src/sage_llm.py` | URL validation helper + call site |
| `tests/test_sage_llm.py` | Tests for blocked/allowed URLs |

## How to verify (junior dev)

```bash
git checkout fix/llm-url-local-guard
$env:PYTHONPATH = "src"
python -m pytest tests/test_sage_llm.py -v
```

**Manual:**

```bash
SAGE_LLM_URL=https://api.openai.com/v1/chat/completions SAGE_LLM_MODEL=x python -c "from sage_llm import chat_json" 
# Expect LlmError without SAGE_LLM_ALLOW_REMOTE=1
```

## Definition of done

- [ ] Public URL blocked by default
- [ ] `SAGE_LLM_ALLOW_REMOTE=1` opt-out works
- [ ] Local URLs (`127.0.0.1`, private ranges) still work
- [ ] Document opt-out in RUNBOOK (follow-up or #32)

## Related docs

- [`docs/napmem/pr-r-s5-llm-url-guard.md`](docs/napmem/pr-r-s5-llm-url-guard.md)
