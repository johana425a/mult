#!/usr/bin/env python
"""Read-only health sweep for one or many DeepSteam workspaces.

Examples:
    python scripts/workspace_maintenance.py --root ./workspaces
    python scripts/workspace_maintenance.py --workspace ./workspaces/sample
    python scripts/workspace_maintenance.py --root ... --fix --yes

Default is read-only. `--fix` performs only the narrow, reversible repairs
listed in the doctor's auto_fix bucket, after copying the mastery database to a
timestamped backup next to it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workspace_doctor import check

SAFE_FIX_CODES = {"session-map-orphan"}


def discover(root: Path) -> list[Path]:
    found: list[Path] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if (child / ".deeptutor" / "data" / "user" / "chat_history.db").is_file():
            found.append(child)
    return found


def backup(path: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.maintenance-backup-{stamp}")
    source = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        target_conn = sqlite3.connect(target)
        try:
            source.backup(target_conn)
        finally:
            target_conn.close()
    finally:
        source.close()
    return target


def apply_safe_fixes(workspace: Path, report: dict) -> list[str]:
    actions: list[str] = []
    codes = {item["code"] for item in report["auto_fix"]}
    if not codes & SAFE_FIX_CODES:
        return actions

    mastery_db = Path(report["mastery_db"])
    chat_db = Path(report["chat_db"])
    backup_path = backup(mastery_db)
    actions.append(f"backup: {backup_path}")

    chat = sqlite3.connect(f"file:{chat_db.as_posix()}?mode=ro", uri=True)
    try:
        session_ids = {row[0] for row in chat.execute("select id from sessions")}
    finally:
        chat.close()

    mastery = sqlite3.connect(mastery_db)
    try:
        if "session-map-orphan" in codes:
            orphan_rows = [
                (row[0],)
                for row in mastery.execute("select session_id from mastery_path_sessions")
                if row[0] not in session_ids
            ]
            if orphan_rows:
                mastery.executemany(
                    "delete from mastery_path_sessions where session_id=?", orphan_rows
                )
                actions.append(f"deleted {len(orphan_rows)} orphan session mappings")
        mastery.commit()
    finally:
        mastery.close()
    return actions


def render(report: dict) -> str:
    lines = [f"# {report['workspace']}", ""]
    for title, key in (("P1", "p1"), ("可自动修复", "auto_fix"), ("必须人工确认", "manual")):
        lines.append(f"## {title}")
        items = report[key]
        if not items:
            lines.append("- 无")
        for item in items:
            lines.append(f"- [{item['code']}] {item['message']}")
            lines.append(f"  - evidence: {json.dumps(item['evidence'], ensure_ascii=False)}")
            lines.append(f"  - action: {item['action']}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="DeepSteam workspace maintenance")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--workspace")
    target.add_argument("--root")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "reports/private/workspace-health")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--fix", action="store_true", help="apply only safe auto-fixes")
    parser.add_argument("--yes", action="store_true", help="confirm --fix")
    args = parser.parse_args()

    if args.fix and not args.yes:
        print("--fix requires --yes; nothing was changed", file=sys.stderr)
        return 2

    workspaces = (
        discover(Path(args.root).expanduser().resolve())
        if args.root
        else [Path(args.workspace).expanduser().resolve()]
    )
    if not workspaces:
        print("no workspace found", file=sys.stderr)
        return 2

    reports: list[dict] = []
    for workspace in workspaces:
        report = check(workspace)
        if args.fix:
            actions = apply_safe_fixes(workspace, report)
            report["fix_actions"] = actions
            report = check(workspace)
            report["fix_actions"] = actions
        reports.append(report)

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = args.out.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"workspace-health-{stamp}.json"
    md_path = out_dir / f"workspace-health-{stamp}.md"
    json_path.write_text(json.dumps(reports, ensure_ascii=False, indent=2), "utf-8")
    md_path.write_text("\n\n".join(render(report) for report in reports), "utf-8")

    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for report in reports:
            print(render(report))
    print(f"\njson: {json_path}")
    print(f"md:   {md_path}")

    blocking = any(report["p1"] for report in reports)
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
