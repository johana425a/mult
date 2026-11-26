"""Read-only failure taxonomy audit for DeepTutor turns.

Usage:

    python scripts/audit_turn_failures.py <chat_history.db>

Counts terminal failure codes and retryability from ``turns.result_json``.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path


def audit(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tables = {
        row[0]
        for row in conn.execute("select name from sqlite_master where type='table'")
    }
    if "turns" not in tables:
        conn.close()
        return {"db": str(db), "no_turns_table": True}

    codes: Counter[str] = Counter()
    retryable: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    scanned = 0
    for status, code, retry in conn.execute(
        "select status, failure_code, retryable from turns"
    ):
        scanned += 1
        statuses[str(status or "unknown")] += 1
        if code:
            codes[str(code)] += 1
            retryable[str(bool(retry)).lower()] += 1
    conn.close()
    return {
        "db": str(db),
        "scanned_turns": scanned,
        "statuses": dict(statuses),
        "failure_codes": dict(codes),
        "retryable": dict(retryable),
    }


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: audit_turn_failures.py <chat_history.db>", file=sys.stderr)
        return 2
    print(json.dumps(audit(Path(sys.argv[1])), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
