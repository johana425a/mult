#!/usr/bin/env python
"""Read-only health check for a DeepSteam learning workspace.

Usage:
    python scripts/workspace_doctor.py --workspace "D:\\path\\to\\workspace"
    python scripts/workspace_doctor.py --workspace ... --json

It opens chat_history.db and mastery.sqlite3 with mode=ro, never writes, and
prints three buckets: P1 blockers, auto-fixable, and manual confirmation.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

REPORT_VERSION = 1


def _open_ro(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _exists(connection: sqlite3.Connection, table: str) -> bool:
    return (
        connection.execute(
            "select 1 from sqlite_master where type='table' and name=?", (table,)
        ).fetchone()
        is not None
    )


def _add(bucket: list[dict[str, Any]], code: str, message: str, evidence: Any, action: str) -> None:
    bucket.append({"code": code, "message": message, "evidence": evidence, "action": action})


def check(workspace: Path) -> dict[str, Any]:
    root = workspace / ".deeptutor" / "data"
    chat_db = root / "user" / "chat_history.db"
    mastery_db = root / "user" / "workspace" / "learning" / "mastery" / "mastery.sqlite3"

    report: dict[str, Any] = {
        "version": REPORT_VERSION,
        "workspace": str(workspace),
        "chat_db": str(chat_db),
        "mastery_db": str(mastery_db),
        "p1": [],
        "auto_fix": [],
        "manual": [],
    }

    if not chat_db.is_file():
        _add(report["p1"], "chat-db-missing", "chat_history.db 不存在", str(chat_db), "确认工作区路径")
        return report
    if not mastery_db.is_file():
        _add(report["p1"], "mastery-db-missing", "mastery.sqlite3 不存在", str(mastery_db), "确认工作区路径")
        return report

    try:
        chat = _open_ro(chat_db)
        mastery = _open_ro(mastery_db)
    except sqlite3.Error as error:
        _add(report["p1"], "db-open-failed", "数据库无法只读打开", str(error), "检查文件权限/锁")
        return report

    try:
        integrity = chat.execute("pragma quick_check").fetchone()[0]
        if integrity != "ok":
            _add(report["p1"], "chat-integrity", "chat_history.db 完整性检查失败", integrity, "备份后修复")
        integrity = mastery.execute("pragma quick_check").fetchone()[0]
        if integrity != "ok":
            _add(report["p1"], "mastery-integrity", "mastery.sqlite3 完整性检查失败", integrity, "备份后修复")

        session_ids = {
            row["id"] for row in chat.execute("select id from sessions")
        } if _exists(chat, "sessions") else set()

        path_map: dict[str, dict[str, Any]] = {}
        if _exists(mastery, "mastery_paths"):
            for row in mastery.execute("select path_id, state_json from mastery_paths"):
                try:
                    path_map[row["path_id"]] = json.loads(row["state_json"] or "{}")
                except ValueError:
                    _add(report["p1"], "state-json", "mastery path 的 state_json 无法解析",
                         row["path_id"], "备份后重建该 path 状态")

        for path_id, state in path_map.items():
            pending = state.get("pending_question") or None
            if pending:
                pending_session = str(pending.get("session_id") or "")
                if not pending_session:
                    _add(report["p1"], "pending-no-session", "pending_question 没有 session_id",
                         path_id, "绑定当前会话或清空 pending")
                elif session_ids and pending_session not in session_ids:
                    _add(report["p1"], "pending-orphan-session",
                         "pending_question 指向已不存在的会话",
                         {"path_id": path_id, "session_id": pending_session},
                         "清空 pending 并重新出题")

            queue = state.get("micro_drill_queue") or []
            if queue:
                ids = [str(item.get("point_id") or "") for item in queue]
                if len(ids) != len(set(ids)):
                    _add(report["p1"], "micro-duplicate", "micro 队列有重复 point_id",
                         path_id, "去重队列")
                bad = [item for item in queue if not item.get("point_id") or not item.get("point")]
                if bad:
                    _add(report["p1"], "micro-invalid", "micro 队列缺少 point/expected_answer",
                         {"path_id": path_id, "count": len(bad)}, "重建该队列")
                if all(bool(item.get("covered")) for item in queue):
                    _add(report["manual"], "micro-exhausted",
                         "micro 队列已全部 covered",
                         {"path_id": path_id, "count": len(queue)},
                         "已完成补救；只有需要再次补救时才重建队列")

            focus = str(state.get("focus_objective_id") or "")
            if focus:
                levels = state.get("mastery_levels") or {}
                point_ids = {
                    kp.get("id")
                    for module in state.get("modules") or []
                    for kp in module.get("knowledge_points") or []
                }
                if point_ids and focus not in point_ids:
                    _add(report["manual"], "focus-unknown",
                         "focus_objective_id 不在任何模块知识点中",
                         {"path_id": path_id, "focus": focus}, "人工确认是旧数据还是路径已改")

        if _exists(mastery, "mastery_path_sessions") and session_ids:
            orphans = [
                row["session_id"]
                for row in mastery.execute("select session_id from mastery_path_sessions")
                if row["session_id"] not in session_ids
            ]
            if orphans:
                _add(report["auto_fix"], "session-map-orphan",
                     "mastery session 映射指向已删除的会话",
                     {"count": len(orphans), "sample": orphans[:5]},
                     "清理孤立 mastery_path_sessions 行")

        if _exists(chat, "turn_events"):
            missing = chat.execute(
                "select count(*) from turn_events "
                "where type='tool_result' and metadata_json like '%mastery_explain%' "
                "and metadata_json not like '%options%' and metadata_json like '%progress%'"
            ).fetchone()[0]
            if missing:
                _add(report["auto_fix"], "old-card-no-options",
                     "历史 micro 讲解卡缺 options，旧卡只能自由文本",
                     {"count": missing}, "旧卡只读；新卡从题干解析选项，无需改历史")

        if not report["p1"]:
            _add(report["manual"], "no-p1",
                 "未发现 P1 阻塞项；仍需人工确认真实学习流是否顺畅", {}, "按主旅程跑一遍")

    finally:
        chat.close()
        mastery.close()

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only workspace doctor")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    workspace = Path(args.workspace).expanduser().resolve()
    report = check(workspace)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if not report["p1"] else 2

    print(f"workspace: {report['workspace']}")
    print(f"chat_db:   {report['chat_db']}")
    print(f"mastery_db:{report['mastery_db']}")
    for title, key in (("P1 阻塞项", "p1"), ("可自动修复", "auto_fix"), ("必须人工确认", "manual")):
        print(f"\n## {title}")
        items = report[key]
        if not items:
            print("- 无")
            continue
        for item in items:
            print(f"- [{item['code']}] {item['message']}")
            print(f"  evidence: {json.dumps(item['evidence'], ensure_ascii=False)}")
            print(f"  action:   {item['action']}")
    print("\nread-only: no database or workspace file was modified")
    return 0 if not report["p1"] else 2


if __name__ == "__main__":
    sys.exit(main())
