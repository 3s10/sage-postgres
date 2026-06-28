#!/usr/bin/env python3
"""Run all validation gates in order. Gates skip gracefully when deps are missing."""
from __future__ import annotations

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
]


def main() -> int:
    failed = []
    for num, script, runner in GATES:
        path = TESTS / script
        if not path.exists():
            print(f"[Gate {num}] SKIP: missing {script}")
            continue
        print(f"\n{'=' * 60}\nRunning Gate {num}: {script}\n{'=' * 60}")
        result = subprocess.run([runner, str(path)], cwd=TESTS)
        if result.returncode != 0:
            failed.append(num)

    print(f"\n{'=' * 60}")
    if failed:
        print(f"FAILED gates: {', '.join(failed)}")
        return 1
    print("ALL GATES PASSED (or skipped where environment unavailable)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
