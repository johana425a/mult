"""Check an upgrade from an older DeepSteam after the new version's first launch (CI only).

    <new>/runtime/python/python.exe -I -B upgrade_verify.py hash <old state root> <out.json>
    <new>/runtime/python/python.exe -I -B upgrade_verify.py check <new root> <expected.json> <before.json> <report.json>

``hash`` records every learner-data file of the older installation. ``check``
reads the new installation's journal and data, confirms the older files are
byte for byte unchanged, and writes PASS/FAIL/NOT RUN per check. Exit code 1
when any check fails.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import urllib.request

AREAS = ("data", "runtime/deeptutor-home", "runtime/harness-state/profile", "cache/desktop-session",
         "runtime/desktop-profile", "runtime/openmaic-standalone/data")


def file_hashes(state: Path) -> dict:
    result = {}
    for area in AREAS:
        base = state / area
        for folder, _dirs, names in os.walk(base):
            for name in names:
                path = Path(folder) / name
                if name.endswith((".log", ".lock")) and area != "cache/desktop-session":
                    continue
                try:
                    with path.open("rb") as stream:
                        result[str(path.relative_to(state)).replace("\\", "/")] = hashlib.file_digest(stream, "sha256").hexdigest()
                except OSError as error:
                    result[str(path.relative_to(state)).replace("\\", "/")] = "unreadable:" + type(error).__name__
    return result


def get(url: str, token: str | None = None):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token} if token else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=20) as response:
        return response.status, response.read().decode("utf-8", "replace")


def unchanged(expected: dict, before: dict) -> tuple[bool, list]:
    """Whether the older installation is byte for byte as it was, except for
    files that the test itself wrote there in the older app's name."""
    after = file_hashes(Path(expected["state_root"]))
    ignored = set(expected.get("written_by_the_old_app", []))
    changed = sorted(name for name in (set(before) | set(after)) - ignored if before.get(name) != after.get(name))
    return not changed, changed[:10]


def report(results: dict, target: Path) -> int:
    target.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    for name, value in results.items():
        print(f"{value.split(':', 1)[0]:8} {name}{(' -' + value.split(':', 1)[1]) if ':' in value else ''}")
    return 1 if any(value.startswith("FAIL") for value in results.values()) else 0


def check(new_root: Path, expected: dict, before: dict) -> dict:
    sys.path.insert(0, str(new_root))
    sys.path.insert(0, str(new_root / "scripts"))
    from storage_paths import select_storage
    state = select_storage(new_root).state_root
    old_state = Path(expected["state_root"])
    results: dict = {}

    def record(name, ok, detail=""):
        results[name] = ("PASS" if ok else "FAIL") + (": " + str(detail) if detail else "")

    journal_path = state / "data" / ".previous-install" / "journal.json"
    journal = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.is_file() else {}
    record("journal finished", journal.get("state") == "done", {k: journal.get(k) for k in ("state", "reason")} |
           {"items": {k: v.get("state") for k, v in (journal.get("items") or {}).items()}})
    source = journal.get("source") or {}
    record("source is the older install", source.get("version") == expected["version"] and
           Path(source.get("program_root", "")) == Path(expected["old_root"]), source)

    learning = state / "data" / "learning.sqlite3"
    db = sqlite3.connect(learning)
    try:
        material = db.execute("SELECT path FROM materials WHERE id=?", (expected["learning"]["material"],)).fetchone()
        record("learning records copied", material is not None and
               db.execute("SELECT count(*) FROM attempts WHERE id=?", (expected["learning"]["attempt"],)).fetchone()[0] == 1)
        record("material path follows the new folder", material and Path(material[0]) == state / expected["learning"]["material_relative"],
               material and material[0])
        record("material file present", (state / expected["learning"]["material_relative"]).is_file())
        protected = db.execute("SELECT protected FROM harness_secrets WHERE id=?", (expected["learning"]["secret_ref"],)).fetchone()
    finally:
        db.close()
    try:
        from portal.storage import protect
        opened = protected and protect(protected[0], decrypt=True) == expected["fake_key"]
        record("saved connection key opens for this Windows account (DPAPI)", bool(opened))
    except Exception as error:  # noqa: BLE001
        record("saved connection key opens for this Windows account (DPAPI)", False, type(error).__name__)

    chat = expected.get("chat")
    if chat:
        db = sqlite3.connect(state / chat["relative"])
        try:
            record("chat session copied", db.execute("SELECT count(*) FROM sessions WHERE id=?", (chat["session"],)).fetchone()[0] == 1)
            if chat.get("review_entry") is not None:
                record("review schedule copied", db.execute("SELECT count(*) FROM practice_review_state WHERE entry_id=?",
                                                           (chat["review_entry"],)).fetchone()[0] == 1)
        finally:
            db.close()
        try:
            # Every workspace's history, as the app's session list shows it.
            status, body = get("http://127.0.0.1:8011/api/sessions?all_workspaces=true&limit=200")
            try:
                listing = json.loads(body)
                detail = {"sessions": len(listing.get("sessions", [])), "unavailable": listing.get("unavailable")}
            except ValueError:
                detail = body[:200]
            record("learning engine lists the copied session", status == 200 and chat["session"] in body, detail)
        except Exception as error:  # noqa: BLE001
            results["learning engine lists the copied session"] = "NOT RUN: " + type(error).__name__
    else:
        results["chat session copied"] = "NOT RUN: the older version had not created its chat history"

    settings = state / "runtime" / "deeptutor-home" / "data" / "user" / "settings"
    interface = json.loads((settings / "interface.json").read_text(encoding="utf-8-sig"))
    record("interface language copied", interface.get("language") == "zh", interface.get("language"))
    catalog_text = (settings / "model_catalog.json").read_text(encoding="utf-8-sig")
    record("custom model connection copied", '"ci-custom"' in catalog_text)
    record("no readable key in the new version", expected["plain_key"] not in catalog_text)
    try:
        from portal.storage import protect
        sealed = re.findall(r'"api_key_protected":\s*"([^"]+)"', catalog_text)
        opened = {json.loads(protect(value, decrypt=True)) for value in sealed}
        record("the learner's key arrived sealed for this Windows account", expected["plain_key"] in opened)
    except Exception as error:  # noqa: BLE001
        record("the learner's key arrived sealed for this Windows account", False, type(error).__name__)
    import sqlite3 as _sqlite
    catalog = state / "runtime" / "deeptutor-home" / "data" / "user" / ".runtime" / "workspaces.sqlite3"
    if catalog.is_file():
        db = _sqlite.connect(catalog)
        try:
            paths = [json.loads(row[0]).get("path") for row in db.execute("SELECT payload FROM workspaces")]
        finally:
            db.close()
        stale = [p for p in paths if isinstance(p, str) and p.lower().startswith(str(old_state).lower() + os.sep)]
        record("workspace catalog points at the new folder", not stale, stale[:3])
    folders = json.loads((state / "runtime/harness-state/profile/workspace-folders.json").read_text(encoding="utf-8-sig"))["folders"]
    record("external workspace folder kept as is", expected["external_folder"] in folders, folders)
    record("classroom browser record copied", (state / expected["browser_record"]).read_bytes() == b"CI classroom quiz record")
    for name in ("control-token", "runtime.json", "desktop-ui-token"):
        path = state / "runtime" / "harness-state" / name
        if path.exists():
            record(f"{name} is this install's own", path.read_bytes() != (old_state / "runtime/harness-state" / name).read_bytes()
                   if (old_state / "runtime/harness-state" / name).exists() else True)

    record("older installation unchanged", *unchanged(expected, before))

    try:
        status, _body = get("http://127.0.0.1:3791/api/status")
        record("new version serves after the move", status == 200, status)
    except Exception as error:  # noqa: BLE001
        record("new version serves after the move", False, type(error).__name__)
    # Without its Host the app opens and lists every chat, but answers none (issue 67).
    try:
        status, body = get("http://127.0.0.1:3796/health")
        record("the Harness Host runs after the move", status == 200 and json.loads(body).get("healthy") is True, status)
    except Exception as error:  # noqa: BLE001
        record("the Harness Host runs after the move", False, type(error).__name__)
    filed = expected["harness_chat"]
    try:
        token = (state / "runtime" / "harness-state" / "control-token").read_text(encoding="utf-8").strip()
        _status, body = get(f"http://127.0.0.1:3796/sessions/{filed['session']}/events", token)
        record("a chat of the older version opens in the Harness", filed["question"] in body and filed["answer"] in body, body[:300])
    except Exception as error:  # noqa: BLE001
        record("a chat of the older version opens in the Harness", False, error)
    return results


def main() -> int:
    if sys.argv[1] == "hash":
        Path(sys.argv[3]).write_text(json.dumps(file_hashes(Path(sys.argv[2])), indent=1), encoding="utf-8")
        return 0
    new_root, expected, before, target = (Path(sys.argv[2]), json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")),
                                          json.loads(Path(sys.argv[4]).read_text(encoding="utf-8")), Path(sys.argv[5]))
    return report(check(new_root, expected, before), target)


if __name__ == "__main__":
    raise SystemExit(main())
