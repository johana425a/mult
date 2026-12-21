"""Print and verify the runtime identity of the installed DeepTutor.

Run with the packaged runtime Python:

    ./runtime/python/python.exe -I -B scripts/verify_runtime_identity.py

For a separate installation use its packaged interpreter or set DEEPSTEAM_HOME.

Exit code 0 means every compared Python file is byte-identical across the
source checkout and both installed copies, and `deeptutor` resolves to the
installed package rather than the source checkout.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_python_dir = Path(sys.executable).resolve().parent
_packaged = _python_dir.name.lower() == "python" and _python_dir.parent.name.lower() == "runtime"
DEEPSTEAM = Path(os.environ.get("DEEPSTEAM_HOME") or (_python_dir.parent.parent if _packaged else ROOT)).expanduser().resolve()
SOURCE = ROOT / "upstream" / "DeepTutor" / "deeptutor"
COPIES = [
    DEEPSTEAM / "runtime" / "python" / "Lib" / "site-packages" / "deeptutor",
    DEEPSTEAM / "runtime" / "deeptutor-packages" / "deeptutor",
]
FILES = [
    "runtime/orchestrator.py",
    "learning/control_plane.py",
    "learning/service.py",
    "capabilities/mastery/tools.py",
    "api/routers/mastery_path.py",
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def main() -> int:
    import deeptutor

    loaded = Path(deeptutor.__file__).resolve()
    print(f"loaded: {loaded}")
    if not any(loaded.is_relative_to(copy) for copy in COPIES):
        print("FAIL: imported neither installed runtime copy")
        return 1

    failed = False
    hash_failures = 0
    backend_failed = False
    for rel in FILES:
        source = SOURCE / rel
        expected = digest(source)
        print(f"{rel}: source {expected[:16]}")
        for copy in COPIES:
            target = copy / rel
            if not target.exists():
                print(f"  MISSING {target}")
                failed = True
                hash_failures += 1
                continue
            actual = digest(target)
            state = "ok" if actual == expected else "MISMATCH"
            print(f"  {state} {actual[:16]} {target}")
            if actual != expected:
                failed = True
                hash_failures += 1

    commit = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    print(f"commit: {commit or 'unknown'}")

    frontend = DEEPSTEAM / "scripts" / "verify_frontend_sync.py"
    frontend_failed = False
    if frontend.exists():
        check = subprocess.run(
            [sys.executable, str(frontend)],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in (check.stdout or "").strip().splitlines():
            print(f"frontend: {line}")
        frontend_failed = check.returncode != 0
        if frontend_failed:
            print("FAIL: frontend build and installed assets differ")
            failed = True
    else:
        print(f"frontend: FAIL (missing {frontend})")
        failed = True
        frontend_failed = True

    schema_failed = False
    if "--db" in sys.argv:
        index = sys.argv.index("--db")
        if index + 1 >= len(sys.argv):
            print("schema: FAIL (--db needs a path)", file=sys.stderr)
            return 2
        db_path = Path(sys.argv[index + 1])
        if db_path is not None and not db_path.exists():
            print(f"schema: FAIL (missing {db_path})")
            schema_failed = True
        elif db_path is not None:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            tables = {
                row[0]
                for row in conn.execute(
                    "select name from sqlite_master where type='table'"
                )
            }
            required = {"learning_evidence_projection_v1"}
            if "mastery_schema_migrations" not in tables:
                print("schema: FAIL (no mastery_schema_migrations)")
                schema_failed = True
            else:
                applied = {
                    row[0]
                    for row in conn.execute(
                        "select name from mastery_schema_migrations"
                    )
                }
                missing = sorted(required - applied)
                print(f"schema: applied={sorted(applied)}")
                if missing:
                    print(f"schema: FAIL missing={missing}")
                    schema_failed = True
                else:
                    print("schema: PASS")
            conn.close()
        failed = failed or schema_failed
    else:
        print("schema: skipped (no --db)")

    if "--no-strict" not in sys.argv:
        packages = COPIES[1].parent
        code = (
            "import sys;"
            f"sys.path.insert(0, {str(packages)!r});"
            "import deeptutor;"
            "print(deeptutor.__file__)"
        )
        actual = subprocess.run(
            [sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        loaded_by_backend = actual.stdout.strip()
        print(f"backend-order loaded: {loaded_by_backend}")
        if actual.returncode != 0 or not Path(loaded_by_backend).is_relative_to(COPIES[1]):
            print("FAIL: backend sys.path order does not load deeptutor-packages")
            failed = True
            backend_failed = True
    if failed:
        print(
            f"failed: hash={hash_failures} "
            f"frontend={1 if frontend_failed else 0} "
            f"schema={1 if schema_failed else 0} "
            f"backend_order={1 if backend_failed else 0}"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
