#!/usr/bin/env python3
"""Run all validation gates in order."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).parent

GATES = [
    ("00", "gate_00_ddl_deploy.sh", "bash"),
    ("01", "gate_01_schema_verify.py", sys.executable),
    ("02", "gate_02_rls_isolation.py", sys.executable),
    ("03", "gate_03_api_key.py", sys.executable),
    ("04", "gate_04_connection_stress.py", sys.executable),
    ("05", "gate_05_pgaudit_e2e.sh", "bash"),
    ("06", "gate_06_migration_dryrun.sh", "bash"),
    ("07", "gate_07_hnsw_perf.py", sys.executable),
    ("08", "gate_08_health_probe.py", sys.executable),
    ("09", "gate_09_tls_validate.sh", "bash"),
    ("10", "gate_10_pii_reject.py", sys.executable),
    ("11", "gate_11_attachment_route.py", sys.executable),
    ("12", "gate_12_ingest_import.py", sys.executable),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SAGE validation gates")
    parser.add_argument(
        "--require-live",
        action="store_true",
        help="Treat skipped gates as failures (also via SAGE_GATES_REQUIRE_LIVE=1)",
    )
    args = parser.parse_args()
    if args.require_live:
        os.environ["SAGE_GATES_REQUIRE_LIVE"] = "1"

    def require_live() -> bool:
        return os.getenv("SAGE_GATES_REQUIRE_LIVE", "").strip().lower() in ("1", "true", "yes")

    require = require_live()
    failed = []
    skipped: list[str] = []

    for num, script, runner in GATES:
        path = TESTS / script
        if not path.exists():
            msg = f"missing {script}"
            print(f"[Gate {num}] SKIP: {msg}")
            if require:
                failed.append(num)
            else:
                skipped.append(num)
            continue
        print(f"\n{'=' * 60}\nRunning Gate {num}: {script}\n{'=' * 60}")
        env = os.environ.copy()
        # Ensure venv Python binaries are discoverable by shell gates
        venv_bin = Path(sys.executable).parent
        if str(venv_bin) not in env.get("PATH", "").split(":"):
            env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"
        result = subprocess.run(
            [runner, str(path)],
            cwd=TESTS,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        if result.stderr:
            print(result.stderr, end="" if result.stderr.endswith("\n") else "\n", file=sys.stderr)
        if result.returncode != 0:
            failed.append(num)
        elif "SKIP:" in result.stdout and "PASSED" not in result.stdout:
            skipped.append(num)

    print(f"\n{'=' * 60}")
    if skipped:
        print(f"Skipped gates: {', '.join(skipped)}")
    if failed:
        print(f"FAILED gates: {', '.join(failed)}")
        return 1
    if require and skipped:
        print(f"FAILED: {len(skipped)} gate(s) skipped with --require-live")
        return 1
    if require:
        print("ALL GATES PASSED")
    else:
        print("ALL GATES PASSED (skipped gates allowed — use --require-live for production)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
