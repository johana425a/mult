"""Read DSH token-meter projections for one session.

Usage:
  python scripts/token_projection_report.py --session-id <id>
  python scripts/token_projection_report.py --path <session-projcache.json>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session-id", default="")
    parser.add_argument("--path", default="")
    args = parser.parse_args()
    if args.path:
        path = Path(args.path)
    elif args.session_id:
        path = Path.home() / ".dsh" / "storages" / "session_projcache" / "sessions" / f"{args.session_id}.json"
    else:
        raise SystemExit("pass --session-id or --path")
    data = json.loads(path.read_text("utf-8"))
    rows = (data.get("record") or {}).get("rows") or {}
    usage = (rows.get("tokenUsage") or {}).get("val") or {}
    pressure = (rows.get("contextPressure") or {}).get("val") or {}
    breakdown = (rows.get("contextBreakdown") or {}).get("val") or {}
    report = {
        "session": path.stem,
        "totals": usage.get("totals") or {},
        "last": usage.get("last") or {},
        "contextPressure": pressure,
        "contextBreakdown": breakdown,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
