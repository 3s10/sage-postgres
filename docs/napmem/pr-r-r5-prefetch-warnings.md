# Fix R-R5: Log prefetch failures at WARNING

**Issue ID:** R-R5  
**Branch:** `fix/client-prefetch-warnings`

## Problem

Prefetch swallowed all errors silently (DEBUG only). Operators could not tell
"SAGE down" from "no memories."

## Fix

Log once per session at WARNING when prefetch fails; reset flag on new session.

## Verify

```bash
PYTHONPATH=src pytest tests/test_tools_and_profile.py::test_profile_doc_failure_degrades_silently -q
```
