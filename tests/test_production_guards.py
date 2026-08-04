"""R8-S1: production startup guards and runtime budget_chars=0 rejection."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

from pii_guard import PiiPolicy  # noqa: E402
from sage_config import assert_production_config  # noqa: E402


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


@pytest.mark.skipif(os.environ.get("SAGE_TEST_DSN") is None, reason="requires live DB")
def test_production_rejects_uncapped_context(client, auth_headers, monkeypatch):
    """budget_chars=0 must 400 when SAGE_ENV=production (R8-S1)."""
    monkeypatch.setattr("sage_mcp_server.SAGE_ENV", "production")
    resp = client.post(
        "/api/v1/memory/context",
        headers=auth_headers,
        json={"embedding": [0.1] * 384, "budget_chars": 0},
    )
    assert resp.status_code == 400, resp.text
    assert "budget_chars=0" in resp.json()["detail"]
