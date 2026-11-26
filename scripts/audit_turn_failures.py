"""Read-only failure taxonomy audit for DeepTutor turns.

Usage:

    python scripts/audit_turn_failures.py <chat_history.db> [options]

Options:

    --since-days N   only turns created in the last N days
    --max-failed N   exit 1 when failed turns exceed N
    --fail-on CODE   exit 1 when CODE (or its mapped family) is present

Counts terminal failure codes, retryability, mapped code families, and failed
turns that never received a failure_code (with an error prefix).
"""

from __future__ import annotations

import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path


def code_family(code: str) -> str:
    """Map legacy codes onto the current failure families for trend comparison."""
    if code in {"TRANSPORT", "provider_unavailable", "transport"}:
        return "provider_unavailable"
    if code in {"rejected", "INVALID_REQUEST", "provider_rejected"}:
        return "provider_rejected"
    return code


def audit(db: Path, since_days: float | None = None) -> dict:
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
    cutoff = time.time() - since_days * 86400 if since_days else None
    for status, code, retry, error, created in conn.execute(
        "select status, failure_code, retryable, error, created_at from turns"
    ):
        if cutoff is not None and float(created or 0) < cutoff:
            continue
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
        "since_days": since_days,
        "scanned_turns": scanned,
        "statuses": dict(statuses),
        "failure_codes": dict(codes),
        "code_family": dict(families),
        "retryable": dict(retryable),
        "failed_without_code": failed_without_code,
        "uncoded_error_prefixes": dict(uncoded_prefixes),
    }


def main() -> int:
    argv = sys.argv[1:]
    if not argv:
        print("usage: audit_turn_failures.py <chat_history.db> [options]", file=sys.stderr)
        return 2
    db = Path(argv[0])
    since_days = None
    max_failed = None
    fail_on: list[str] = []
    fail_on_code: list[str] = []
    index = 1
    while index < len(argv):
        arg = argv[index]
        if arg == "--since-days" and index + 1 < len(argv):
            try:
                since_days = float(argv[index + 1])
            except ValueError:
                print("--since-days needs a number", file=sys.stderr)
                return 2
            index += 2
        elif arg == "--max-failed" and index + 1 < len(argv):
            try:
                max_failed = int(argv[index + 1])
            except ValueError:
                print("--max-failed needs an integer", file=sys.stderr)
                return 2
            index += 2
        elif arg == "--fail-on" and index + 1 < len(argv):
            fail_on.append(argv[index + 1])
            index += 2
        elif arg == "--fail-on-code" and index + 1 < len(argv):
            fail_on_code.append(argv[index + 1])
            index += 2
        else:
            print(f"unknown option: {arg}", file=sys.stderr)
            return 2
    result = audit(db, since_days)
    print(json_dumps(result))
    failed = int(result.get("statuses", {}).get("failed", 0))
    if max_failed is not None and failed > max_failed:
        print(f"GATE: failed={failed} > max_failed={max_failed}")
        return 1
    for code in fail_on:
        if result.get("failure_codes", {}).get(code) or result.get(
            "code_family", {}
        ).get(code_family(code)):
            print(f"GATE: failure code present: {code}")
            return 1
    for code in fail_on_code:
        if result.get("failure_codes", {}).get(code):
            print(f"GATE: exact failure code present: {code}")
            return 1
    return 0


def json_dumps(value: dict) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    raise SystemExit(main())
