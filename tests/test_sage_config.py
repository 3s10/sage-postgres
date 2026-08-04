"""Production guards in sage_config (R8-S1)."""
from __future__ import annotations

import pytest

from pii_guard import PiiPolicy
from sage_config import assert_production_config, validate_workers


class TestProductionStartupGuards:
    def test_development_is_noop(self):
        assert_production_config(sage_env="development", pii_policy=PiiPolicy.OFF)

    def test_production_rejects_pii_off(self):
        with pytest.raises(SystemExit, match="SAGE_PII_POLICY=off"):
            assert_production_config(
                sage_env="production",
                pii_policy=PiiPolicy.OFF,
                sage_host="127.0.0.1",
            )

    def test_production_rejects_verify_off(self):
        with pytest.raises(SystemExit, match="SAGE_VERIFY_STORE_EMBEDDINGS=off"):
            assert_production_config(
                sage_env="production",
                pii_policy=PiiPolicy.REJECT,
                sage_host="127.0.0.1",
                verify_store_embeddings="off",
            )

    def test_production_rejects_non_loopback_bind(self):
        with pytest.raises(SystemExit, match="SAGE_HOST"):
            assert_production_config(
                sage_env="production",
                pii_policy=PiiPolicy.REJECT,
                sage_host="0.0.0.0",
            )

    def test_production_accepts_safe_defaults(self):
        assert_production_config(
            sage_env="production",
            pii_policy=PiiPolicy.REJECT,
            sage_host="127.0.0.1",
            verify_store_embeddings="",
        )


class TestValidateWorkers:
    def test_single_worker_memory_ok(self):
        validate_workers(sage_workers=1, rate_limit_backend="memory")

    def test_multi_worker_requires_postgres(self):
        with pytest.raises(SystemExit, match="SAGE_RATE_LIMIT_BACKEND=postgres"):
            validate_workers(sage_workers=4, rate_limit_backend="memory")

    def test_multi_worker_postgres_ok(self):
        validate_workers(sage_workers=4, rate_limit_backend="postgres")
