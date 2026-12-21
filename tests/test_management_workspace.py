"""Exercise isolated workspace migration and Host coordination without a server.

Run runtime/python/python.exe -B tests/test_management_workspace.py twice,
once with --runtime to exercise the second installed Python package.
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
MODE = "python/Lib/site-packages" if "--runtime" in sys.argv else "deeptutor-packages"
if "--runtime" in sys.argv:
    sys.argv.remove("--runtime")
PACKAGE = ROOT / "runtime" / MODE
sys.path[:0] = [str(PACKAGE), str(ROOT)]
from integration.harness_bridge import HarnessError
from integration.workspace_management import WorkspaceManager


class LocalHost:
    """Synthetic durable registrations. No HTTP, tools or provider calls."""
    def __init__(self, service, path):
        self.service = service
        self.rows = [dict(id="old-host", path=str(path), name="Study",
                          archived=False, session_ids=["workspace-old"])]
        self.requests = []
        self.fail = False

    async def native_workspace_service(self, method, path):
        if (method, path) != ("GET", "workspaces"):
            raise AssertionError("Unexpected write to learning workspace")
        self.service.assert_available()
        return {"workspaces": self.service.list_workspaces(include_previous_paths=True)}

    async def host(self, method, path, body=None):
        if path != "/workspaces":
            raise AssertionError("Unexpected Host method")
        if method == "GET":
            return {"workspaces": deepcopy(self.rows)}
        if method != "POST":
            raise AssertionError("Unexpected Host write")
        self.requests.append(body["path"])
        if self.fail:
            raise HarnessError("workspace_unavailable", "offline")
        row = dict(id="host-" + str(len(self.rows)), path=body["path"], name=body["name"],
                   archived=False, session_ids=[])
        self.rows.insert(0, row)
        return {"workspace": deepcopy(row)}


class WorkspaceMigrationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        parent = Path(tempfile.gettempdir()).resolve()
        folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="ds-catalog-", dir=parent))
        cls.home = Path(folder).resolve(strict=True)
        assert cls.home.parent == parent and cls.home.name.startswith("ds-catalog-")
        print("Isolated migration fixtures", cls.home, MODE)
        stack.enter_context(patch.dict(os.environ, DEEPTUTOR_HOME=folder, DEEPSTEAM_STATE_ROOT=folder,
            DEEPTUTOR_WORKSPACE_ROOT="", DEEPTUTOR_VERSION_CHECK_ENABLED="false",
            LITELLM_LOCAL_MODEL_COST_MAP="True"))
        with patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")):
            from deeptutor.services.workspace import catalog, service
        cls.catalog = catalog
        cls.module = service
        if Path(catalog.__file__).resolve() != (PACKAGE / "deeptutor/services/workspace/catalog.py").resolve():
            raise AssertionError("Wrong package loaded")
        stack.enter_context(patch.object(catalog, "_owner_id", return_value="test-owner"))
        stack.enter_context(patch.object(service, "get_current_user", return_value=SimpleNamespace(
            is_admin=True, id="test-owner")))
        # A test failure must never issue a signal, even on the original code.
        stack.enter_context(patch.object(os, "kill", side_effect=AssertionError("Signals forbidden")))

    def setUp(self):
        # Windows asyncio creates an internal wake-up socket pair before setUp.
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")))
        self.base = self.home / self._testMethodName
        self.old, self.new = self.base / "before", self.base / "after"
        self.old.mkdir(parents=True)
        self.src = self.old / "sample.txt"
        self.src.write_text("synthetic course", encoding="utf-8")
        self.service = self.module.ContentWorkspaceService()
        self.service._catalog_file = lambda: self.base / "catalog.sqlite3"
        self.service._ensure_builtin_workspaces = lambda: None
        self.service._default_root = lambda: self.base / "default"
        self.service._read_settings = lambda: {}
        self.service._managed_root = lambda: self.base / "managed"
        self.service._assert_allowed_root = lambda p: p.relative_to(self.base)
        self.key = "ws_" + "a" * 32
        self.service._save_registration(dict(workspace_id=self.key, owner_id="test-owner",
            display_name="Study", kind="workspace", path=str(self.old), archived=False,
            created_at="2026-01-01T00:00:00Z"))
        self.host = LocalHost(self.service, self.old)
        self.manager = WorkspaceManager(self.host)

    def migrate(self, destination):
        with self.service.maintenance():
            with self.assertRaises(self.module.WorkspaceError):
                self.service.assert_available()
            self.service.migrate_workspace(self.key, str(destination))

    def test_listing_does_not_create_outputs_or_probe(self):
        for archived in (False, True):
            self.service.update_workspace(self.key, archived=archived)
            self.assertEqual(self.service.list_workspaces()[0]["status"], "ready")
            self.assertFalse((self.old / "outputs").exists())
        (self.old / "outputs").mkdir()
        with patch.object(Path, "touch", side_effect=AssertionError("Unexpected write probe")):
            self.assertEqual(self.service.list_workspaces()[0]["status"], "ready")
        with patch.object(os, "access", side_effect=lambda p, mode: mode == os.R_OK):
            self.assertEqual(self.service.list_workspaces()[0]["status"], "invalid")
        self.assertEqual(list((self.old / "outputs").iterdir()), [])

    def test_missing_or_occupied_output_is_not_created_or_overwritten(self):
        self.assertEqual(self.service._catalog_status(str(self.new))["status"], "invalid")
        self.assertFalse(self.new.exists())
        output = self.old / "outputs"
        output.write_text("untouched", encoding="utf-8")
        self.assertEqual(self.service.list_workspaces()[0]["status"], "invalid")
        self.assertEqual(output.read_text(encoding="utf-8"), "untouched")

    def test_legacy_setting_and_new_registration_cannot_restore_old_root(self):
        self.migrate(self.new)
        self.service._read_settings = lambda: dict(active_workspace_id="legacy",
            bindings=[dict(id="legacy", path=str(self.old))])
        self.assertEqual(self.service.current_binding().root, self.new)
        with self.assertRaisesRegex(self.module.WorkspaceError, "moved"):
            self.service.create_workspace("Study", str(self.old))
        with self.assertRaisesRegex(self.module.WorkspaceError, "moved"):
            self.service.set_workspace(str(self.old))
        self.assertFalse((self.old / "outputs").exists())
        self.assertEqual([row["path"] for row in self.service.list_workspaces()], [str(self.new)])

    async def test_history_and_new_registration_across_two_migrations(self):
        old = str(self.old)
        self.assertEqual((await self.manager.metadata(old))["workspace"]["workspace_id"], self.key)
        self.migrate(self.new)
        # This runs immediately, with the pre-migration catalog still cached.
        moved = (await self.manager.metadata(old))["workspace"]
        self.assertEqual(moved["status"], "migrated")
        self.assertTrue(moved["read_only"])
        self.assertEqual(moved["migrated_to"], str(self.new))
        first, second = await asyncio.gather(self.manager.harness_catalog(), self.manager.harness_catalog())
        self.assertEqual(first, second)
        self.assertEqual(self.host.requests, [str(self.new)])
        self.assertEqual([row["path"] for row in first["workspaces"] if not row["archived"]], [str(self.new)])
        history = next(row for row in first["workspaces"] if row["id"] == "old-host")
        self.assertEqual(history["session_ids"], ["workspace-old"])
        self.assertIsNone(history["native_workspace_id"])
        for operation in (self.manager.register({"path": old}),
                          self.manager.manage("old-host", {"archived": False})):
            with self.assertRaises(HarnessError) as failure:
                await operation
            self.assertEqual(failure.exception.code, "workspace_migrated")
        final = self.base / "latest"
        self.migrate(final)
        rows = (await self.manager.harness_catalog())["workspaces"]
        self.assertEqual([r["path"] for r in rows if not r["archived"]], [str(final)])
        self.assertEqual([r["migrated_to"] for r in rows if r["archived"]], [str(final)] * 2)
        self.assertNotIn("previous_paths", self.service.list_workspaces()[0])
        for folder in (self.old, self.new, final):
            self.assertEqual((folder / "sample.txt").read_text(encoding="utf-8"), "synthetic course")
            self.assertFalse((folder / "outputs").exists())

    async def test_unavailable_destination_keeps_history_and_retries(self):
        self.migrate(self.new)
        self.host.fail = True
        old, = (await self.manager.harness_catalog())["workspaces"]
        self.assertEqual(old["registration_error"], "workspace_unavailable")
        self.assertTrue(old["archived"])
        self.host.fail = False
        self.assertEqual(len((await self.manager.harness_catalog())["workspaces"]), 2)

    async def test_archived_destination_is_not_reopened(self):
        self.migrate(self.new)
        self.service.update_workspace(self.key, archived=True)
        rows = (await self.manager.harness_catalog())["workspaces"]
        self.assertEqual(self.host.requests, [])
        self.assertTrue(all(row["archived"] for row in rows))

    async def test_unmapped_learning_and_standalone_folders_do_not_autolink(self):
        self.host.rows[0]["path"] = str(self.base / "independent")
        self.migrate(self.new)
        rows = (await self.manager.harness_catalog())["workspaces"]
        self.assertEqual(self.host.requests, [])
        self.assertFalse(rows[0]["archived"])
        self.assertIsNone(rows[0]["native_workspace_id"])

    async def test_live_lock_blocks_fresh_metadata_until_released(self):
        await self.manager.metadata(str(self.old))
        with self.service.maintenance(), self.assertRaises(self.module.WorkspaceError):
            await self.manager.metadata(str(self.old))
        self.assertEqual((await self.manager.metadata(str(self.old)))["workspace"]["workspace_id"], self.key)

    async def test_internal_route_returns_history_only_to_harness_and_honors_lock(self):
        from fastapi import FastAPI, HTTPException
        from integration.deeptutor_shared_provider import install_routes
        app = FastAPI()
        install_routes(app, token_loader=lambda: "local-test",
                       workspace_service_factory=lambda: self.service)
        endpoint = next(route.endpoint for route in app.routes
                        if getattr(route, "path", "") == "/api/contest/internal/workspaces")
        request = SimpleNamespace(headers={"authorization": "Bearer local-test"})
        with self.service.maintenance(), self.assertRaises(HTTPException) as blocked:
            await endpoint(request)
        self.assertEqual(blocked.exception.status_code, 409)
        self.migrate(self.new)
        rows = (await endpoint(request))["workspaces"]
        self.assertEqual(rows[0]["previous_paths"], [str(self.old)])
        self.assertNotIn("previous_paths", self.service.list_workspaces()[0])

    def test_windows_termination_check_cannot_signal_or_unlock_unknown_pid(self):
        kernel = SimpleNamespace(OpenProcess=Mock(return_value=0x100000001),
                                 WaitForSingleObject=Mock(return_value=258), CloseHandle=Mock())
        fake = SimpleNamespace(WinDLL=Mock(return_value=kernel),
            wintypes=SimpleNamespace(DWORD=int, BOOL=int, HANDLE=object),
            get_last_error=Mock(return_value=5), set_last_error=Mock())
        with patch.dict(sys.modules, {"ctypes": fake}), patch.object(self.catalog, "os",
                SimpleNamespace(name="nt", getpid=lambda: 100)):
            gone = self.catalog._migration_owner_gone
            for pid in (None, True, -1, 0, 100, 2**32, "wrong"):
                self.assertFalse(gone(pid))
            kernel.OpenProcess.assert_not_called()
            self.assertFalse(gone(200))
            kernel.OpenProcess.assert_called_once_with(0x00100000, False, 200)
            kernel.WaitForSingleObject.assert_called_once_with(0x100000001, 0)
            kernel.CloseHandle.assert_called_once_with(0x100000001)
            kernel.WaitForSingleObject.return_value = 0xFFFFFFFF
            self.assertFalse(gone(200))
            kernel.WaitForSingleObject.return_value = 0
            self.assertTrue(gone(200))
            kernel.OpenProcess.return_value = 0
            self.assertFalse(gone(200))
            fake.get_last_error.return_value = 87
            self.assertTrue(gone(200))

    def test_stale_lock_requires_exact_old_row(self):
        old = json.dumps({"host":socket.gethostname(), "pid":2222, "id":"old"}, separators=(",", ":"))
        def replace(value):
            with self.service._catalog_connection() as db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES ('migration',?)", (value,))
        replace(old)
        with patch.object(self.catalog, "_migration_owner_gone", return_value=True):
            self.service.assert_available()
            self.assertIsNone(self.service._catalog_metadata("migration"))
        replace(old)
        def raced(pid):
            replace(json.dumps({"host":socket.gethostname(), "pid":4444, "id":"new"}))
            return True
        with patch.object(self.catalog, "_migration_owner_gone", side_effect=raced):
            with self.assertRaises(self.module.WorkspaceError):
                self.service.assert_available()
        self.assertEqual(self.service._catalog_metadata("migration")["id"], "new")
        for malformed in ("null", "false", "{}", "{", '{"host":"other","pid":10,"id":"X"}'):
            replace(malformed)
            with self.assertRaises(self.module.WorkspaceError):
                self.service.assert_available()


if __name__ == "__main__":
    unittest.main(verbosity=2)
