"""A model that reads text only still answers about pages and files with pictures.

The open reading page and an attached Word or PowerPoint file bring their own
pictures along. The learner did not add them and cannot remove them, so they
must not refuse the question.
"""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deeptutor.core.context import Attachment, UnifiedContext
from deeptutor.services.session.turns.executor import (
    _restore_prior_images,
    _withhold_document_images,
)

TEXT_ONLY = {"capabilities": {"vision": False}}
READS_IMAGES = {"capabilities": {"vision_verified": True}}


def turn_attachments(*records):
    keys = ("type", "url", "id")
    return [Attachment(**{k: v for k, v in r.items() if k in keys}) for r in records], list(records)


PAGE = {"type": "image", "id": "rv-abc-1-1", "embedded": True}
SLIDE = {"type": "image", "id": "file-e01", "embedded": True}
OWN = {"type": "image", "id": "photo"}
FILE = {"type": "file", "id": "file"}


class TextOnlyModelPictures(unittest.IsolatedAsyncioTestCase):
    def test_pictures_the_application_added_are_dropped(self):
        attachments, records = turn_attachments(FILE, SLIDE, PAGE)
        self.assertEqual(2, _withhold_document_images(attachments, records, TEXT_ONLY))
        self.assertEqual(["file"], [item.id for item in attachments])

    def test_the_learners_own_picture_is_still_checked(self):
        attachments, records = turn_attachments(OWN, PAGE)
        self.assertEqual(1, _withhold_document_images(attachments, records, TEXT_ONLY))
        self.assertEqual(["photo"], [item.id for item in attachments])

    def test_a_model_that_reads_images_gets_everything(self):
        attachments, records = turn_attachments(FILE, SLIDE, PAGE, OWN)
        self.assertEqual(0, _withhold_document_images(attachments, records, READS_IMAGES))
        self.assertEqual(4, len(attachments))

    def test_earlier_document_pictures_can_be_attached_again(self):
        attachments = []
        prior = [{"type": "image", "url": "/files/attachments/slide", "embedded": True}]
        self.assertEqual(0, _restore_prior_images(attachments, prior, READS_IMAGES))
        self.assertEqual("/files/attachments/slide", attachments[0].url)

    async def test_pictures_of_pages_read_before_are_not_sent_again(self):
        from deeptutor.services.session import source_inventory

        def image(ident, **extra):
            return {"id": ident, "type": "image", "mime_type": "image/png", "url": f"/files/{ident}", **extra}

        lineage = [{"role": "user", "attachments": [
            image("rv-abc-1-1", embedded=True), image("rp-abc-2", embedded=True),
            image("file-e01", embedded=True), image("photo"),
        ]}]

        async def load(*_args):
            return lineage

        with patch.object(source_inventory, "_load_lineage", load):
            found = await source_inventory.collect_prior_image_attachments(
                None, session_id="s", leaf_message_id=None, limit=10)
        self.assertEqual(["file-e01", "photo"], [row["id"] for row in found])
        self.assertEqual([True, False], [bool(row.get("embedded")) for row in found])

    def test_a_model_that_refused_a_picture_counts_as_text_only_for_a_while(self):
        from integration import model_image_verification as images

        config = SimpleNamespace(model="m", api_key="k", effective_url="http://127.0.0.1:1/v1", extra_headers={})
        seeing = {"capabilities": {"vision": True}, "configuration_revision": "1"}
        with tempfile.TemporaryDirectory() as folder:
            registry = images.ImageVerificationRegistry(Path(folder))
            clock = 1000.0
            with patch.object(images.time, "monotonic", lambda: clock):
                self.assertTrue(registry.status(config, seeing)["supported"])
                registry.refused(config, seeing)
                self.assertFalse(registry.status(config, seeing)["supported"])
                # Another model of the same service is not concerned.
                other = SimpleNamespace(**{**vars(config), "model": "n"})
                self.assertTrue(registry.status(other, seeing)["supported"])
                clock += images._REFUSED_SECONDS + 1
                self.assertTrue(registry.status(config, seeing)["supported"])
                # The learner had the connection tested with a picture, and it was read.
                registry.refused(config, seeing)
                registry.record(config, seeing, True)
                self.assertTrue(registry.status(config, seeing)["supported"])

    def test_the_model_is_told_whether_it_can_see_the_page(self):
        from deeptutor.capabilities.reading import capability as module

        capability = module.ReadingCapability()

        def seed(**metadata):
            context = UnifiedContext(metadata={
                "reading_material_id": "abc", "reading_viewport": {"locator": 3}, **metadata})
            with (
                patch.object(module, "resolve_material_id", return_value="abc"),
                patch("deeptutor.multi_user.learning_access.learning_material_allowed", return_value=True),
                patch.object(capability, "_page_pictures", return_value=(2, False)),
                patch.object(capability, "_page_render_attached", return_value=True),
                patch.object(capability, "_figure_caption_line", return_value=""),
            ):
                return capability.pre_loop_seed(context)

        self.assertIn("attached to this message", seed())
        withheld = seed(page_images_withheld=True)
        self.assertNotIn("attached to this message", withheld)
        self.assertIn("reads text only", withheld)


if __name__ == "__main__":
    unittest.main()
