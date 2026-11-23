"""Persist DSH token-meter turn deltas as JSONL.

Usage:
  python scripts/token_turn_watch.py --session-id <id> --once
  python scripts/token_turn_watch.py --session-id <id> --interval 5

The projection keeps totals plus the last turn. This watcher records the delta
whenever `last.turn` changes, so per-turn history survives projection rollover
and process restarts.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time


def _projection(session_id: str) -> dict:
    path = Path.home() / ".dsh" / "storages" / "session_projcache" / "sessions" / f"{session_id}.json"
    data = json.loads(path.read_text("utf-8"))
    return ((data.get("record") or {}).get("rows") or {}).get("tokenUsage") or {}


def _record(session_id: str, usage: dict, output: Path) -> None:
    value = usage.get("val") or {}
    row = {
        "session_id": session_id,
        "recorded_at": time.time(),
        "totals": value.get("totals") or {},
        "last": value.get("last") or {},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--output", default=str(Path.home() / ".dsh" / "token-turns.jsonl"))
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    output = Path(args.output)
    seen = None
    while True:
        usage = _projection(args.session_id)
        last = (usage.get("val") or {}).get("last") or {}
        turn = last.get("turn")
        if turn is not None and turn != seen:
            _record(args.session_id, usage, output)
            print(json.dumps({"turn": turn, "output": str(output)}, ensure_ascii=False))
            seen = turn
        if args.once:
            return 0
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
