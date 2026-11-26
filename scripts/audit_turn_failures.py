"""Read-only failure taxonomy audit for DeepTutor turns.

Usage:

    python scripts/audit_turn_failures.py <chat_history.db>

Counts terminal failure codes, retryability, mapped code families, and failed
turns that never received a failure_code (with an error prefix).
"""

from __future__ import annotations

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
    families: Counter[str] = Counter()
    retryable: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    uncoded_prefixes: Counter[str] = Counter()
    failed_without_code = 0
    scanned = 0
    for status, code, retry, error in conn.execute(
        "select status, failure_code, retryable, error from turns"
    ):
        scanned += 1
        statuses[str(status or "unknown")] += 1
        if code:
            code = str(code)
            codes[code] += 1
            families[code_family(code)] += 1
            retryable[str(bool(retry)).lower()] += 1
        elif str(status or "") == "failed":
            failed_without_code += 1
            prefix = str(error or "").strip().split(":", 1)[0][:60]
            uncoded_prefixes[prefix or "<empty>"] += 1
    conn.close()
    return {
        "db": str(db),
        "scanned_turns": scanned,
        "statuses": dict(statuses),
        "failure_codes": dict(codes),
        "code_family": dict(families),
        "retryable": dict(retryable),
        "failed_without_code": failed_without_code,
        "uncoded_error_prefixes": dict(uncoded_prefixes),
    }


def code_family(code: str) -> str:
    """Map legacy codes onto the current failure families for trend comparison."""
    if code in {"TRANSPORT", "provider_unavailable", "transport"}:
        return "provider_unavailable"
    if code in {"rejected", "INVALID_REQUEST", "provider_rejected"}:
        return "provider_rejected"
    return code


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: audit_turn_failures.py <chat_history.db>", file=sys.stderr)
        return 2
    print(json.dumps(audit(Path(sys.argv[1])), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
