# Fix R3-S1: Untrusted-data framing in memory prefetch

**Issue ID:** R3-S1  
**Branch:** `fix/memory-context-untrusted-framing`

## Problem

Retrieved fact text is injected into the agent prompt without indicating it is untrusted data. Stored content can hijack agent behavior (memory poisoning).

## Fix

Prefix the `## SAGE Memory Context` block with an explicit untrusted-data disclaimer.

## Verify

```bash
python -m pytest tests/test_prefetch_budget.py::test_memory_context_marks_untrusted_data -q
```

## Definition of done

- [ ] Prefetch block includes untrusted-data disclaimer when facts present
- [ ] No disclaimer-only block when no facts pass the floor
- [ ] `test_memory_context_marks_untrusted_data` passes
