"""A picture the learner asked for appears without a second step by the model."""

import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, patch

from integration import evidence_guard

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class GeneratedMediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ds-media-"))).resolve()
        stack.enter_context(patch.dict(os.environ, DEEPTUTOR_HOME=str(self.home),
            DEEPSTEAM_STATE_ROOT=str(self.home), DEEPTUTOR_WORKSPACE_ROOT=str(self.home)))
        from deeptutor.services.workspace import service as module
        from deeptutor.services.workspace.context import WorkspaceScope, workspace_context
        self.module = module
        root = self.home / "study"
        self.media = root / "outputs" / "chat" / "s" / "t" / "media"
        self.media.mkdir(parents=True)
        self.binding = module.WorkspaceBinding("ws_" + "a" * 32, root, "test")
        self.service = module.get_content_workspace_service()
        stack.enter_context(workspace_context(WorkspaceScope(self.binding.workspace_id, self.home, root)))
        stack.enter_context(patch("deeptutor.services.path_service.get_path_service")
            ).return_value.get_workspace_dir.return_value = self.home / "private"
        stack.enter_context(patch.object(self.service, "binding_by_id", return_value=self.binding))

    async def draw(self, prompt, count=1):
        from deeptutor.tools.media_gen_tool import ImagegenTool
        with patch("deeptutor.services.imagegen.generate_image",
                   AsyncMock(return_value=[(PNG + bytes([i]), "image/png") for i in range(count)])):
            return await ImagegenTool().execute(prompt=prompt, n=count, _workspace_dir=str(self.media),
                                                _workspace_id=self.binding.workspace_id)

    async def test_the_tool_itself_shows_every_picture(self):
        result = await self.draw("线粒体结构示意图，剖面", count=2)
        items = result.metadata["workspace_items"]
        self.assertEqual(2, len(items))
        # The same rows a call of workspace_present leaves for the cards.
        self.assertEqual([{"type": "workspace_item", **item} for item in items], result.sources)
        self.assertTrue(all(item["title"] == "线粒体结构示意图，剖面" for item in items))
        self.assertIn("already presented", result.content)
        self.assertNotIn("not yet presented", result.content)
        # A learner finds the file again by what it shows.
        self.assertEqual({"线粒体结构示意图_剖面_1.png", "线粒体结构示意图_剖面_2.png"},
                         {item["filename"] for item in items})
        for item in items:
            self.assertIn(item["relative_path"], result.content)

    async def test_a_saved_picture_that_cannot_be_shown_is_not_called_shown(self):
        with patch.object(self.service, "publish", side_effect=self.module.WorkspaceError("full")):
            result = await self.draw("mitochondria")
        self.assertTrue(result.success)
        self.assertEqual([], result.metadata["workspace_items"])
        self.assertIn("not yet presented", result.content)
        self.assertIn("workspace_present", result.content)


class MediaEvidenceTests(unittest.TestCase):
    def test_drawing_proves_the_picture_and_no_fact(self):
        for name in ("imagegen", "videogen"):
            evidence = evidence_guard.evidence_of(name)
            self.assertTrue({evidence_guard.MADE, evidence_guard.SHOWN} <= evidence)
            self.assertFalse({evidence_guard.MATERIAL, evidence_guard.WEB, evidence_guard.ANY} & evidence)


if __name__ == "__main__":
    unittest.main()
