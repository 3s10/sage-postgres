"""Docstring-coverage lint for production code.

Every module, class, and function under src/, client/, and scripts/ must
carry a docstring. Tests are exempt at the function level (a well-named
test IS its documentation) but test modules must still have one.

Run:  python scripts/lint_docstrings.py       (exit 1 on any gap)
Established 2026-07-19; the whole production tree was brought to zero gaps.
"""
import ast
import sys
from pathlib import Path

PROD_DIRS = ["src", "client", "scripts"]
TEST_DIR = "tests"


def _gaps_in(path: Path, functions_too: bool) -> list[str]:
    """Return 'file:line kind name' for every missing docstring in one file."""
    rel = str(path).replace("\\", "/")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    gaps = []
    if not ast.get_docstring(tree):
        gaps.append(f"{rel}:1 module <module docstring>")
    if not functions_too:
        return gaps
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not ast.get_docstring(node):
                kind = "class" if isinstance(node, ast.ClassDef) else "def"
                gaps.append(f"{rel}:{node.lineno} {kind} {node.name}")
    return gaps


def main() -> int:
    """Scan production dirs (full) + tests (module-level only); exit 1 on gaps."""
    gaps: list[str] = []
    for base in PROD_DIRS:
        for p in sorted(Path(base).rglob("*.py")):
            gaps.extend(_gaps_in(p, functions_too=True))
    for p in sorted(Path(TEST_DIR).rglob("*.py")):
        gaps.extend(_gaps_in(p, functions_too=False))
    for g in gaps:
        print(g)
    print(f"{len(gaps)} docstring gap(s)")
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
