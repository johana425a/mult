"""First-launch move of an older installation's learner data (synthetic r11.6 layout).

Disposable fixtures only: no services, no model, no Windows registry. The old
installation is hashed before and after every run and must never change.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import previous_install_migration as pim  # noqa: E402

OLD_VERSION = "2026.10.19-r11.6-settings"
NEW_VERSION = "2026.12.21-r11.7"


def write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def tree_hashes(root: Path) -> dict:
    result = {}
    for folder, _directories, names in os.walk(root):
        for name in names:
            path = Path(folder) / name
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


WAL_WRITER = r"""
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA wal_autocheckpoint=0")
db.execute("INSERT INTO attempts(id, lesson_id, question, answer) VALUES ('late', 'lesson_1', 'Only in the write-ahead log', 'kept')")
db.commit()
os._exit(0)  # like a crash: the log is never folded into the main file
"""


def build_old_install(base: Path) -> Path:
    """An r11.6-style installation that has been used for a while."""
    old = base / "DeepSteam"
    write(old / ".deepsteam-installed", f"DeepSteam {OLD_VERSION}\r\n2026-10-20T08:00:00Z\r\n")
    write(old / "scripts" / "desktop_runtime.py", "# program file\n")
    data = old / "data"
    material = write(data / "materials" / "material_1.pdf", b"%PDF-1.4 fake")
    write(data / "uploads" / "note.txt", "uploaded")
    # Portal learning records: the real schema owner creates the file.
    from portal.storage import Store
    store = Store(data)
    with store.connect() as db:
        db.execute("INSERT INTO materials(id,title,filename,path,text,created_at) VALUES(?,?,?,?,?,?)",
                   ("material_1", "Cell biology", "material_1.pdf", str(material), "text", "2026-10-20"))
        snapshot = {"path": str(material), "note": f"read {material} carefully", "pages": 3}
        db.execute("INSERT INTO lessons(id,title,material_id,status,created_at,source_snapshot) VALUES(?,?,?,?,?,?)",
                   ("lesson_1", "Membranes", "material_1", "ready", "2026-10-20", json.dumps(snapshot)))
        db.execute("INSERT INTO attempts(id,lesson_id,question,answer,created_at) VALUES(?,?,?,?,?)",
                   ("attempt_1", "lesson_1", "What is a lipid raft?", "A domain", "2026-10-21"))
        db.execute("INSERT INTO settings(id,value) VALUES(1,?)",
                   (json.dumps({"model_mode": "api", "api_key_protected": "QUJDRA==", "api_key": "sk-plain-should-go"}),))
        db.execute("INSERT INTO harness_secrets(id,protected,created_at) VALUES(?,?,?)",
                   ("hsecret_1", "QUJDRA==", "2026-10-20"))
        db.execute("INSERT INTO harness_state(id,value) VALUES(?,?)",
                   ("current", json.dumps({"route_id": "dsroute_1", "guard": "g" * 40, "secret_ref": "hsecret_1"})))
    subprocess.run([sys.executable, "-c", WAL_WRITER, str(data / "learning.sqlite3")], check=True)
    assert (data / "learning.sqlite3-wal").stat().st_size > 0

    content = data / "deeptutor"
    user = content / ".deeptutor" / "data" / "user"
    user.mkdir(parents=True)
    db = sqlite3.connect(user / "chat_history.db")
    db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, workspace_path TEXT)")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, content TEXT)")
    db.execute("CREATE TABLE practice_review_state (card_id TEXT PRIMARY KEY, due TEXT, ease REAL)")
    db.execute("CREATE VIRTUAL TABLE message_search USING fts5(content)")
    db.execute("INSERT INTO sessions VALUES ('s1', 'Exam prep', ?)", (str(content),))
    db.execute("INSERT INTO messages(session_id, content) VALUES ('s1', ?)", (f"Open {content} please",))
    db.execute("INSERT INTO practice_review_state VALUES ('card_1', '2026-10-25', 2.5)")
    db.execute("INSERT INTO message_search(content) VALUES (?)", (str(content),))
    db.commit()
    db.close()
    mastery = user / "workspace" / "learning" / "mastery" / "mastery.sqlite3"
    mastery.parent.mkdir(parents=True)
    db = sqlite3.connect(mastery)
    db.execute("CREATE TABLE mastery_schema_migrations (version INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE kp_state (kp TEXT PRIMARY KEY, mastery REAL)")
    db.execute("INSERT INTO mastery_schema_migrations VALUES (2)")
    db.execute("INSERT INTO kp_state VALUES ('lipid-raft', 0.6)")
    db.commit()
    db.close()
    write(content / "notes" / "week1.md", "# Week 1\n")
    write(data / "openmaic" / "classrooms" / "c1.json", json.dumps({"id": "c1", "title": "Membranes"}))

    home = old / "runtime" / "deeptutor-home"
    settings = home / "data" / "user" / "settings"
    write(settings / "interface.json", json.dumps({"language": "zh", "theme": "dark"}))
    write(settings / "model_catalog.json", json.dumps({"services": {"llm": {"profiles": [
        {"id": "deepsteam-harness-1", "managed_by": "deepsteam-harness", "api_key": "g" * 40,
         "base_url": "http://127.0.0.1:3796/v1"},
        {"id": "custom-1", "name": "My provider", "api_key": "sk-plain-custom", "base_url": "https://api.example.test/v1"},
        {"id": "custom-2", "name": "Sealed", "api_key": "", "api_key_protected": "c2VhbGVk"},
    ]}}}, indent=2))
    write(settings / "mineru.json", json.dumps({"api_token": "plain-mineru-token", "enabled": True}))
    write(settings / "mcp.json", json.dumps({"servers": {"x": {"env": {"X_TOKEN": "plain-mcp-token"}}}}))
    write(home / "data" / "system" / "user-secrets" / "local" / "private" / "openai-codex" / "credentials.v1.json",
          json.dumps({"access_token": "plain-sign-in", "refresh_token": "plain-refresh", "generation": 1}))
    catalog = home / "data" / "user" / ".runtime" / "workspaces.sqlite3"
    catalog.parent.mkdir(parents=True)
    db = sqlite3.connect(catalog)
    db.execute("CREATE TABLE workspaces (id TEXT PRIMARY KEY, payload TEXT)")
    db.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
    db.execute("INSERT INTO workspaces VALUES ('ws_main', ?)",
               (json.dumps({"kind": "workspace", "path": str(content)}),))
    db.commit()
    db.close()
    write(home / ".deepsteam-defaults-v1.json", json.dumps({"workspace_id": "ws_main", "workspace_path": str(content)}))
    write(home / ".contest-initialized", "1")
    write(home / "data" / "user" / ".runtime" / "catalog.lock", "")

    harness = old / "runtime" / "harness-state"
    write(harness / "control-token", "t" * 48)
    write(harness / "runtime.json", json.dumps({"pid": 1}))
    write(harness / "desktop-ui-token", "u" * 48)
    write(harness / "launch.lock", "")
    profile = harness / "profile"
    write(profile / "credentials.dpapi", "QUJDRA==")
    write(profile / "workspace-folders.json", json.dumps({"schema": 1, "folders": [str(content), "E:\\Notes"]}))
    write(profile / "storage" / "workspaces.json", json.dumps({"ws_main": {"path": str(content), "title": "DeepSteam"}}))
    write(profile / "sessions" / "s1.jsonl",
          json.dumps({"type": "header", "cwd": str(content)}) + "\n" + json.dumps({"type": "text", "text": "hello"}) + "\n"
          # From a PDF or a web page. For Python these end a line, for JSON they do not.
          + json.dumps({"type": "file", "text": "one\u2028two\x85three", "path": str(content / "plot.png")}, ensure_ascii=False) + "\n")
    write(profile / "mcp-servers.json", json.dumps({"servers": {"notes": {
        "command": str(old / "extensions" / "notes" / "server.js"), "env": {"NOTES_API_KEY": "plain-mcp-key", "MODE": "x"}}}}))
    write(old / "extensions" / "registry.json",
          json.dumps({"schema": 1, "extensions": {"notes": {"path": str(old / "extensions" / "notes")}}}))
    write(old / "extensions" / "notes" / "server.js", "console.log(1)\n")

    write(old / "runtime" / "openmaic-standalone" / "data" / "embedded-postgres" / "PG_VERSION", "16\n")
    write(old / "runtime" / "openmaic-standalone" / "data" / "embedded-postgres" / "postmaster.pid", "123\n")
    session = old / "cache" / "desktop-session"
    write(session / "IndexedDB" / "deepsteam_classroom_0.indexeddb.leveldb" / "000003.log", b"classroom quiz record")
    write(session / "Local Storage" / "leveldb" / "000005.ldb", b"theme=dark")
    write(session / "Cache" / "Cache_Data" / "data_0", b"x" * 100)
    write(session / "Service Worker" / "CacheStorage" / "a", b"x")
    write(session / "Cookies", b"cookie jar")
    write(old / "runtime" / "desktop-profile" / "Local State", json.dumps({"os_crypt": {"encrypted_key": "RFBBUEk="}}))
    write(old / "runtime" / "desktop-profile" / "desktop-preferences.json",
          json.dumps({"last_route": "/mastery", "close_action": "tray", "model_ready": True}))
    write(old / "logs" / "portal.log", "log text")
    return old


def build_new_install(base: Path) -> Path:
    """A freshly installed version: only the installer's default settings."""
    new = base / "DeepSteam-r11.7"
    write(new / ".deepsteam-installed", f"DeepSteam {NEW_VERSION}\r\n2026-12-22T00:00:00Z\r\n")
    write(new / "scripts" / "desktop_runtime.py", "# program file\n")
    settings = new / "runtime" / "deeptutor-home" / "data" / "user" / "settings"
    write(settings / "interface.json", json.dumps({"language": "en"}))
    write(new / "runtime" / "deeptutor-home" / ".deepsteam-defaults-v1.json",
          json.dumps({"workspace_id": "ws_fresh", "workspace_path": str(new / "data" / "deeptutor")}))
    (new / "data" / "deeptutor").mkdir(parents=True)
    write(new / "runtime" / "harness-state" / "control-token", "n" * 48)
    return new


class PreviousInstallMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="previous-install-")
        # The app saves resolved paths (storage_paths resolves its roots), so
        # the fixture does too; Windows' TEMP may be an 8.3 short name.
        base = Path(self.temp.name).resolve()
        self.old = build_old_install(base)
        self.base = base
        self.new = build_new_install(base)
        self.old_hashes = tree_hashes(self.old)

    def tearDown(self):
        # The older installation is only ever read.
        self.assertEqual(tree_hashes(self.old), self.old_hashes)
        self.temp.cleanup()

    def migration(self, **options):
        options.setdefault("ports", ())
        options.setdefault("desktop_check", lambda _root: False)
        # The fixture's protected values are stand-ins, not real DPAPI blobs.
        options.setdefault("can_open", lambda _value: True)
        options.setdefault("seal", lambda _name, document: document)
        return pim.Migration(self.new, **options)

    def run_both(self, migration=None):
        migration = migration or self.migration()
        with redirect_stdout(io.StringIO()):
            first = migration.run("profile", self.old)
            self.assertEqual(first["state"], "profile_done", first)
            return migration.run("data", self.old)

    def query(self, database: Path, sql: str, *args):
        db = sqlite3.connect(database)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def test_full_move_keeps_records_and_moves_owned_paths(self):
        journal = self.run_both()
        self.assertEqual(journal["state"], "done", journal)
        self.assertEqual(journal["source"]["version"], OLD_VERSION)
        new_data = self.new / "data"
        learning = new_data / "learning.sqlite3"
        # The write-ahead log was folded into one complete file.
        self.assertFalse((new_data / "learning.sqlite3-wal").exists())
        self.assertEqual(self.query(learning, "SELECT answer FROM attempts WHERE id='late'"), [("kept",)])
        self.assertEqual(self.query(learning, "SELECT count(*) FROM attempts"), [(2,)])
        path, = self.query(learning, "SELECT path FROM materials")[0]
        self.assertEqual(Path(path).resolve(), (new_data / "materials" / "material_1.pdf").resolve())
        snapshot = json.loads(self.query(learning, "SELECT source_snapshot FROM lessons")[0][0])
        self.assertEqual(Path(snapshot["path"]).resolve(), (new_data / "materials" / "material_1.pdf").resolve())
        self.assertIn(str(self.old / "data" / "materials"), snapshot["note"])  # prose stays as written
        # DPAPI values stay; a plain key that slipped into settings does not.
        setting = json.loads(self.query(learning, "SELECT value FROM settings")[0][0])
        self.assertEqual(setting["api_key_protected"], "QUJDRA==")
        self.assertEqual(setting["api_key"], "")
        self.assertEqual(self.query(learning, "SELECT id FROM harness_secrets"), [("hsecret_1",)])

        user = new_data / "deeptutor" / ".deeptutor" / "data" / "user"
        moved, = self.query(user / "chat_history.db", "SELECT workspace_path FROM sessions")[0]
        self.assertEqual(Path(moved).resolve(), (new_data / "deeptutor").resolve())
        self.assertIn(str(self.old), self.query(user / "chat_history.db", "SELECT content FROM messages")[0][0])
        self.assertEqual(self.query(user / "chat_history.db", "SELECT card_id, due FROM practice_review_state"),
                         [("card_1", "2026-10-25")])
        self.assertEqual(self.query(user / "chat_history.db", "SELECT content FROM message_search"),
                         [(str(self.old / "data" / "deeptutor"),)])  # full-text index untouched
        self.assertEqual(self.query(user / "workspace" / "learning" / "mastery" / "mastery.sqlite3",
                                    "SELECT mastery FROM kp_state"), [(0.6,)])
        self.assertTrue((new_data / "deeptutor" / "notes" / "week1.md").exists())
        self.assertTrue((new_data / "openmaic" / "classrooms" / "c1.json").exists())
        self.assertTrue((new_data / "uploads" / "note.txt").exists())

        home = self.new / "runtime" / "deeptutor-home"
        self.assertEqual(json.loads((home / "data/user/settings/interface.json").read_text())["language"], "zh")
        profiles = json.loads((home / "data/user/settings/model_catalog.json").read_text())["services"]["llm"]["profiles"]
        self.assertEqual(profiles[0]["api_key"], "g" * 40)  # desktop connection guard, not a model key
        self.assertEqual(profiles[1]["api_key"], "")         # plain custom key is not carried over
        self.assertEqual(profiles[2]["api_key_protected"], "c2VhbGVk")  # sealed by the model catalog
        self.assertEqual(json.loads((home / "data/user/settings/mineru.json").read_text())["api_token"], "")
        # The catalog and its marker are relocated by the backend's own rebind.
        marker = json.loads((home / ".deepsteam-defaults-v1.json").read_text())
        self.assertEqual(marker["workspace_path"], str(self.old / "data" / "deeptutor"))
        self.assertEqual(json.loads(self.query(home / "data/user/.runtime/workspaces.sqlite3",
                                               "SELECT payload FROM workspaces")[0][0])["path"], marker["workspace_path"])
        self.assertFalse((home / "data/user/.runtime/catalog.lock").exists())

        harness = self.new / "runtime" / "harness-state"
        self.assertFalse((harness / "runtime.json").exists())
        self.assertFalse((harness / "desktop-ui-token").exists())
        self.assertFalse((harness / "launch.lock").exists())
        self.assertFalse((harness / "control-token").exists())  # the new install makes its own
        folders = json.loads((harness / "profile" / "workspace-folders.json").read_text())["folders"]
        self.assertEqual([Path(folders[0]).resolve(), folders[1]], [(new_data / "deeptutor").resolve(), "E:\\Notes"])
        header, _text, shown = map(json.loads, (harness / "profile" / "sessions" / "s1.jsonl").read_text("utf-8").rstrip("\n").split("\n"))
        self.assertEqual(Path(header["cwd"]).resolve(), (new_data / "deeptutor").resolve())
        self.assertEqual(Path(shown["path"]).resolve(), (new_data / "deeptutor" / "plot.png").resolve())
        self.assertEqual(shown["text"], "one\u2028two\x85three")
        servers = json.loads((harness / "profile" / "mcp-servers.json").read_text())["servers"]["notes"]
        self.assertEqual(servers["env"], {"NOTES_API_KEY": "", "MODE": "x"})
        self.assertEqual(Path(servers["command"]).resolve(), (self.new / "extensions" / "notes" / "server.js").resolve())
        self.assertTrue((self.new / "extensions" / "notes" / "server.js").exists())
        self.assertEqual((harness / "profile" / "credentials.dpapi").read_text(), "QUJDRA==")

        server = self.new / "runtime" / "openmaic-standalone" / "data" / "embedded-postgres"
        self.assertTrue((server / "PG_VERSION").exists())
        self.assertFalse((server / "postmaster.pid").exists())
        session = self.new / "cache" / "desktop-session"
        self.assertEqual((session / "IndexedDB" / "deepsteam_classroom_0.indexeddb.leveldb" / "000003.log").read_bytes(),
                         b"classroom quiz record")
        self.assertTrue((session / "Cookies").exists())
        self.assertFalse((session / "Cache").exists())
        self.assertFalse((session / "Service Worker" / "CacheStorage").exists())
        self.assertTrue((self.new / "runtime" / "desktop-profile" / "Local State").exists())
        self.assertFalse((self.new / "logs" / "portal.log").exists())
        self.assertIn("learning-settings", journal["reenter"])
        self.assertIn("workspace-agent", journal["reenter"])
        # Work folders are cleaned up; only the small journal stays.
        self.assertEqual(sorted(os.listdir(self.new / pim.WORK_FOLDER)), ["journal.json"])
        result = pim.summary(journal)
        self.assertEqual(result["state"], "done")
        self.assertIn("learning-records", result["copied"])

    def keys_after_the_move(self):
        """The new version's own reading of the keys, after a move that seals with its own code."""
        journal = self.run_both(self.migration(seal=pim.seal_keys))
        self.assertEqual(journal["state"], "done", journal)
        home = self.new / "runtime" / "deeptutor-home" / "data"
        settings = home / "user" / "settings"
        sign_in, = home.glob("system/user-secrets/*/private/openai-codex/credentials.v1.json")
        readable = "".join(path.read_text(encoding="utf-8") for path in home.rglob("*.json"))
        for key in ("sk-plain-custom", "plain-mineru-token", "plain-mcp-token", "plain-sign-in", "plain-refresh"):
            self.assertNotIn(key, readable)
        from deeptutor.utils.secret_files import unseal
        catalog, mineru, sign_in, mcp = (
            unseal(json.loads(path.read_text(encoding="utf-8")))
            for path in (settings / "model_catalog.json", settings / "mineru.json", sign_in, settings / "mcp.json"))
        self.assertEqual([p["api_key"] for p in catalog["services"]["llm"]["profiles"][:2]], ["g" * 40, "sk-plain-custom"])
        self.assertEqual(mineru, {"api_token": "plain-mineru-token", "enabled": True})
        self.assertEqual(sign_in, {"access_token": "plain-sign-in", "refresh_token": "plain-refresh", "generation": 1})
        # Nobody opens a sealed value in this file, so its token is entered again.
        self.assertEqual(mcp["servers"]["x"]["env"], {"X_TOKEN": ""})
        return journal

    def test_keys_of_the_settings_arrive_sealed(self):
        pim.seal_keys("", None)  # makes the new version's own code importable
        from deeptutor.utils import secret_files

        def protect(text, *, decrypt=False):
            return bytes.fromhex(text).decode() if decrypt else text.encode().hex()

        with patch.object(secret_files, "_protect", protect), patch.object(secret_files, "_can_seal", lambda: True):
            secret_files._open.cache_clear()
            self.keys_after_the_move()
        secret_files._open.cache_clear()

    @unittest.skipUnless(os.name == "nt", "needs Windows DPAPI")
    def test_windows_seals_the_keys_of_the_settings_during_the_move(self):
        self.keys_after_the_move()

    def test_a_key_that_cannot_be_sealed_is_left_behind(self):
        pim.seal_keys("", None)
        from deeptutor.utils import secret_files
        with patch.object(secret_files, "_can_seal", lambda: True), \
                patch.object(secret_files, "_protect", side_effect=OSError("refused")):
            journal = self.run_both(self.migration(seal=pim.seal_keys))
        self.assertEqual(journal["state"], "done", journal)
        settings = self.new / "runtime/deeptutor-home/data/user/settings"
        self.assertNotIn("sk-plain-custom", (settings / "model_catalog.json").read_text(encoding="utf-8"))
        self.assertIn("learning-settings", journal["reenter"])

    def test_catalog_rebind_by_backend_matches_the_moved_folder(self):
        self.run_both()
        import initialize_deepsteam

        class Catalog:
            def __init__(self, path):
                self.path = path

            @contextmanager
            def _catalog_connection(self):
                connection = sqlite3.connect(self.path, isolation_level=None)
                try:
                    yield connection
                    if connection.in_transaction:
                        connection.execute("COMMIT")
                finally:
                    connection.close()

        home = self.new / "runtime" / "deeptutor-home"
        marker = json.loads((home / ".deepsteam-defaults-v1.json").read_text())
        with patch.object(initialize_deepsteam.runtime, "CONTENT", self.new / "data" / "deeptutor"):
            self.assertTrue(initialize_deepsteam.rebind_workspace(Catalog(home / "data/user/.runtime/workspaces.sqlite3"), marker))
        payload = json.loads(self.query(home / "data/user/.runtime/workspaces.sqlite3", "SELECT payload FROM workspaces")[0][0])
        self.assertEqual(Path(payload["path"]), (self.new / "data" / "deeptutor").resolve())

    def test_runs_once(self):
        first = self.run_both()
        stamp = (self.new / "data" / "learning.sqlite3").stat().st_mtime_ns
        with redirect_stdout(io.StringIO()):
            again = self.migration().run("profile", self.old)
            again = self.migration().run("data", self.old)
        self.assertEqual(again["state"], first["state"])
        self.assertEqual(again["finished_at"], first["finished_at"])
        self.assertEqual((self.new / "data" / "learning.sqlite3").stat().st_mtime_ns, stamp)

    def test_interrupted_move_resumes(self):
        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        original = pim.adjust_item
        calls = []

        def crash(item, staged, paths, credentials):
            calls.append(item)
            if item == "learning-content":
                raise KeyboardInterrupt  # power loss in the middle of a copy
            return original(item, staged, paths, credentials)

        with patch.object(pim, "adjust_item", crash), redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                self.migration().run("data", self.old)
        journal = json.loads((self.new / pim.WORK_FOLDER / "journal.json").read_text())
        self.assertEqual(journal["items"]["learning-records"]["state"], "done")
        self.assertEqual(journal["items"]["learning-content"]["state"], "copying")
        # A second crash between setting the defaults aside and renaming.
        journal["items"]["materials"]["state"] = "done"
        with redirect_stdout(io.StringIO()):
            final = self.migration().run("data", self.old)
        self.assertEqual(final["state"], "done", final)
        self.assertTrue((self.new / "data" / "deeptutor" / "notes" / "week1.md").exists())
        self.assertEqual(sorted(os.listdir(self.new / pim.WORK_FOLDER)), ["journal.json"])

    def test_resume_after_crash_during_swap(self):
        migration = self.migration()
        with redirect_stdout(io.StringIO()):
            migration.run("profile", self.old)
        real_rename = pim.rename
        seen = []

        def flaky(source, target):
            seen.append(Path(target))
            if "staging" in str(source) and Path(target).name == "deeptutor":
                raise KeyboardInterrupt
            return real_rename(source, target)

        with patch.object(pim, "rename", flaky), redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                self.migration().run("data", self.old)
        journal = json.loads((self.new / pim.WORK_FOLDER / "journal.json").read_text())
        self.assertEqual(journal["items"]["learning-content"]["state"], "swapping")
        self.assertFalse((self.new / "data" / "deeptutor").exists())
        with redirect_stdout(io.StringIO()):
            final = self.migration().run("data", self.old)
        self.assertEqual(final["state"], "done", final)
        self.assertTrue((self.new / "data" / "deeptutor" / "notes" / "week1.md").exists())

    def test_an_unreadable_item_is_reported_and_the_rest_moves(self):
        real_copy = pim.copy_file

        def denied(source, target, progress, postpone):
            if "uploads" in str(source):
                raise PermissionError(13, "denied")
            return real_copy(source, target, progress, postpone)

        with patch.object(pim, "copy_file", denied):
            journal = self.run_both()
        self.assertEqual(journal["state"], "partial")
        self.assertEqual(journal["items"]["uploads"]["state"], "failed")
        self.assertEqual(journal["items"]["learning-records"]["state"], "done")
        self.assertIn("uploads", pim.summary(journal)["failed"])

    def test_folders_of_the_learner_and_of_extensions_move_whole(self):
        content, notes = self.old / "data" / "deeptutor", self.old / "extensions" / "notes"
        files = [write(content / "Biology" / "Cache" / "L1-L3.md", "# CPU"), write(content / "site" / "yarn.lock", "x@1"),
                 write(content / "site" / "runtime.json", "{}"), write(self.old / "data" / "uploads" / "draft.tmp", "text"),
                 write(notes / "node_modules" / "undici" / "lib" / "cache" / "memory.js", "module.exports = 1\n")]
        self.old_hashes = tree_hashes(self.old)
        self.assertEqual(self.run_both()["state"], "done")
        for path in files:
            moved = self.new / path.relative_to(self.old)
            self.assertTrue(moved.is_file(), moved)
            self.assertEqual(moved.read_bytes(), path.read_bytes())
        # The window's own caches and a stopped process leave nothing behind.
        self.assertFalse((self.new / "cache" / "desktop-session" / "Cache").exists())
        self.assertFalse((self.new / "runtime" / "openmaic-standalone" / "data" / "embedded-postgres" / "postmaster.pid").exists())

    def test_one_bad_file_does_not_hold_back_the_records_beside_it(self):
        user = self.old / "data" / "deeptutor" / ".deeptutor" / "data" / "user"
        whole = (user / "chat_history.db").read_bytes()
        damaged = whole[:100] + b"\xff" * (len(whole) - 100)
        write(user / "workspace" / "cache" / "pages.sqlite3", damaged)
        write(user / "workspace" / "scan.pdf", b"%PDF-1.4 nobody can read this")
        os.chmod(write(user / "workspace" / "marked.json", json.dumps({"path": str(self.old / "data" / "deeptutor")})), 0o444)
        self.old_hashes = tree_hashes(self.old)
        with self.refused("scan.pdf"):
            journal = self.run_both()
        entry = journal["items"]["learning-content"]
        self.assertEqual((entry["state"], entry["left_out"], entry["damaged"]), ("done", 1, 1))
        self.assertEqual(journal["state"], "partial")  # the learner is told about the file
        shown = pim.summary(journal)
        self.assertEqual((shown["failed"], shown["incomplete"]), ([], ["learning-content"]))
        moved = self.new / "data" / "deeptutor" / ".deeptutor" / "data" / "user"
        self.assertEqual(self.query(moved / "chat_history.db", "SELECT id FROM sessions"), [("s1",)])
        self.assertEqual((moved / "workspace" / "cache" / "pages.sqlite3").read_bytes(), damaged)
        self.assertFalse((moved / "workspace" / "scan.pdf").exists())
        self.assertEqual(json.loads((moved / "workspace" / "marked.json").read_text())["path"],
                         str(self.new / "data" / "deeptutor"))

    def test_conversations_that_cannot_be_read_are_not_called_moved(self):
        with self.refused("chat_history.db"):
            journal = self.run_both()
        self.assertIn("learning-content", pim.summary(journal)["failed"])
        self.assertTrue((self.new / "data" / "deeptutor").is_dir())

    def test_a_full_disk_postpones_the_move(self):
        full = sqlite3.OperationalError("database or disk is full")
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
        for owner, name, error in ((pim, "adjust_sqlite", full), (pim.os, "fsync", OSError(28, "No space left on device"))):
            real = getattr(owner, name)
            with self.subTest(name=name):
                with redirect_stdout(io.StringIO()):
                    self.migration().run("profile", self.old)

                def fails(*arguments):
                    if name == "fsync" and "staging" not in os.readlink(f"/proc/self/fd/{arguments[0]}"):
                        return real(*arguments)
                    raise error

                if name == "adjust_sqlite" or os.path.isdir("/proc/self/fd"):
                    with patch.object(owner, name, fails):
                        journal = self.run_both_data()
                    self.assertEqual((journal["state"], journal["reason"]), ("profile_done", "not_enough_space"))
                    self.assertFalse(any(entry["state"] == "failed" for entry in journal["items"].values()))
                    self.assertEqual(os.listdir(self.new / pim.WORK_FOLDER / "staging"), [])
                self.assertEqual(self.run_both_data()["state"], "done")
            self.tearDown()
            self.setUp()

    def run_both_data(self):
        with redirect_stdout(io.StringIO()):
            return self.migration().run("data", self.old)

    @contextmanager
    def refused(self, name, held=False):
        """One file of the older version cannot be opened: nobody may read it,
        or another program holds it. ``open()`` says the same in both cases."""
        real_open = open

        def refuses(path, *arguments, **options):
            if str(path).endswith(name) and str(self.old) in str(path):
                raise PermissionError(13, "Permission denied")  # no winerror from open()
            return real_open(path, *arguments, **options)

        with (patch.object(pim, "open", refuses, create=True), patch.object(pim, "in_use", lambda _path: held),
              patch.object(pim, "LOCKED_WAIT_SECONDS", 0)):
            yield

    def test_a_locked_file_postpones_the_move_but_not_for_ever(self):
        write(self.old / "data" / "deeptutor" / "open.pdf", b"%PDF-1.4 open in another program")
        self.old_hashes = tree_hashes(self.old)
        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        with self.refused("open.pdf", held=True):
            for _launch in range(pim.POSTPONED_AT_MOST):
                journal = self.run_both_data()
                self.assertEqual((journal["state"], journal["reason"]), ("profile_done", "file_in_use"))
                self.assertFalse((self.new / "data" / "deeptutor" / "notes").exists())
            journal = self.run_both_data()
        self.assertEqual(journal["state"], "partial")
        self.assertEqual(journal["items"]["learning-content"]["left_out"], 1)
        self.assertTrue((self.new / "data" / "deeptutor" / "notes" / "week1.md").exists())

    def test_the_records_themselves_get_more_tries(self):
        for name, item in (("learning.sqlite3", "learning-records"), ("chat_history.db", "learning-content")):
            with self.subTest(name=name):
                with redirect_stdout(io.StringIO()):
                    self.migration().run("profile", self.old)
                with self.refused(name, held=True):
                    for _try in range(pim.RECORDS_POSTPONED_AT_MOST):
                        self.assertEqual(self.run_both_data()["reason"], "file_in_use")
                    journal = self.run_both_data()  # the app must open in the end
                self.assertEqual(journal["state"], "partial")
                self.assertEqual(pim.summary(journal)["failed"], [item])
            self.tearDown()
            self.setUp()

    def test_defaults_set_aside_before_a_kill_return(self):
        self.break_off("learning-settings")
        journal_file = self.new / pim.WORK_FOLDER / "journal.json"
        journal = json.loads(journal_file.read_text())
        journal["items"]["learning-settings"]["state"] = "staged"
        journal_file.write_text(json.dumps(journal))
        home, replaced = self.new / "runtime" / "deeptutor-home", self.new / pim.WORK_FOLDER / "replaced" / "learning-settings"
        replaced.mkdir(parents=True)
        home.rename(replaced / home.name)
        write(self.new / pim.WORK_FOLDER / pim.STARTED_NOTE, "")
        self.assertIn("learning-settings", pim.summary(self.run_both_data())["failed"])
        settings = home / "data" / "user" / "settings" / "interface.json"
        self.assertEqual(json.loads(settings.read_text()), {"language": "en"})

    @unittest.skipUnless(os.name == "nt", "file sharing modes exist only on Windows")
    def test_windows_tells_a_held_file_from_a_forbidden_one(self):
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        held = self.old / "data" / "deeptutor" / ".deeptutor" / "data" / "user" / "chat_history.db"
        self.assertFalse(pim.in_use(self.old / "data"))  # a folder is no held file
        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        # Read access and no sharing at all, as an exclusive writer has it.
        handle = kernel32.CreateFileW(str(held), 0x80000000, 0, None, 3, 0, None)
        self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
        try:
            self.assertTrue(pim.in_use(held))
            with patch.object(pim, "LOCKED_WAIT_SECONDS", 0.5):
                journal = self.run_both_data()
        finally:
            kernel32.CloseHandle(handle)
        self.assertEqual((journal["state"], journal["reason"]), ("profile_done", "file_in_use"))
        # A file that this account may not read is not held by anybody.
        forbidden = self.old / "data" / "deeptutor" / "notes" / "week1.md"
        account = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
        subprocess.run(["icacls", str(forbidden), "/deny", f"{account}:(RD)"], check=True, capture_output=True)
        try:
            self.assertFalse(pim.in_use(forbidden))
            journal = self.run_both_data()
        finally:
            subprocess.run(["icacls", str(forbidden), "/remove:d", account], check=True, capture_output=True)
        self.assertEqual((journal["state"], journal["items"]["learning-content"]["left_out"]), ("partial", 1))

    def test_a_file_that_is_let_go_moves_on_the_next_launch(self):
        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        with self.refused("learning.sqlite3", held=True):
            self.assertEqual(self.run_both_data()["reason"], "file_in_use")
        self.assertEqual(self.run_both_data()["state"], "done")

    @contextmanager
    def held_copy(self, folder):
        """A virus scanner has a file open in one of the copies, so Windows refuses to rename its folder."""
        real_replace = os.replace

        def refuses(source, target):
            if "staging" in str(source) and Path(target).name == folder:
                error = PermissionError(13, "Access is denied", str(source))
                error.winerror = 5
                raise error
            return real_replace(source, target)

        with patch.object(pim.os, "replace", refuses), patch.object(pim.time, "sleep", lambda _seconds: None):
            yield

    def test_a_copy_that_another_program_holds_comes_over_on_the_next_try(self):
        held = sqlite3.OperationalError("disk I/O error")
        held.sqlite_errorcode = sqlite3.SQLITE_IOERR_DELETE
        real_adjust = pim.adjust_sqlite

        def fails(database, *arguments):
            if database.name == "chat_history.db":
                raise held
            return real_adjust(database, *arguments)

        for name, holding in (("folder", lambda: self.held_copy("deeptutor")),
                              ("database", lambda: patch.object(pim, "adjust_sqlite", fails))):
            with self.subTest(name=name):
                chats = self.new / "data" / "deeptutor" / ".deeptutor" / "data" / "user" / "chat_history.db"
                with redirect_stdout(io.StringIO()):
                    self.migration().run("profile", self.old)
                with holding():
                    journal = self.run_both_data()
                self.assertEqual((journal["state"], journal["reason"]), ("profile_done", "file_in_use"))
                self.assertEqual(pim.summary(journal)["failed"], [])
                self.assertFalse(chats.exists())
                self.assertTrue((self.new / "data" / "deeptutor").is_dir())  # the default folder is back
                self.assertEqual(self.run_both_data()["state"], "done")
                self.assertEqual(self.query(chats, "SELECT id FROM sessions"), [("s1",)])
            self.tearDown()
            self.setUp()

    def test_a_copy_that_stays_held_does_not_keep_the_app_closed(self):
        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        with self.held_copy("deeptutor"):
            for _try in range(pim.RECORDS_POSTPONED_AT_MOST):
                self.assertEqual(self.run_both_data()["reason"], "file_in_use")
            journal = self.run_both_data()
        self.assertEqual((journal["state"], pim.summary(journal)["failed"]), ("partial", ["learning-content"]))
        self.assertEqual(journal["items"]["learning-settings"]["state"], "done")

    def test_one_held_file_of_the_window_does_not_cost_its_other_parts(self):
        for name, held, state, left_out in (
                ("a copy", lambda: self.held_copy("desktop-session"), "failed", 0),
                ("the original", lambda: self.refused("000003.log", held=True), "done", 1)):
            with self.subTest(name), held(), redirect_stdout(io.StringIO()):
                self.assertEqual(self.migration().run("profile", self.old)["reason"], "file_in_use")
                # The app starts itself once more for them, and then opens.
                self.assertEqual(self.migration().run("profile", self.old)["state"], "profile_done")
                journal = self.run_both_data()
                session = journal["items"]["desktop-session"]
                self.assertEqual((journal["state"], session["state"], session["left_out"]), ("partial", state, left_out))
                self.assertEqual(journal["items"]["desktop-preferences"]["state"], "done")
            self.tearDown()
            self.setUp()

    def test_the_records_are_placed_after_their_log(self):
        # Seen without their log, or taken for what the learner wrote here, they would be lost.
        real_adjust = pim.adjust_item

        def keeps_the_log(item, staged, *arguments):
            stats = real_adjust(item, staged, *arguments)
            if item == "learning-records":
                write(staged / "learning.sqlite3-wal", b"")
            return stats

        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        with patch.object(pim, "adjust_item", keeps_the_log), self.held_copy("learning.sqlite3-wal"):
            self.assertEqual(self.run_both_data()["reason"], "file_in_use")
        self.assertFalse((self.new / "data" / "learning.sqlite3").exists())
        self.assertEqual(self.run_both_data()["state"], "done")
        self.assertEqual(self.query(self.new / "data" / "learning.sqlite3", "SELECT count(*) FROM attempts"), [(2,)])

    def test_a_part_in_its_place_stays_there_when_the_journal_cannot_be_written(self):
        real_write = pim.write_json

        def refuses(path, journal):
            if journal["items"].get("learning-records", {}).get("state") == "done":
                raise PermissionError(13, "Permission denied")
            real_write(path, journal)

        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        with patch.object(pim, "write_json", refuses), self.assertRaises(PermissionError):
            self.run_both_data()  # the window runs the helper once more then
        journal = self.run_both_data()
        self.assertEqual(journal["state"], "done", journal)
        self.assertEqual(self.query(self.new / "data" / "learning.sqlite3", "SELECT count(*) FROM attempts"), [(2,)])

    @unittest.skipUnless(os.name == "nt", "Windows alone refuses to rename a folder with an open file")
    def test_windows_brings_a_held_copy_over_on_the_next_try(self):
        real_adjust, opened = pim.adjust_item, []

        def scanned(item, staged, *arguments):
            stats = real_adjust(item, staged, *arguments)
            if item == "learning-content":
                opened.append(open(staged / "notes" / "week1.md", "rb"))
            return stats

        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        with patch.object(pim, "adjust_item", scanned), patch.object(pim.time, "sleep", lambda _seconds: None):
            journal = self.run_both_data()
            self.assertEqual((journal["state"], journal["reason"]), ("profile_done", "file_in_use"))
            # It is still open, so the first copy cannot be removed either.
            self.assertEqual(self.run_both_data()["reason"], "file_in_use")
        for file in opened:
            file.close()
        self.assertEqual(self.run_both_data()["state"], "done")
        self.assertTrue((self.new / "data" / "deeptutor" / "notes" / "week1.md").exists())
        self.assertEqual(sorted(os.listdir(self.new / pim.WORK_FOLDER)), ["journal.json"])

    def test_a_reopened_older_version_does_not_cost_the_window_profile(self):
        with redirect_stdout(io.StringIO()):
            self.migration().plan(self.old)  # begun, nothing copied yet
            busy = self.migration(desktop_check=lambda _root: True)
            self.assertEqual(busy.run("profile", self.old)["reason"], "previous_running")
            deferred = busy.run("data", self.old, without_profile=True)
        self.assertEqual((deferred["state"], deferred["reason"]), ("copying", "previous_running"))
        self.assertFalse(any(entry["state"] == "failed" for entry in deferred["items"].values()))
        self.assertEqual(self.run_both()["state"], "done")

    def test_an_unreadable_folder_is_reported(self):
        folder = self.old / "data" / "deeptutor" / "notes"
        real_scan = os.scandir

        def refuses(path="."):
            if str(path) in (str(folder), str(pim.longpath(folder))):
                raise PermissionError(13, "Permission denied", str(path))
            return real_scan(path)

        with patch.object(os, "scandir", refuses):
            journal = self.run_both()
        self.assertEqual(journal["state"], "partial")
        self.assertEqual(journal["items"]["learning-content"]["left_out"], 1)

    def test_a_second_helper_waits_for_the_first(self):
        # The desktop was killed, its helper still copies, the app opens again.
        order = []
        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
        folder = self.new / pim.WORK_FOLDER

        def runs(migration, phase, *arguments, **options):
            order.append("second")
            return {"state": "done", "items": {}}

        with patch.object(pim.Migration, "run", runs), redirect_stdout(io.StringIO()) as said:
            with pim.operation_lock(folder / "move.lock"):
                other = threading.Thread(target=pim.main, args=(["data", "--install-root", str(self.new)],))
                other.start()
                # The profile phase is over: the window must not wait for it.
                self.assertEqual(pim.main(["profile", "--install-root", str(self.new)]), 0)
                time.sleep(0.3)
                order.append("first")
            other.join(10)
        self.assertEqual(order, ["first", "second"])
        self.assertIn('"state": "profile_done"', said.getvalue())

    def test_a_refused_rename_leaves_the_defaults_in_place(self):
        real_replace = os.replace

        def refuses(source, target):
            if "staging" in str(source) and Path(target).name == "deeptutor-home":
                raise PermissionError(13, "a scanner reads the folder")
            return real_replace(source, target)

        with patch.object(pim.os, "replace", refuses), patch.object(pim.time, "sleep", lambda _seconds: None):
            journal = self.run_both()
        self.assertEqual(journal["items"]["learning-settings"]["state"], "failed")
        settings = self.new / "runtime" / "deeptutor-home" / "data" / "user" / "settings" / "interface.json"
        self.assertEqual(json.loads(settings.read_text()), {"language": "en"})
        self.assertEqual(sorted(os.listdir(self.new / pim.WORK_FOLDER)), ["journal.json"])

    def break_off(self, item):
        """The helper dies at one item, as when it is stopped from outside."""
        real_adjust = pim.adjust_item

        def dies(key, *arguments):
            if key == item:
                raise KeyboardInterrupt
            return real_adjust(key, *arguments)

        with redirect_stdout(io.StringIO()):
            self.migration().run("profile", self.old)
            with patch.object(pim, "adjust_item", dies), self.assertRaises(KeyboardInterrupt):
                self.migration().run("data", self.old)

    def write_in_the_new_version(self):
        chats = self.new / "data" / "deeptutor" / ".deeptutor" / "data" / "user" / "chat_history.db"
        chats.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(chats)
        db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, title TEXT, workspace_path TEXT)")
        db.execute("INSERT INTO sessions VALUES ('new', 'Written after the update', '')")
        db.commit()
        db.close()
        return chats

    def test_what_is_written_after_a_broken_move_is_never_replaced(self):
        for noted in (True, False):
            with self.subTest(noted=noted):
                self.break_off("learning-content")
                chats = self.write_in_the_new_version()
                if noted:
                    write(self.new / pim.WORK_FOLDER / pim.STARTED_NOTE, "")
                with redirect_stdout(io.StringIO()):
                    journal = self.migration().run("data", self.old)
                self.assertEqual((journal["state"], journal["reason"]), ("partial", "destination_in_use"))
                self.assertEqual(self.query(chats, "SELECT id FROM sessions"), [("new",)])
                self.assertEqual(journal["items"]["learning-records"]["state"], "done")
                self.assertIn("learning-content", pim.summary(journal)["failed"])
                self.assertEqual(sorted(os.listdir(self.new / pim.WORK_FOLDER)), ["journal.json"])
            self.tearDown()
            self.setUp()

    def test_a_move_that_brought_nothing_names_every_part(self):
        self.break_off("learning-records")
        self.write_in_the_new_version()
        shutil.rmtree(self.old / "data" / "materials")
        self.old_hashes = tree_hashes(self.old)
        shown = pim.summary(self.run_both_data())
        self.assertEqual((shown["state"], shown["reason"]), ("partial", "destination_in_use"))
        self.assertIn("learning-records", shown["failed"])
        self.assertIn("learning-content", shown["failed"])
        self.assertNotIn("materials", shown["failed"])  # the older version has none

    def test_settings_changed_after_a_broken_move_stay(self):
        self.break_off("learning-settings")
        settings = self.new / "runtime" / "deeptutor-home" / "data" / "user" / "settings" / "interface.json"
        write(settings, json.dumps({"language": "ja"}))
        write(self.new / pim.WORK_FOLDER / pim.STARTED_NOTE, "")
        with redirect_stdout(io.StringIO()):
            journal = self.migration().run("data", self.old)
        self.assertEqual(json.loads(settings.read_text()), {"language": "ja"})
        self.assertEqual(journal["items"]["learning-content"]["state"], "done")
        self.assertIn("learning-settings", pim.summary(journal)["failed"])

    def test_used_destination_is_never_overwritten(self):
        write(self.new / "data" / "learning.sqlite3", b"already used")
        with redirect_stdout(io.StringIO()):
            journal = self.migration().run("profile", self.old)
        self.assertEqual((journal["state"], journal["reason"]), ("skipped", "destination_in_use"))
        self.assertEqual((self.new / "data" / "learning.sqlite3").read_bytes(), b"already used")
        self.assertFalse((self.new / "cache" / "desktop-session").exists())

    def test_waits_while_the_older_app_runs(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        try:
            with redirect_stdout(io.StringIO()):
                journal = self.migration(ports=(port,)).run("profile", self.old)
            self.assertEqual((journal["state"], journal["reason"]), ("pending", "previous_running"))
            self.assertFalse((self.new / "cache" / "desktop-session").exists())
        finally:
            listener.close()
        journal = self.run_both()
        self.assertEqual(journal["state"], "done")

    def test_window_profile_needs_its_own_launch(self):
        with redirect_stdout(io.StringIO()):
            journal = self.migration().run("data", self.old)
        self.assertEqual(journal.get("reason"), "profile_pending")
        self.assertFalse((self.new / "data" / "learning.sqlite3").exists())
        with redirect_stdout(io.StringIO()):
            journal = self.migration().run("data", self.old, without_profile=True)
        self.assertEqual(journal["state"], "partial")
        self.assertEqual(journal["items"]["desktop-session"]["error"], "profile_in_use")
        self.assertTrue((self.new / "data" / "learning.sqlite3").exists())

    def test_short_on_space_waits(self):
        with redirect_stdout(io.StringIO()):
            journal = self.migration(free_space=lambda _folder: 1024).run("profile", self.old)
        self.assertEqual((journal["state"], journal["reason"]), ("pending", "not_enough_space"))
        self.assertFalse((self.new / "cache" / "desktop-session").exists())

    def test_credentials_this_account_cannot_open_are_dropped(self):
        journal = self.run_both(self.migration(can_open=lambda _value: False))
        learning = self.new / "data" / "learning.sqlite3"
        self.assertEqual(self.query(learning, "SELECT count(*) FROM harness_secrets"), [(0,)])
        self.assertEqual(self.query(learning, "SELECT count(*) FROM harness_state WHERE id='current'"), [(0,)])
        setting = json.loads(self.query(learning, "SELECT value FROM settings")[0][0])
        self.assertNotIn("api_key_protected", setting)
        self.assertFalse((self.new / "runtime/harness-state/profile/credentials.dpapi").exists())
        self.assertIn("model_connection", journal["reenter"])

    def test_no_source_or_newer_source(self):
        (self.old / ".deepsteam-installed").write_text("DeepSteam 2027.01.05-r12.0\r\n")
        self.old_hashes = tree_hashes(self.old)
        with redirect_stdout(io.StringIO()):
            journal = self.migration().run("profile", self.old)
        self.assertEqual(journal["state"], "none")

    def test_finds_a_sibling_folder_without_being_told(self):
        with patch.object(pim, "registered_installs", lambda: []), redirect_stdout(io.StringIO()):
            migration = self.migration()
            self.assertEqual(migration.run("profile")["source"]["program_root"], str(self.old.resolve()))

    def test_version_order(self):
        self.assertLess(pim.version_key("2026.10.19-r11.6-settings"), pim.version_key("2026.12.21-r11.7"))
        self.assertLess(pim.version_key("2026.12.21-r11.7"), pim.version_key("2026.12.21-r11.7.1"))
        self.assertLess(pim.version_key("2026.12.23-r11.8"), pim.version_key("2026.12.23-r11.8.1"))

    def test_any_spelling_of_the_old_folder_is_moved(self):
        short = str(self.old / "data").replace(os.sep, "/")
        paths = pim.PathMap((spelling, str(self.new / "data")) for spelling in pim.spellings(self.old / "data"))
        self.assertIn(str(self.old / "data"), pim.spellings(self.old / "data"))
        self.assertEqual(Path(paths.path(short + "/materials/a.pdf")), self.new / "data" / "materials" / "a.pdf")

    def test_path_map_is_exact(self):
        paths = pim.PathMap([("D:\\DeepSteam\\data", "D:\\DeepSteam-r11.7\\data")])
        self.assertEqual(paths.path("d:/deepsteam/data/materials/a.pdf"), "D:/DeepSteam-r11.7/data/materials/a.pdf")
        self.assertEqual(paths.path("D:\\DeepSteam\\data"), "D:\\DeepSteam-r11.7\\data")
        self.assertIsNone(paths.path("D:\\DeepSteam\\database"))
        self.assertIsNone(paths.path("see D:\\DeepSteam\\data\\x"))
        self.assertEqual(json.loads(paths.text(json.dumps({"p": "D:\\DeepSteam\\data\\x"})))["p"],
                         "D:\\DeepSteam-r11.7\\data\\x")

    def test_command_line_prints_one_result(self):
        script = ROOT / "scripts" / "previous_install_migration.py"
        out = subprocess.run([sys.executable, "-I", "-B", str(script), "status", "--install-root", str(self.new)],
                             check=True, capture_output=True, text=True).stdout.strip().splitlines()
        self.assertEqual(json.loads(out[-1])["event"], "result")


if __name__ == "__main__":
    unittest.main()
