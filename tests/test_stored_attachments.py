"""One reader turns an attachment-store URL into bytes, for every place that needs them."""
from __future__ import annotations

import asyncio
import base64
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class StoredAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "path", [str(ROOT / "upstream" / "DeepTutor"), str(ROOT), *sys.path]))
        from deeptutor.services.storage import LocalDiskAttachmentStore

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        files = LocalDiskAttachmentStore(root / "files")
        self.enterContext(patch("deeptutor.services.storage.get_attachment_store", return_value=files))
        self.enterContext(patch("deeptutor.services.workspace.context.current_workspace_id", return_value="general"))
        (root / "secret.txt").write_text("secret", encoding="utf-8")
        self.url = asyncio.run(files.put(
            session_id="s", attachment_id="a1", filename="我的 图.png", data=b"png"))

    def test_only_stored_files_are_read(self):
        from deeptutor.services.storage import parse_attachment_url, read_attachment

        self.assertIn("dt_workspace=", self.url)
        self.assertEqual(("s", "a1", "我的 图.png"), parse_attachment_url(self.url))
        self.assertEqual(b"png", read_attachment(self.url))
        # A message saved by an earlier version names the same file by its old address.
        self.assertEqual(b"png", read_attachment(self.url.replace("/files/", "/api/", 1)))
        for url in ("", "https://example.com/a.png", "/files/attachments/s/a1", "/files/outputs/s/a1/a.png",
                    "/files/attachments/s/a1/gone.png", "/files/attachments/..%2F../a1/secret.txt",
                    "/files/attachments/s/a1/..%2F..%2Fsecret.txt"):
            with self.subTest(url):
                self.assertIsNone(read_attachment(url))

    def test_every_reader_sees_the_stored_picture(self):
        with patch("deeptutor.services.config.load_config_with_main", return_value={}):
            from deeptutor.api.routers.quiz_judge import _picture_parts
        from deeptutor.services.llm.multimodal import _resolve_local_attachment_url
        from deeptutor.services.subagent.images import _image_bytes

        encoded = base64.b64encode(b"png").decode()
        self.assertEqual((encoded, "image/png"), _resolve_local_attachment_url(self.url))
        self.assertEqual(b"png", _image_bytes(NS(base64="", url=self.url)))
        # A stored picture that is gone is left out; an external one is the provider's to fetch.
        with patch("integration.turn_images.host_pictures", lambda data: [("image/png", data)]):
            content, unread = _picture_parts([
                {"url": self.url, "filename": "我的 图.png"},
                {"url": self.url.replace("a1", "a2")},
                {"url": "https://example.com/a.png"},
            ])
        self.assertEqual([f"data:image/png;base64,{encoded}", "https://example.com/a.png"],
                         [part["image_url"]["url"] for part in content])
        self.assertEqual(1, len(unread))

    def test_a_saved_file_keeps_the_name_the_learner_gave_it(self):
        from urllib.parse import unquote

        from deeptutor.api.routers import attachments
        from deeptutor.services.storage import get_attachment_store

        with patch.object(attachments, "get_attachment_store", get_attachment_store):
            answer = asyncio.run(attachments.get_attachment("s", "a1", "我的 图.png"))
        self.assertTrue(Path(answer.path).name.startswith("a1_"))
        name = unquote(answer.headers["content-disposition"])
        self.assertIn("我的 图.png", name)
        self.assertNotIn("a1_", name)


if __name__ == "__main__":
    unittest.main()
