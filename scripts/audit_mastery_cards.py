"""Read-only mastery card drift audit.

Usage:

    python scripts/audit_mastery_cards.py <chat_history.db>

Prints JSON counts for cards that violate the P1 contract:

- choice cards with fewer than two options
- expected_answer placeholders
- review paths whose pending question is not a choice
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

PLACEHOLDERS = ("沿用原题", "原题答案", "同上", "见原题", "原题的标准答案")


def audit(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    result = {
        "db": str(db),
        "choice_without_options": 0,
        "placeholder_keys": 0,
        "review_non_choice_pending": 0,
    }
    tables = {
        row[0]
        for row in conn.execute("select name from sqlite_master where type='table'")
    }
    if "mastery_interactions" not in tables or "mastery_paths" not in tables:
        result["no_mastery_tables"] = True
        result["tables"] = sorted(tables)
        conn.close()
        return result

    for (raw,) in conn.execute("select question_json from mastery_interactions"):
        try:
            question = json.loads(raw or "{}")
        except json.JSONDecodeError:
            continue
        if question.get("question_type") != "choice":
            continue
        if len(question.get("options") or []) < 2:
            result["choice_without_options"] += 1

    for (raw,) in conn.execute("select state_json from mastery_paths"):
        try:
            state = json.loads(raw or "{}")
        except json.JSONDecodeError:
            continue
        pending = state.get("pending_question") or {}
        if pending and any(
            marker in str(pending.get("expected_answer") or "")
            for marker in PLACEHOLDERS
        ):
            result["placeholder_keys"] += 1
        if (
            state.get("control_state") == "review_due"
            and pending
            and pending.get("question_type") != "choice"
        ):
            result["review_non_choice_pending"] += 1

    conn.close()
    return result


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: audit_mastery_cards.py <chat_history.db>", file=sys.stderr)
        return 2
    print(json.dumps(audit(Path(sys.argv[1])), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
