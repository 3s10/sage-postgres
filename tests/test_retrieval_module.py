"""R7-C5: sage_retrieval extraction.

Two jobs:

1. Prove the module imports and works with **no environment set** — that is the
   whole point of the extraction, and it is only true as long as nobody adds
   module-level config to `sage_retrieval`. `test_imports_without_any_env`
   fails the moment someone does.
2. Prove the aliases re-exported from `sage_mcp_server` are the *same objects*,
   so the ~20 existing call sites and the older tests cannot silently diverge
   from the extracted implementations.

Behavioural coverage of RRF fusion itself lives in `tests/test_hybrid_search.py`,
which this PR repoints at `sage_retrieval`. It is not duplicated here.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")
sys.path.insert(0, SRC)

import sage_retrieval  # noqa: E402


class TestEnvironmentFreedom:
    def test_imports_without_any_env(self):
        """A fresh interpreter with SAGE_* stripped must import this module.

        Run as a subprocess because import side effects only happen once per
        process — by the time this test body runs, the module is already
        imported and a monkeypatched environment would prove nothing.

        If this fails, someone added module-level configuration to
        sage_retrieval and undid the reason the module exists.
        """
        env = {k: v for k, v in os.environ.items() if not k.startswith("SAGE_")}
        env["PYTHONPATH"] = SRC
        # Keep the interpreter's own required vars on Windows (SYSTEMROOT etc.
        # are already preserved above; only SAGE_* is stripped).
        result = subprocess.run(
            [sys.executable, "-c", "import sage_retrieval; print(sage_retrieval.RRF_K)"],
            env=env, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "60"

    def test_flags_are_read_per_call_not_at_import(self, monkeypatch):
        # Ops flip these without a restart; a value captured at import would
        # make the flag a lie until the next deploy.
        monkeypatch.setenv("SAGE_HYBRID_SEARCH", "on")
        assert sage_retrieval.hybrid_enabled() is True
        monkeypatch.setenv("SAGE_HYBRID_SEARCH", "off")
        assert sage_retrieval.hybrid_enabled() is False

    def test_flag_parsing_is_case_and_whitespace_tolerant(self, monkeypatch):
        monkeypatch.setenv("SAGE_EXCLUDE_LEGACY", "  ON  ")
        assert sage_retrieval.exclude_legacy() is True

    def test_unset_flags_defaults(self, monkeypatch):
        monkeypatch.delenv("SAGE_HYBRID_SEARCH", raising=False)
        monkeypatch.delenv("SAGE_EXCLUDE_LEGACY", raising=False)
        assert sage_retrieval.hybrid_enabled() is False
        # Phase 2c: exclude legacy turn blobs by default
        assert sage_retrieval.exclude_legacy() is True

    def test_exclude_legacy_can_be_disabled(self, monkeypatch):
        monkeypatch.setenv("SAGE_EXCLUDE_LEGACY", "off")
        assert sage_retrieval.exclude_legacy() is False


class TestReExportIdentity:
    """The server's private aliases must BE the extracted functions."""

    @pytest.mark.parametrize("alias,original", [
        ("_similarity_score", "similarity_score"),
        ("_hybrid_enabled", "hybrid_enabled"),
        ("_exclude_legacy", "exclude_legacy"),
        ("_fact_conditions", "fact_conditions"),
        ("_tune_hnsw_ef_search", "tune_hnsw_ef_search"),
        ("_vector_rows", "vector_rows"),
        ("_keyword_rows", "keyword_rows"),
        ("_rrf_merge", "rrf_merge"),
        ("_hybrid_pool_k", "hybrid_pool_k"),
    ])
    def test_alias_is_the_same_object(self, alias, original):
        os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")
        import sage_mcp_server

        assert getattr(sage_mcp_server, alias) is getattr(sage_retrieval, original)

    def test_rrf_k_constant_is_shared(self):
        os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")
        import sage_mcp_server

        assert sage_mcp_server.RRF_K == sage_retrieval.RRF_K == 60


class TestSimilarityScore:
    def test_zero_distance_is_perfect_similarity(self):
        assert sage_retrieval.similarity_score(0.0) == 1.0

    def test_clamps_at_zero_for_opposed_vectors(self):
        # pgvector cosine distance runs to 2.0; 1 - 2.0 would be negative, and
        # a negative similarity would sort below "no result at all".
        assert sage_retrieval.similarity_score(2.0) == 0.0

    def test_midpoint(self):
        assert sage_retrieval.similarity_score(0.4) == pytest.approx(0.6)


class TestHybridPoolK:
    def test_pools_deeper_than_top_k(self):
        # A doc ranked 12th in one arm and 15th in the other should be able to
        # win; it cannot if each arm only reports its top 5.
        assert sage_retrieval.hybrid_pool_k(5) == 20

    def test_capped_at_the_api_contract(self):
        assert sage_retrieval.hybrid_pool_k(50) == 50
        assert sage_retrieval.hybrid_pool_k(20) == 50


@pytest.mark.asyncio
async def test_parallel_hybrid_arms_uses_both_paths(monkeypatch):
    calls = []

    async def fake_vector(conn, embedding, fact_type, limit):
        calls.append("vector")
        return [{"id": "v", "text": "v", "distance": 0.1, "fact_type": "fact", "source": "t"}]

    async def fake_keyword(conn, query_text, fact_type, limit):
        calls.append("keyword")
        return [{"id": "k", "text": "k", "distance": None, "fact_type": "fact", "source": "t"}]

    async def fake_tune(conn, top_k):
        return None

    async def fake_set_tenant(conn, profile_id):
        return None

    class _Tx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _Conn:
        def transaction(self):
            return _Tx()

    class _Pool:
        def acquire(self):
            class _CM:
                async def __aenter__(self_inner):
                    return _Conn()

                async def __aexit__(self_inner, *args):
                    return False

            return _CM()

    monkeypatch.setattr(sage_retrieval, "vector_rows", fake_vector)
    monkeypatch.setattr(sage_retrieval, "keyword_rows", fake_keyword)
    monkeypatch.setattr(sage_retrieval, "tune_hnsw_ef_search", fake_tune)
    monkeypatch.setattr(sage_retrieval, "set_tenant", fake_set_tenant)

    vec, kw = await sage_retrieval.parallel_hybrid_arms(
        _Pool(),
        "00000000-0000-4000-8000-000000000001",
        embedding=[0.0] * 384,
        query_text="hello",
        fact_type=None,
        pool_k=10,
    )
    assert {c for c in calls} == {"vector", "keyword"}
    assert vec[0]["id"] == "v" and kw[0]["id"] == "k"


class TestFactConditions:
    def test_always_filters_to_active(self):
        assert "f.status = 'active'" in sage_retrieval.fact_conditions(None, [])

    def test_appends_bound_param_and_references_it_positionally(self):
        class _FT:
            value = "preference"

        params: list = ["existing"]
        sql = sage_retrieval.fact_conditions(_FT(), params)
        assert params == ["existing", "preference"]
        assert "f.fact_type = $2" in sql

    def test_legacy_exclusion_only_applies_without_an_explicit_type(self, monkeypatch):
        # An explicit fact_type='agent_memory' request must still return them.
        monkeypatch.setenv("SAGE_EXCLUDE_LEGACY", "on")

        class _FT:
            value = "agent_memory"

        assert "<> 'agent_memory'" not in sage_retrieval.fact_conditions(_FT(), [])
        assert "<> 'agent_memory'" in sage_retrieval.fact_conditions(None, [])
