"""Save or restore a disposable test workspace fixture.

Usage:
  python scripts/fixture_workspace.py save --workspace ./tests/artifacts/test-workspace --name pending-choice
  python scripts/fixture_workspace.py restore --workspace ./tests/artifacts/test-workspace --name pending-choice

A fixture is a directory under ``fixtures/workspaces/<name>/`` containing:
  chat_history.db
  mastery.sqlite3
  metadata.json

Restore always backs up the current databases first. It never touches source
documents or real learning workspaces.
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = REPO / "fixtures" / "workspaces"


def _paths(workspace: Path) -> tuple[Path, Path]:
    chat = workspace / ".deeptutor" / "data" / "user" / "chat_history.db"
    mastery = (
        workspace
        / ".deeptutor"
        / "data"
        / "user"
        / "workspace"
        / "learning"
        / "mastery"
        / "mastery.sqlite3"
    )
    return chat, mastery


def _backup(path: Path, suffix: str) -> Path:
    target = path.with_name(f"{path.stem}.fixture-backup-{suffix}{path.suffix}")
    shutil.copy2(path, target)
    return target


def save(workspace: Path, name: str) -> dict:
    chat, mastery = _paths(workspace)
    if not chat.is_file() or not mastery.is_file():
        raise SystemExit(f"not a DeepSteam test workspace: {workspace}")
    target = FIXTURE_ROOT / name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copy2(chat, target / "chat_history.db")
    shutil.copy2(mastery, target / "mastery.sqlite3")
    metadata = {
        "name": name,
        "saved_at": time.time(),
        "workspace": str(workspace),
        "chat_bytes": chat.stat().st_size,
        "mastery_bytes": mastery.stat().st_size,
    }
    (target / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    return {"fixture": str(target), **metadata}


def restore(workspace: Path, name: str) -> dict:
    source = FIXTURE_ROOT / name
    chat, mastery = _paths(workspace)
    if not (source / "chat_history.db").is_file() or not (source / "mastery.sqlite3").is_file():
        raise SystemExit(f"missing fixture: {source}")
    if not chat.is_file() or not mastery.is_file():
        raise SystemExit(f"not a DeepSteam test workspace: {workspace}")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    chat_backup = _backup(chat, stamp)
    mastery_backup = _backup(mastery, stamp)
    shutil.copy2(source / "chat_history.db", chat)
    shutil.copy2(source / "mastery.sqlite3", mastery)
    return {
        "fixture": str(source),
        "workspace": str(workspace),
        "chat_backup": str(chat_backup),
        "mastery_backup": str(mastery_backup),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("save", "restore"))
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    workspace = Path(args.workspace).resolve()
    if args.action == "save":
        print(json.dumps(save(workspace, args.name), ensure_ascii=False))
    else:
        print(json.dumps(restore(workspace, args.name), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
