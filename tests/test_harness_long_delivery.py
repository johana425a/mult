"""Offline end-to-end snapshot and export checks for deep Windows workspaces."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime" / "deeptutor-packages"))


def _fixture_path(path: Path) -> Path:
    """Let the fixture create and clean long files independently of the service."""
    if os.name != "nt" or str(path).startswith("\\\\?\\"):
        return path
    raw = str(path)
    return Path("\\\\?\\UNC\\" + raw[2:] if raw.startswith("\\\\") else "\\\\?\\" + raw)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        temp = Path(tempfile.gettempdir()).resolve()
        name = stack.enter_context(tempfile.TemporaryDirectory(dir=_fixture_path(temp), prefix="ds-publish-"))
        cls.home = temp / Path(name).name
        stack.enter_context(patch.dict(os.environ, DEEPTUTOR_HOME=str(cls.home),
            DEEPSTEAM_STATE_ROOT=str(cls.home), DEEPTUTOR_WORKSPACE_ROOT=str(cls.home),
            DEEPTUTOR_VERSION_CHECK_ENABLED="false", LITELLM_LOCAL_MODEL_COST_MAP="True"))
        from deeptutor.services.workspace import service
        cls.module = service

    def setUp(self):
        from deeptutor.services.workspace.context import WorkspaceScope, workspace_context
        stack = ExitStack()
        self.addCleanup(stack.close)
        # Keep the parent short enough to create .publish-* without special
        # handling, but make the final SHA-256 path exceed MAX_PATH.
        folder = self.home / self._testMethodName
        self.root = folder / ("w" * max(1, 115 - len(str(folder)) - 1))
        self.private = self.root / ".deeptutor" / "data" / "user" / "workspace"
        _fixture_path(self.root / "outputs").mkdir(parents=True)
        self.binding = self.module.WorkspaceBinding("ws_" + "a" * 32, self.root, "test")
        self.service = self.module.get_content_workspace_service()
        stack.enter_context(workspace_context(WorkspaceScope(self.binding.workspace_id, self.home, self.root)))
        paths = stack.enter_context(patch("deeptutor.services.path_service.get_path_service"))
        paths.return_value.get_workspace_dir.return_value = self.private
        stack.enter_context(patch.object(self.service, "binding_by_id", return_value=self.binding))
        self.data = "Harness immutable delivery 文本\n".encode()
        self.digest = hashlib.sha256(self.data).hexdigest()

    async def test_publish_preview_download_and_republish(self):
        from deeptutor.api.routers.file_preview import _read_bounded, _resolve_authorized_file
        from deeptutor.api.routers.workspace import read_workspace_item
        from deeptutor.services.session.artifact_attachments import _resolve_artifact_path
        relative = "outputs/.harness-deliveries/" + self.digest + "/报告.txt"
        source = _fixture_path(self.root / relative)
        source.parent.mkdir(parents=True)
        source.write_bytes(self.data)
        expected = self.private / "workspace_presentations" / self.binding.workspace_id / "blobs" / self.digest
        self.assertGreater(len(str(expected)), 260)
        item, = self.service.publish(self.binding, [{"path": relative}])
        duplicate, = self.service.publish(self.binding, [{"path": relative}])
        self.assertEqual(item, duplicate)
        self.assertEqual((item.relative_path, item.sha256), (relative, self.digest))
        self.assertNotIn(str(self.root), json.dumps(item.to_dict(), ensure_ascii=False))
        self.assertTrue(item.url.endswith("?dt_workspace=" + self.binding.workspace_id))
        source.write_bytes(b"revision two")
        updated, = self.service.publish(self.binding, [{"path": relative}])
        self.assertNotEqual(updated.workspace_item_id, item.workspace_item_id)
        path, filename = _resolve_authorized_file(urlsplit(item.url).path, {})
        self.assertEqual(filename, "报告.txt")
        self.assertEqual(path.name, self.digest)
        self.assertEqual(_read_bounded(path), self.data)
        self.assertEqual(_resolve_artifact_path(item.url).read_bytes(), self.data)
        self.assertEqual(_fixture_path(expected).read_bytes(), self.data)
        response = await read_workspace_item(item.workspace_id, item.workspace_item_id)
        events = []
        async def send(event):
            events.append(event)
        await response({"type": "http", "method": "GET", "headers": []}, None, send)
        self.assertEqual(b"".join(e.get("body", b"") for e in events), self.data)
        self.assertEqual(response.headers["etag"], '"' + self.digest + '"')
        for directory in ("items", "blobs"):
            entries = list((_fixture_path(expected).parent.parent / directory).iterdir())
            self.assertEqual(len(entries), 2)

    async def test_general_workspace_and_deep_private_storage(self):
        from deeptutor.services.workspace.context import WorkspaceScope, workspace_context
        private = self.private / ("nested" * 21)
        self.assertGreater(len(str(private)), 260)
        with workspace_context(WorkspaceScope("", self.home, self.root)), \
                patch.object(self.module, "get_path_service") as paths:
            paths.return_value.get_runtime_state_dir.return_value = private
            (self.root / "outputs" / "sample.txt").write_bytes(self.data)
            item, = self.service.publish(self.binding, [{"path": "outputs/sample.txt"}])
            args = (item.workspace_id, item.workspace_item_id)
            path, restored = self.service.resolve_published_item(*args)
            self.assertEqual(restored, item)
            self.assertEqual(path.read_bytes(), self.data)
            manifest = path.parent.parent / "items" / (item.workspace_item_id + ".json")
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            # A manipulated digest pointing back inside the store is still invalid.
            payload["sha256"] = "../items/" + manifest.name
            manifest.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(self.module.WorkspaceError):
                self.service.resolve_published_item(*args)

    @unittest.skipUnless(os.name == "nt", "Windows path syntax")
    async def test_io_path_is_idempotent_and_preserves_network_share_syntax(self):
        # This is a lexical check only. No access to a remote host.
        share = Path(r"\\server\share\private")
        extended = self.module._io_path(share)
        self.assertEqual(extended, Path(r"\\?\UNC\server\share\private"))
        self.assertEqual(self.module._io_path(extended), extended)
        self.assertEqual(self.module._io_path(Path("outputs/item")), Path("outputs/item"))

    async def test_long_export_keeps_digest_and_destination_checks(self):
        relative = "outputs/" + "x" * 150 + "/source.txt"
        destination = "reports/" + "y" * 150 + "/copy.txt"
        source = _fixture_path(self.root / relative)
        source.parent.mkdir(parents=True)
        source.write_bytes(self.data)
        self.assertGreater(min(len(str(self.root / p)) for p in (relative, destination)), 260)
        request = dict(source_path=relative, destination_path=destination)
        result = self.service.export_once(self.binding, **request, expected_sha256=self.digest)
        self.assertEqual(result["destination_path"], destination)
        self.assertEqual(_fixture_path(self.root / destination).read_bytes(), self.data)
        with self.assertRaises(self.module.WorkspaceError):
            self.service.export_once(self.binding, **request, expected_sha256=self.digest)
        with self.assertRaises(self.module.WorkspaceError):
            self.service.export_once(self.binding, **request, expected_sha256="0" * 64, overwrite=True)
        with self.assertRaises(self.module.WorkspaceError):
            self.service.publish(self.binding, [{"path": "../escape.txt"}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
