"""Read-only mastery card drift audit.

The mastery state lives in:

    <workspace>/.deeptutor/data/user/workspace/learning/mastery/mastery.sqlite3

The chat history (turn payloads) lives in a separate database:

    <workspace>/.deeptutor/data/user/chat_history.db

Usage:

    python scripts/audit_mastery_cards.py <mastery.sqlite3> [chat_history.db]

Prints JSON counts for cards that violate the P1 contract:

- choice cards with fewer than two options
- expected_answer placeholders
- pending questions that are not choice (study or review)
- the same checks on the card payload actually rendered from turn_events
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

PLACEHOLDERS = ("沿用原题", "原题答案", "同上", "见原题", "原题的标准答案")


def has_placeholder(question: dict) -> bool:
    return any(
        marker in str(question.get("expected_answer") or "")
        for marker in PLACEHOLDERS
    )


def inspect_question(
    question: dict, choice_key: str, placeholder_key: str, results: dict
) -> None:
    if question.get("question_type") != "choice":
        return
    options = question.get("options") or []
    if len(options) < 2:
        results[choice_key] += 1
    labels = {str(option.get("label") or "") for option in options}
    expected = str(question.get("expected_answer") or "")
    if expected and expected not in labels:
        results["choice_key_outside_options"] += 1
    if has_placeholder(question):
        results[placeholder_key] += 1


def audit(mastery_db: Path, history_db: Path | None = None) -> dict:
    conn = sqlite3.connect(f"file:{mastery_db}?mode=ro", uri=True)
    tables = {
        row[0]
        for row in conn.execute("select name from sqlite_master where type='table'")
    }
    if "mastery_interactions" not in tables or "mastery_paths" not in tables:
        conn.close()
        return {
            "db": str(mastery_db),
            "history_db": str(history_db) if history_db else None,
            "history_status": "not_given" if history_db is None else "missing",
            "no_mastery_tables": True,
            "tables": sorted(tables),
            "choice_without_options": 0,
            "choice_key_outside_options": 0,
            "placeholder_keys": 0,
            "non_choice_pending": 0,
            "card_payload_choice_without_options": 0,
            "card_payload_placeholders": 0,
            "historical_non_choice_payloads": 0,
            "historical_short_payloads": 0,
            "scanned_interactions": 0,
            "scanned_paths": 0,
            "scanned_card_payloads": 0,
        }

    results = {
        "db": str(mastery_db),
        "history_db": str(history_db) if history_db else None,
        "history_status": "not_given" if history_db is None else "missing",
        "choice_without_options": 0,
        "choice_key_outside_options": 0,
        "placeholder_keys": 0,
        "non_choice_pending": 0,
        "card_payload_choice_without_options": 0,
        "card_payload_placeholders": 0,
        "historical_non_choice_payloads": 0,
        "historical_short_payloads": 0,
        "scanned_interactions": 0,
        "scanned_paths": 0,
        "scanned_card_payloads": 0,
    }

    for (raw,) in conn.execute("select question_json from mastery_interactions"):
        results["scanned_interactions"] += 1
        try:
            question = json.loads(raw or "{}")
        except json.JSONDecodeError:
            continue
        inspect_question(
            question, "choice_without_options", "placeholder_keys", results
        )

    for (raw,) in conn.execute("select state_json from mastery_paths"):
        results["scanned_paths"] += 1
        try:
            state = json.loads(raw or "{}")
        except json.JSONDecodeError:
            continue
        pending = state.get("pending_question") or {}
        if pending and pending.get("question_type") != "choice":
            results["non_choice_pending"] += 1
        if pending:
            inspect_question(
                pending, "choice_without_options", "placeholder_keys", results
            )
    conn.close()

    if history_db and history_db.exists():
        hist = sqlite3.connect(f"file:{history_db}?mode=ro", uri=True)
        hist_tables = {
            row[0]
            for row in hist.execute("select name from sqlite_master where type='table'")
        }
        if "turn_events" in hist_tables:
            results["history_status"] = "scanned"
            for (raw,) in hist.execute(
                "select metadata_json from turn_events where metadata_json like '%mastery_%'"
            ):
                try:
                    meta = json.loads(raw or "{}")
                except json.JSONDecodeError:
                    continue
                tool_meta = meta.get("tool_metadata") or {}
                question = (
                    tool_meta.get("mastery_question")
                    or (tool_meta.get("mastery_quiz") or {}).get("pending_question")
                    or {}
                )
                if not question:
                    continue
                results["scanned_card_payloads"] += 1
                if question.get("question_type") != "choice":
                    results["historical_non_choice_payloads"] += 1
                if question.get("question_type") == "short":
                    results["historical_short_payloads"] += 1
                inspect_question(
                    question,
                    "card_payload_choice_without_options",
                    "card_payload_placeholders",
                    results,
                )
        else:
            results["history_status"] = "no_turn_events"
        hist.close()
    return results


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print(
            "usage: audit_mastery_cards.py <mastery.sqlite3> [chat_history.db]",
            file=sys.stderr,
        )
        return 2
    history = Path(sys.argv[2]) if len(sys.argv) == 3 else None
    try:
        result = audit(Path(sys.argv[1]), history)
    except sqlite3.Error as exc:
        print(f"audit failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
