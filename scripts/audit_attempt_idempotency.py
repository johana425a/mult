"""Read-only idempotency audit for turns and mastery attempts.

Usage:

    python scripts/audit_attempt_idempotency.py <chat_history.db> [mastery.sqlite3]

Reports:

- turn_submissions rows with no turn_id (orphan reservations)
- turn ids with more than one submission
- mastery interaction ids with more than one ``attempt.recorded`` event
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path


def audit_chat(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tables = {
        row[0]
        for row in conn.execute("select name from sqlite_master where type='table'")
    }
    result = {
        "db": str(db),
        "submissions": 0,
        "orphan_submissions": 0,
        "turns_with_multiple_submissions": 0,
    }
    if "turn_submissions" not in tables:
        result["no_submissions_table"] = True
        conn.close()
        return result
    per_turn: Counter[str] = Counter()
    for turn_id in conn.execute(
        "select turn_id from turn_submissions"
    ):
        result["submissions"] += 1
        value = turn_id[0]
        if not value:
            result["orphan_submissions"] += 1
        else:
            per_turn[str(value)] += 1
    result["turns_with_multiple_submissions"] = sum(
        1 for count in per_turn.values() if count > 1
    )
    conn.close()
    return result


def audit_mastery(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tables = {
        row[0]
        for row in conn.execute("select name from sqlite_master where type='table'")
    }
    result = {"db": str(db), "duplicate_attempt_events": 0}
    if "mastery_events" not in tables:
        result["no_mastery_events"] = True
        conn.close()
        return result
    per_interaction: Counter[str] = Counter()
    for payload, in conn.execute("select payload_json from mastery_events"):
        try:
            event = json.loads(payload or "{}")
        except json.JSONDecodeError:
            continue
        if event.get("event") != "attempt.recorded":
            continue
        interaction = str(event.get("interaction_id") or "")
        if interaction:
            per_interaction[interaction] += 1
    result["duplicate_attempt_events"] = sum(
        1 for count in per_interaction.values() if count > 1
    )
    conn.close()
    return result


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(
            "usage: audit_attempt_idempotency.py <chat_history.db> [mastery.sqlite3]",
            file=sys.stderr,
        )
        return 2
    result = {"chat": audit_chat(Path(sys.argv[1]))}
    if len(sys.argv) == 3:
        result["mastery"] = audit_mastery(Path(sys.argv[2]))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    chat = result["chat"]
    duplicate = int(chat.get("turns_with_multiple_submissions", 0)) + int(
        result.get("mastery", {}).get("duplicate_attempt_events", 0)
    )
    if duplicate:
        print(f"GATE: duplicate idempotency violations={duplicate}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
