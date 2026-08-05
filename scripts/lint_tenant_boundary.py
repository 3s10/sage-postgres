"""Structural tenant-boundary lint.

Permits direct asyncpg calls (fetch/execute/fetchrow/fetchval/executemany)
only inside an `async with db_transaction(...) as conn` or
`async with tenant_transaction(...) as conn` block.

SQLite calls are always permitted because SQLite is a local staging file,
not the multi-tenant data plane. Chained asyncpg calls such as
`(await pool.acquire()).fetch(...)` are not checked in v1.
"""
import ast
import sys
from pathlib import Path

DB_METHODS = {"fetch", "execute", "fetchrow", "fetchval", "executemany"}
ALLOWED_CM = {"db_transaction", "tenant_transaction", "pool.acquire"}
SQLITE_NAMES = {"sqlite_conn", "cursor"}
SAFE_DB_FUNCTIONS = frozenset({
    "src/sage_db.py::set_tenant",
    # Only called with `conn` from db_transaction; sets transaction-local GUC.
    # Moved to sage_retrieval and de-underscored by R7-C5; this allowlist is
    # keyed by file::function, so a rename here is a lint failure, not a
    # silent pass. That is the intended behaviour — every entry is a promise
    # that a human checked the call sites.
    "src/sage_retrieval.py::tune_hnsw_ef_search",
    # Retrieval arms (NapMem Phase 1): only called with `conn` from a
    # db_transaction block in memory_search / memory_context.
    "src/sage_retrieval.py::vector_rows",
    "src/sage_retrieval.py::keyword_rows",
    # R8/R9 extracts — only called with conn from db_transaction in sage_mcp_server.
    "src/sage_inspect.py::fetch_inspect_data",
    "src/sage_context.py::fetch_context_layers",
    # PR #78: shared fact+embedding upsert — only called with conn from
    # db_transaction in memory_store / memory_batch_store. SQL unchanged from
    # the inline versions it replaces.
    "src/sage_store.py::upsert_fact_with_embedding",
    # PR #75: batch-append helper — only called with conn from db_transaction in
    # append_message / append_messages_batch; FOR UPDATE lock + per-message insert.
    "src/sage_mcp_server.py::_append_messages_in_tx",
})

# Files exempt from the lexical check because they use a different (audited)
# tenancy model than the request path. The consolidation worker holds a
# per-profile advisory lock and calls set_tenant() inside every transaction;
# it connects as sage_app (no BYPASSRLS), so even a missed tenant GUC cannot
# cross tenants — RLS simply returns zero rows. See docs/napmem/phase2_records.md.
SAFE_DB_FILES = frozenset({
    "src/sage_consolidate.py",
    # rate_limit_hits has no profile_id / RLS — opaque bucket_key only (16_rate_limit.sql).
    "src/sage_rate_limit.py",
})


class TenantBoundaryChecker(ast.NodeVisitor):
    """AST visitor flagging raw asyncpg calls on connections not bound by a
    recognized tenant-scoped context manager. Lexical by design: it cannot
    follow conns across function boundaries, hence SAFE_DB_FUNCTIONS/FILES.
    """
    def __init__(self, filename: str):
        """Track per-scope allowed/sqlite variable names and collected findings."""
        self.filename = filename
        self.allowed_names: set[str] = set()
        self.sqlite_names: set[str] = set()
        self.in_safe_function: bool = False
        self.bad: list[str] = []

    def _is_sqlite_target(self, node: ast.AST) -> bool:
        """True when the call target is a known SQLite handle (always allowed —
        SQLite is local staging, not the tenant data plane).
        """
        if isinstance(node, ast.Name):
            return node.id in SQLITE_NAMES or node.id in self.sqlite_names
        if isinstance(node, ast.Attribute):
            return self._is_sqlite_target(node.value)
        return False

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Enter a function scope; suppress findings inside SAFE_DB_FUNCTIONS."""
        old = self.in_safe_function
        qualified = f"{self.filename}::{node.name}"
        self.in_safe_function = qualified in SAFE_DB_FUNCTIONS
        self.generic_visit(node)
        self.in_safe_function = old

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Async twin of visit_FunctionDef."""
        old = self.in_safe_function
        qualified = f"{self.filename}::{node.name}"
        self.in_safe_function = qualified in SAFE_DB_FUNCTIONS
        self.generic_visit(node)
        self.in_safe_function = old

    def visit_Assign(self, node: ast.Assign) -> None:
        # Heuristic: variables assigned from sqlite3.connect(...) or .cursor()
        # are SQLite staging handles.
        """Learn SQLite handle names from sqlite3.connect()/.cursor() assigns."""
        if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
            if node.value.func.attr == "connect" and isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == "sqlite3":
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.sqlite_names.add(target.id)
            if node.value.func.attr == "cursor":
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.sqlite_names.add(target.id)
        self.generic_visit(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        """Add `as` targets of recognized context managers (db_transaction,
        tenant_transaction, pool.acquire) to the allowed set for the block.
        """
        new_allowed = set(self.allowed_names)
        new_sqlite = set(self.sqlite_names)
        for item in node.items:
            cm = item.context_expr
            if isinstance(cm, ast.Call) and isinstance(cm.func, ast.Name) and cm.func.id in ALLOWED_CM:
                if isinstance(item.optional_vars, ast.Name):
                    new_allowed.add(item.optional_vars.id)
            if (
                isinstance(cm, ast.Call)
                and isinstance(cm.func, ast.Attribute)
                and cm.func.attr == "acquire"
                and isinstance(cm.func.value, ast.Name)
                and cm.func.value.id in {"pool", "get_pool"}
                and isinstance(item.optional_vars, ast.Name)
            ):
                new_allowed.add(item.optional_vars.id)
            if (
                isinstance(cm, ast.Call)
                and isinstance(cm.func, ast.Attribute)
                and cm.func.attr == "connect"
                and isinstance(cm.func.value, ast.Name)
                and cm.func.value.id == "sqlite3"
                and isinstance(item.optional_vars, ast.Name)
            ):
                new_sqlite.add(item.optional_vars.id)
        old_allowed = self.allowed_names
        old_sqlite = self.sqlite_names
        self.allowed_names = new_allowed
        self.sqlite_names = new_sqlite
        for stmt in node.body:
            self.visit(stmt)
        self.allowed_names = old_allowed
        self.sqlite_names = old_sqlite

    def visit_Call(self, node: ast.Call) -> None:
        """Flag DB-method calls whose target variable is not currently allowed."""
        if isinstance(node.func, ast.Attribute) and node.func.attr in DB_METHODS:
            if self.filename in SAFE_DB_FILES:
                return
            if self._is_sqlite_target(node.func.value):
                return
            if self.in_safe_function:
                return
            if isinstance(node.func.value, ast.Name) and node.func.value.id not in self.allowed_names:
                self.bad.append(
                    f"{self.filename}:{node.lineno} {node.func.value.id}.{node.func.attr}() outside tenant transaction"
                )
        self.generic_visit(node)


def main() -> int:
    """Lint every src/*.py; print findings; exit 1 when any exist."""
    print("WARN: chained DB calls (e.g., (await pool.acquire()).fetch) are not checked in v1")
    bad: list[str] = []
    for p in Path("src").rglob("*.py"):
        tree = ast.parse(p.read_text())
        # normalize so Windows dev machines match CI (allowlists use "/")
        checker = TenantBoundaryChecker(str(p).replace("\\", "/"))
        for stmt in tree.body:
            checker.visit(stmt)
        bad.extend(checker.bad)
    for line in bad:
        print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
