"""Worker/backend validation in sage_config (R8-S4 prep)."""
from __future__ import annotations

import pytest

from sage_config import validate_workers


class TestValidateWorkers:
    def test_single_worker_memory_ok(self):
        validate_workers(sage_workers=1, rate_limit_backend="memory")

    def test_multi_worker_requires_postgres(self):
        with pytest.raises(SystemExit, match="SAGE_RATE_LIMIT_BACKEND=postgres"):
            validate_workers(sage_workers=4, rate_limit_backend="memory")

    def test_multi_worker_postgres_ok(self):
        validate_workers(sage_workers=4, rate_limit_backend="postgres")
