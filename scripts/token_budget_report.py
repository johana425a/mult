"""Report per-turn context-budget segments from chat history.

Usage:
  python scripts/token_budget_report.py --workspace "D:\\path\\to\\workspace"

The agent loop stores ``context_budget`` in a turn's ``result`` metadata.
This script reads it without touching the database and prints a small JSON
report: total segments, top turns, and cache-relevant fields when present.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path


def _budget_from_row(raw: str) -> dict | None:
    try:
        metadata = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return None
    budget = metadata.get("context_budget") or metadata.get("metadata", {}).get("context_budget")
    return budget if isinstance(budget, dict) else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args()
    db = Path(args.workspace).resolve() / ".deeptutor" / "data" / "user" / "chat_history.db"
    if not db.is_file():
        raise SystemExit(f"missing chat history: {db}")

    connection = sqlite3.connect(db)
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        "SELECT turn_id, metadata_json FROM turn_events WHERE type='result'"
    ).fetchall()
    connection.close()

    totals: Counter[str] = Counter()
    turns: list[dict] = []
    cache_hits = 0
    for row in rows:
        budget = _budget_from_row(row["metadata_json"] or "")
        if not budget:
            continue
        segments = budget.get("segments") or budget.get("breakdown") or {}
        if isinstance(segments, dict):
            for name, value in segments.items():
                if isinstance(value, (int, float)):
                    totals[str(name)] += int(value)
        tokens = budget.get("total_tokens") or budget.get("tokens") or 0
        if isinstance(tokens, (int, float)) and tokens:
            turns.append({"turn_id": row["turn_id"], "tokens": int(tokens)})
        if budget.get("cache_hit") or budget.get("cache_read_input_tokens"):
            cache_hits += 1

    turns.sort(key=lambda item: item["tokens"], reverse=True)
    report = {
        "turns_with_budget": len(turns),
        "cache_hits": cache_hits,
        "segments": dict(totals.most_common()),
        "top_turns": turns[: max(1, args.top)],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
