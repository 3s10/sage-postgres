## Summary

Fixes **R3-R1**: malformed reconcile LLM verdicts no longer create duplicate facts.

## What changed

| File | Change |
|---|---|
| `src/sage_consolidate.py` | `update`/`merge`/unknown malformed verdicts → `"skipped"` |
| `tests/test_consolidate_unit.py` | Two new unit tests |
| `docs/napmem/pr-r3-r1-reconcile-malformed.md` | Junior dev walkthrough |

## How to verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py -v
```

## Definition of done

- [ ] Malformed `update` without `target_id` → skipped, no DB write
- [ ] Unknown action → skipped, no DB write
- [ ] All consolidate unit tests pass

## Related docs

- [`docs/napmem/pr-r3-r1-reconcile-malformed.md`](docs/napmem/pr-r3-r1-reconcile-malformed.md)
