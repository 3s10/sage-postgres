#!/usr/bin/env python3
"""Verify Hermes MemoryProvider contract for NapMem Phase 0 / Phase 4.

Inspects SagePostgresMemoryProvider source without importing Hermes at runtime.
Optionally loads MemoryProvider base when --hermes-agent-path is set.
"""
from __future__ import annotations

import argparse
import ast
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROVIDER_PATH = ROOT / "client" / "hermes" / "memory_provider" / "__init__.py"

REQUIRED_METHODS = (
    "initialize",
    "prefetch",
    "sync_turn",
    "get_tool_schemas",
    "shutdown",
    "system_prompt_block",
    "is_available",
)

PHASE4_DISPATCH_CANDIDATES = (
    "handle_tool_call",
    "execute_tool",
    "run_tool",
    "handle_tool",
    "dispatch_tool",
)


def _class_methods(path: Path, class_name: str) -> set[str]:
    """Method names defined on a class node (AST, no import needed)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {
                n.name
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
    return set()


def _try_load_base(hermes_path: Path | None):
    """Locate and parse the Hermes MemoryProvider base class source."""
    if hermes_path is None or not hermes_path.is_dir():
        return None
    if str(hermes_path) not in sys.path:
        sys.path.insert(0, str(hermes_path))
    try:
        from agent.memory_provider import MemoryProvider  # type: ignore
        return MemoryProvider
    except ImportError:
        return None


def main() -> int:
    """Compare the Hermes base-class hooks against our provider's methods;
    print PASS/PARTIAL/FAIL for the Phase 4 dispatch contract.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--hermes-agent-path", type=Path, default=None)
    args = parser.parse_args()

    methods = _class_methods(PROVIDER_PATH, "SagePostgresMemoryProvider")
    missing = [m for m in REQUIRED_METHODS if m not in methods]
    dispatch = [m for m in PHASE4_DISPATCH_CANDIDATES if m in methods]

    print("=== SagePostgresMemoryProvider (static) ===")
    print(f"path: {PROVIDER_PATH}")
    if missing:
        print(f"MISSING methods: {missing}")
    else:
        print("all required methods present")
    print(f"phase4_dispatch_candidates: {dispatch or 'none (add in Phase 4)'}")

    base = _try_load_base(args.hermes_agent_path)
    if base is not None:
        print("\n=== MemoryProvider base (Hermes) ===")
        toolish = [n for n, _ in inspect.getmembers(base, predicate=inspect.isfunction) if "tool" in n.lower()]
        print(f"tool-related base methods: {toolish}")
        abstract = getattr(base, "__abstractmethods__", set())
        if abstract:
            print(f"abstractmethods: {sorted(abstract)}")
    else:
        print("\n(Hermes agent not loaded — pass --hermes-agent-path for base class inspection)")

    if missing:
        print("\nRESULT: FAIL")
        return 1
    print("\nRESULT: PARTIAL — ready for Phase 0; implement execute_tool in Phase 4")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
