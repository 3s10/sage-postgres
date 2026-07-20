# Fix R3-S6: WARNING when SAGE_LLM_ALLOW_REMOTE=1

**Issue ID:** R3-S6  
**Branch:** `fix/llm-remote-guard-warning`

## Fix

Log WARNING once when remote LLM override is active.

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_sage_llm.py::test_remote_allow_logs_warning_once -q
```

## Definition of done

- [ ] First `chat_json` with `SAGE_LLM_ALLOW_REMOTE=1` → one WARNING
- [ ] Second call → no additional WARNING
