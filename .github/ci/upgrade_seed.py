"""Give a freshly installed older DeepSteam some synthetic learner data (CI only).

Run with the *older* installation's own Python while its services are stopped:

    <old>/runtime/python/python.exe -I -B upgrade_seed.py <old install root> <expected.json>

The learning records go through the older version's own storage code, so the
schema and the DPAPI protection are exactly what that version writes. Tables
the older services created on their first start get one row each, filled from
their real column list. Everything written is listed in expected.json for
upgrade_verify.py. No real credentials exist here: the "key" is a fixed fake.
"""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

OLD = Path(sys.argv[1]).resolve()
EXPECTED = Path(sys.argv[2])
sys.path.insert(0, str(OLD))
sys.path.insert(0, str(OLD / "scripts"))
from storage_paths import select_storage  # noqa: E402  (the older version's own module)
from portal.storage import Store  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from upgrade_rows import insert  # noqa: E402

FAKE_KEY = "sk-ci-not-a-real-key-0123456789"
PLAIN_KEY = "sk-ci-plain-key"
state = select_storage(OLD).state_root
version = (OLD / ".deepsteam-installed").read_text(encoding="utf-8-sig").splitlines()[0].removeprefix("DeepSteam ").strip()
expected: dict = {"old_root": str(OLD), "version": version, "state_root": str(state), "fake_key": FAKE_KEY,
                  "plain_key": PLAIN_KEY}


# 1. Portal learning records, through the older version's own Store.
data = state / "data"
material = data / "materials" / "material_ci.pdf"
material.parent.mkdir(parents=True, exist_ok=True)
material.write_bytes(b"%PDF-1.4 CI material")
store = Store(data)
with store.connect() as db:
    db.execute("INSERT INTO materials(id,title,filename,path,text,created_at) VALUES(?,?,?,?,?,?)",
               ("material_ci", "CI cell biology", "material_ci.pdf", str(material), "membranes", "2026-10-20"))
    db.execute("INSERT INTO lessons(id,title,material_id,status,created_at,source_snapshot) VALUES(?,?,?,?,?,?)",
               ("lesson_ci", "CI membranes", "material_ci", "ready", "2026-10-20",
                json.dumps({"path": str(material), "pages": 1})))
    db.execute("INSERT INTO attempts(id,lesson_id,question,answer,created_at) VALUES(?,?,?,?,?)",
               ("attempt_ci", "lesson_ci", "What is a lipid raft?", "A membrane domain", "2026-10-21"))
secret_ref = store.put_harness_secret(FAKE_KEY)  # real DPAPI for this Windows account
expected["learning"] = {"material": "material_ci", "lesson": "lesson_ci", "attempt": "attempt_ci",
                        "secret_ref": secret_ref, "material_relative": "data/materials/material_ci.pdf"}

# 2. DeepTutor chat history and review state, in the tables r11.6 created.
user = state / "data" / "deeptutor" / ".deeptutor" / "data" / "user"
chat = user / "chat_history.db"
expected["chat"] = None
if chat.is_file():
    db = sqlite3.connect(chat)
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    now = time.time()
    insert(db, "sessions", {"id": "ci_session", "title": "CI exam preparation", "created_at": now, "updated_at": now})
    insert(db, "messages", {"session_id": "ci_session", "role": "user", "content": "Explain lipid rafts", "created_at": now})
    review = None
    if {"notebook_entries", "practice_review_state"} <= tables:
        insert(db, "notebook_entries", {"session_id": "ci_session"} if "session_id" in
               {r[1] for r in db.execute('PRAGMA table_info("notebook_entries")')} else {})
        entry = db.execute("SELECT max(id) FROM notebook_entries").fetchone()[0]
        # r11.6 creates the review state for a new mistake with a trigger.
        if db.execute("SELECT 1 FROM practice_review_state WHERE entry_id=?", (entry,)).fetchone():
            db.execute("UPDATE practice_review_state SET due_at=?, ease=? WHERE entry_id=?", (now + 86400, 2.3, entry))
        else:
            insert(db, "practice_review_state", {"entry_id": entry, "first_wrong_at": now, "due_at": now + 86400, "ease": 2.3})
        review = entry
    db.commit()
    db.close()
    expected["chat"] = {"relative": str(chat.relative_to(state)), "session": "ci_session", "review_entry": review}

# 3. Settings: language, a custom model with a plain key, a workspace folder.
settings = state / "runtime" / "deeptutor-home" / "data" / "user" / "settings"
settings.mkdir(parents=True, exist_ok=True)
interface = settings / "interface.json"
value = json.loads(interface.read_text(encoding="utf-8-sig")) if interface.is_file() else {}
value["language"] = "zh"
interface.write_text(json.dumps(value), encoding="utf-8")
catalog_file = settings / "model_catalog.json"
catalog = json.loads(catalog_file.read_text(encoding="utf-8-sig")) if catalog_file.is_file() else {}
profiles = catalog.setdefault("services", {}).setdefault("llm", {}).setdefault("profiles", [])
profiles.append({"id": "ci-custom", "name": "CI custom provider", "binding": "openai", "base_url": "https://api.example.invalid/v1",
                 "api_key": PLAIN_KEY, "models": [{"id": "ci-model", "name": "ci", "model": "ci"}]})
catalog_file.write_text(json.dumps(catalog, indent=2), encoding="utf-8")
external = Path("D:/ci/external-notes")
external.mkdir(parents=True, exist_ok=True)
(external / "readme.md").write_text("external workspace", encoding="utf-8")
folders_file = state / "runtime" / "harness-state" / "profile" / "workspace-folders.json"
folders_file.parent.mkdir(parents=True, exist_ok=True)
folders = json.loads(folders_file.read_text(encoding="utf-8-sig")) if folders_file.is_file() else {"schema": 1, "folders": []}
folders.setdefault("folders", []).append(str(external))
folders_file.write_text(json.dumps(folders), encoding="utf-8")
expected["external_folder"] = str(external)

# 4. Window profile: a stand-in for a classroom record in browser storage.
record = state / "cache" / "desktop-session" / "IndexedDB" / "deepsteam_classroom_0.indexeddb.leveldb" / "000003.log"
record.parent.mkdir(parents=True, exist_ok=True)
record.write_bytes(b"CI classroom quiz record")
expected["browser_record"] = str(record.relative_to(state))
prefs = state / "runtime" / "desktop-profile" / "desktop-preferences.json"
prefs.parent.mkdir(parents=True, exist_ok=True)
if not prefs.exists():
    prefs.write_text(json.dumps({"close_action": "quit"}), encoding="utf-8")

# 5. A finished chat in the Harness, filed by the older version's own Host.
from runtime_paths import node_executable  # noqa: E402
chat_file = EXPECTED.with_name("harness-chat.json")
seeded = subprocess.run([str(node_executable()), str(Path(__file__).resolve().with_name("upgrade_seed_chat.mjs")),
                         str(OLD), str(state), str(chat_file)],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
if seeded.returncode:
    raise SystemExit("The older version's Host stored no chat:\n" + seeded.stdout.decode("utf-8", "replace")[-4000:])
expected["harness_chat"] = json.loads(chat_file.read_text(encoding="utf-8"))

EXPECTED.write_text(json.dumps(expected, indent=2), encoding="utf-8")
print(json.dumps(expected, indent=2))
