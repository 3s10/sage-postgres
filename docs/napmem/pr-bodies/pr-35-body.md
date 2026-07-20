## Summary

Fixes **R3-R3**: episodic sync failures log WARNING once per session (like prefetch).

## Definition of done

- [ ] WARNING on first episodic failure
- [ ] No log spam on subsequent failures
- [ ] `test_episodic_failure_logs_warning_once` passes

## Related docs

- [`docs/napmem/pr-r3-r3-episodic-warnings.md`](docs/napmem/pr-r3-r3-episodic-warnings.md)
