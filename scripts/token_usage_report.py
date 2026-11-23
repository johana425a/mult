"""Report DSH provider usage events, including the largest single calls.

Usage:
  python scripts/token_usage_report.py
  python scripts/token_usage_report.py --top 20
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument(
        "--path",
        default=str(Path.home() / ".dsh" / ".dshw-usage.json"),
    )
    args = parser.parse_args()
    data = json.loads(Path(args.path).read_text("utf-8"))
    events = data.get("events") or []
    by_day: Counter[str] = Counter()
    by_model: Counter[str] = Counter()
    for event in events:
        tokens = int(event.get("tokens") or 0)
        by_day[str(event.get("day") or "")] += tokens
        by_model[str(event.get("model") or "")] += tokens
    top = sorted(events, key=lambda event: int(event.get("tokens") or 0), reverse=True)
    report = {
        "events": len(events),
        "total_tokens": sum(int(event.get("tokens") or 0) for event in events),
        "by_day": dict(by_day.most_common()),
        "by_model": dict(by_model.most_common()),
        "top_events": [
            {
                "ts": event.get("ts"),
                "day": event.get("day"),
                "model": event.get("model"),
                "tokens": event.get("tokens"),
                "cost": event.get("cost"),
            }
            for event in top[: max(1, args.top)]
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
