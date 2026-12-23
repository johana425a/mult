"""Interrupt the first-launch move of an older installation's data (CI only).

Run with the new installation's Python:

    upgrade_interrupt.py prepare <expected.json>
    upgrade_interrupt.py interrupt <changed|killed|killed-twice> <new root> <expected.json> <out.json>
    upgrade_interrupt.py use <new root> <expected.json>
    upgrade_interrupt.py check <new root> <expected.json> <before.json> <report.json>

``prepare`` puts one large file into the older installation's chats and course
folder, so that its copy takes long enough to be interrupted. ``interrupt``
waits for the move that the new desktop starts and disturbs it in a way that
happens on a learner's computer: ``changed`` keeps writing to that file, as an
older window that is still open does; ``killed`` ends the move's process once
it copies that folder, and ``killed-twice`` also the one that the desktop
starts in its place. ``use`` writes what a learner writes in the new version
meanwhile. ``check`` runs after the next start: nothing written in the new
version may be missing, the older installation is unchanged, and the move
either finished or names each part that it left behind (ADR 0020).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from upgrade_rows import insert  # noqa: E402
import upgrade_verify  # noqa: E402

LARGE = "data/deeptutor/ci-large.bin"
FOLDER = "learning-content"  # the item of the move that holds it
SIZE = 1024 * 1024 * 1024
NOTE = "data/deeptutor/notes/written-in-the-new-version.md"
CLASSROOM = "data/openmaic/classrooms/ci-new.json"
# How the move has ended after the second launch. "changed" stops the first
# launch until the older window is closed; after "killed" the desktop runs the
# move once more; after "killed-twice" the new version opens without the rest.
ENDS = {"changed": "done", "killed": "done", "killed-twice": "partial"}


def load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def state_root(root: Path) -> Path:
    sys.path.insert(0, str(root / "scripts"))
    from storage_paths import select_storage
    return select_storage(root).state_root


def journal(state: Path) -> dict:
    try:
        return json.loads((state / "data/.previous-install/journal.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}   # absent, or being replaced at this moment


def brief(value: dict) -> dict:
    return {"state": value.get("state"), "reason": value.get("reason"),
            "items": {key: item.get("state") for key, item in (value.get("items") or {}).items()}}


def prepare(expected_file: str) -> None:
    expected = load(expected_file)
    large = Path(expected["state_root"]) / LARGE
    large.parent.mkdir(parents=True, exist_ok=True)
    with large.open("wb") as stream:
        block = os.urandom(1024 * 1024)
        for _ in range(SIZE // len(block)):
            stream.write(block)
    expected["written_by_the_old_app"] = [LARGE]
    Path(expected_file).write_text(json.dumps(expected, indent=2), encoding="utf-8")


def find_move(ended: set):
    import psutil
    for process in psutil.process_iter():
        if process.pid in ended:
            continue
        try:
            command = process.cmdline()
        except psutil.Error:
            continue
        if "data" in command and any(part.endswith("previous_install_migration.py") for part in command):
            return process
    return None


def interrupt(how: str, root: Path, expected_file: str, out: str) -> None:
    import psutil
    expected = load(expected_file)
    expected["interrupt"] = how
    Path(expected_file).write_text(json.dumps(expected, indent=2), encoding="utf-8")
    state = state_root(root)
    result = {"how": how, "moves_seen": 0, "interrupted": 0, "wanted": 2 if how == "killed-twice" else 1}
    writer = (Path(expected["state_root"]) / LARGE).open("ab", buffering=0) if how == "changed" else None
    ended: set = set()
    try:
        while result["interrupted"] < result["wanted"]:
            deadline = time.monotonic() + (120 if ended else 900)
            while (move := find_move(ended)) is None and time.monotonic() < deadline:
                time.sleep(0.02)
            if move is None:
                return
            result["moves_seen"] += 1
            copying = False
            try:
                # A move that waits for the older app instead of giving up is
                # right as well: the "older window" closes after two minutes.
                deadline = time.monotonic() + 120
                while move.is_running() and move.status() != psutil.STATUS_ZOMBIE and time.monotonic() < deadline:
                    copying = copying or (journal(state).get("items") or {}).get(FOLDER, {}).get("state") == "copying"
                    if writer:
                        writer.write(b"\0" * 65536)
                    elif copying:
                        move.kill()
                        break
                    time.sleep(0.01)
            except psutil.NoSuchProcess:
                pass
            ended.add(move.pid)
            if not copying:
                return   # it ended before that folder
            result["interrupted"] += 1
    finally:
        if writer:
            writer.close()
        time.sleep(1)
        result["journal"] = brief(journal(state))
        Path(out).write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))


def use(root: Path, expected_file: str) -> None:
    """A learning record, a chat, a note and a lesson, written in the new version."""
    expected = load(expected_file)
    state = state_root(root)
    now = time.time()
    db = sqlite3.connect(state / "data/learning.sqlite3", timeout=30)
    insert(db, "lessons", {"id": "lesson_new", "title": "Written in the new version", "status": "ready", "created_at": "2026-12-23"})
    insert(db, "attempts", {"id": "attempt_new", "lesson_id": "lesson_new", "question": "New?", "answer": "Yes", "created_at": "2026-12-23"})
    db.commit()
    db.close()
    db = sqlite3.connect(state / expected["chat"]["relative"], timeout=30)
    insert(db, "sessions", {"id": "ci_new_session", "title": "Chat in the new version", "created_at": now, "updated_at": now})
    insert(db, "messages", {"session_id": "ci_new_session", "role": "user", "content": "Written in the new version", "created_at": now})
    db.commit()
    db.close()
    for relative in (NOTE, CLASSROOM):
        path = state / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"id": "ci-new", "title": "Written in the new version"}', encoding="utf-8")
    expected["used"] = True
    Path(expected_file).write_text(json.dumps(expected, indent=2), encoding="utf-8")
    print("wrote a learning record, a chat, a note and a lesson")


def one(path: Path, query: str, *values) -> bool:
    db = sqlite3.connect(path, timeout=30)
    try:
        return db.execute(query, values).fetchone()[0] == 1
    except sqlite3.Error:
        return False
    finally:
        db.close()


def check(root: Path, expected: dict, before: dict) -> dict:
    state = state_root(root)
    results: dict = {}

    def record(name, ok, detail=""):
        results[name] = ("PASS" if ok else "FAIL") + (": " + str(detail) if detail else "")

    if expected.get("used"):
        record("new learning record kept", one(state / "data/learning.sqlite3", "SELECT count(*) FROM attempts WHERE id=?", "attempt_new"))
        record("new chat kept", one(state / expected["chat"]["relative"], "SELECT count(*) FROM messages WHERE session_id=?", "ci_new_session"))
        record("new note kept", (state / NOTE).is_file())
        record("new lesson kept", (state / CLASSROOM).is_file())
        try:
            _status, body = upgrade_verify.get("http://127.0.0.1:8011/api/sessions?all_workspaces=true&limit=200")
            record("learning engine lists the new chat", "ci_new_session" in body)
        except Exception as error:  # noqa: BLE001
            record("learning engine lists the new chat", False, type(error).__name__)

    moved = journal(state)
    wanted = ENDS[expected["interrupt"]]
    record(f"the move ended as {wanted}", moved.get("state") == wanted, brief(moved))
    if moved.get("state") == "done":
        return results | upgrade_verify.check(root, expected, before)

    # Something stayed behind. That is right only if each part has a name the
    # desktop can show, and the older installation still holds all of it.
    status = subprocess.run([sys.executable, "-I", "-B", str(root / "scripts/previous_install_migration.py"), "status"],
                            capture_output=True, text=True, encoding="utf-8", timeout=60).stdout.splitlines()
    shown = json.loads(status[-1]) if status else {}
    items = moved.get("items") or {}
    unnamed = [key for key, item in items.items() if item.get("state") not in ("done", "absent") and key not in shown.get("failed", [])]
    record("parts left behind are named", bool(shown.get("failed") or shown.get("incomplete")) and not unnamed,
           {"shown": shown, "unnamed": unnamed})
    if items.get("learning-records", {}).get("state") == "done":
        record("learning records copied", one(state / "data/learning.sqlite3", "SELECT count(*) FROM attempts WHERE id=?",
                                              expected["learning"]["attempt"]))
    record("older installation unchanged", *upgrade_verify.unchanged(expected, before))
    try:
        record("new version serves", upgrade_verify.get("http://127.0.0.1:3791/api/status")[0] == 200)
    except Exception as error:  # noqa: BLE001
        record("new version serves", False, type(error).__name__)
    return results


def main() -> int:
    command, *rest = sys.argv[1:]
    if command == "prepare":
        prepare(rest[0])
    elif command == "interrupt":
        interrupt(rest[0], Path(rest[1]), rest[2], rest[3])
    elif command == "use":
        use(Path(rest[0]), rest[1])
    elif command == "check":
        return upgrade_verify.report(check(Path(rest[0]), load(rest[1]), load(rest[2])), Path(rest[3]))
    else:
        raise SystemExit(f"unknown command {command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
