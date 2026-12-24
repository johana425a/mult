"""Attached pictures and files that cannot go into a turn as they are (ADR 0025, ADR 0073)."""
from __future__ import annotations

import base64
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
for _path in (ROOT, DEEPTUTOR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from deeptutor.core.context import Attachment  # noqa: E402
from deeptutor.utils import document_extractor as documents  # noqa: E402
from integration import turn_images  # noqa: E402

CHINESE = json.loads((DEEPTUTOR / "web/locales/zh/standalone.json").read_text(encoding="utf-8"))


def picture(kind="PNG", size=(60, 40), mode="RGB", **options) -> str:
    output = io.BytesIO()
    Image.new(mode, size, "white").save(output, kind, **options)
    return base64.b64encode(output.getvalue()).decode()


def opened(data: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(data)))


class HostPictureTests(unittest.TestCase):
    def test_the_host_limits_are_the_ones_of_the_host(self):
        source = (ROOT / "upstream/DeepSeekHarness/packages/attachment/attachment-local/src/index.ts").read_text(encoding="utf-8")

        def limit(name):
            product = re.search(rf"{name} = ([\d_ *]+)", source)[1]
            value = 1
            for factor in product.split("*"):
                value *= int(factor.strip().replace("_", ""))
            return value

        self.assertEqual(turn_images.HOST_MAX_BYTES, limit("DEFAULT_MAX_IMAGE_BYTES"))
        self.assertEqual(turn_images.HOST_MAX_PIXELS, limit("DEFAULT_MAX_IMAGE_PIXELS"))
        self.assertEqual(turn_images.HOST_MAX_EDGE, limit("DEFAULT_MAX_IMAGE_DIMENSION"))

    def test_an_ordinary_picture_stays_as_sent_with_its_real_type(self):
        for kind, media_type in (("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp"), ("GIF", "image/gif")):
            with self.subTest(kind):
                data = picture(kind)
                self.assertEqual([(media_type, data)], turn_images.host_pictures(data))

    def test_other_formats_are_converted(self):
        for kind in ("BMP", "TIFF", "ICO"):
            with self.subTest(kind):
                (media_type, data), = turn_images.host_pictures(picture(kind))
                self.assertEqual("image/jpeg", media_type)
                with opened(data) as image:
                    self.assertEqual("JPEG", image.format)

    def test_a_photo_beyond_the_limits_is_scaled(self):
        with patch.multiple(turn_images, HOST_MAX_PIXELS=5_000, MAX_EDGE=90):
            (_, data), = turn_images.host_pictures(picture(size=(120, 90)))
        with opened(data) as image:
            self.assertEqual((90, 68), image.size)

    def test_a_long_screenshot_is_cut_and_loses_nothing(self):
        height = 9000
        image = Image.new("RGB", (400, height), "white")
        for row in range(height):  # every row says where it is
            image.paste((row // 100, 0, 0), (0, row, 400, row + 1))
        output = io.BytesIO()
        image.save(output, "PNG")
        parts = turn_images.host_pictures(base64.b64encode(output.getvalue()).decode())
        rows = []
        for media_type, data in parts:
            self.assertEqual("image/jpeg", media_type)
            with opened(data) as piece:
                self.assertEqual(400, piece.width)  # as wide as before, so the text stays readable
                self.assertLessEqual(piece.height, turn_images.MAX_EDGE)
                rows.append((piece.getpixel((5, 0))[0], piece.getpixel((5, piece.height - 1))[0]))
        self.assertLessEqual(len(parts), turn_images.MAX_PIECES)
        self.assertAlmostEqual(0, rows[0][0], delta=2)
        self.assertAlmostEqual(89, rows[-1][1], delta=2)
        for (_, end), (start, _) in zip(rows, rows[1:]):
            self.assertLessEqual(start, end + 1)

    def test_even_an_extreme_picture_makes_few_pieces(self):
        for size in ((30, 60_000), (60_000, 30)):
            with self.subTest(size):
                parts = turn_images.host_pictures(picture(size=size, mode="L"))
                self.assertLessEqual(len(parts), turn_images.MAX_PIECES)

    def test_a_picture_that_nothing_can_open_is_named(self):
        heic = base64.b64encode(b"\0\0\0\x18ftypheic\0\0\0\0mif1heic" + b"\0" * 400).decode()
        text = Attachment(type="file", filename="notes.txt")
        good = Attachment(type="image", filename="a.png", mime_type="image/png", base64=picture("JPEG"))
        web = Attachment(type="image", url="https://example.com/a.png")
        gone = Attachment(type="image", filename="old.png", url="/files/attachments/s/a1/old.png")
        photo = Attachment(type="image", filename="IMG_1.HEIC", mime_type="image/heic", base64=heic)
        with self.assertLogs(turn_images.logger, "WARNING"), \
                patch("deeptutor.services.storage.read_attachment", return_value=None):
            ready, unread, notes = turn_images.readable_pictures([text, photo, good, web, gone])
        self.assertEqual(["notes.txt", "a.png", ""], [item.filename for item in ready])
        self.assertEqual("image/jpeg", ready[1].mime_type)  # the name said PNG
        self.assertEqual([photo, gone], [item for item, _ in unread])
        self.assertIn("IMG_1.HEIC", notes[0])
        self.assertIn("Do not describe it", notes[0])

    def test_the_model_knows_that_the_pieces_are_one_picture(self):
        long = Attachment(type="image", filename="chat.png", base64=picture(size=(300, 9000)))
        ready, unread, (note,) = turn_images.readable_pictures([long])
        self.assertEqual([], unread)
        self.assertGreater(len(ready), 1)
        self.assertIn(f'"chat.png" is very long. You get it as {len(ready)} pictures', note)


class ReadingNoticeTests(unittest.TestCase):
    """Why a file was not read, in words that tell the learner what to do."""

    def record(self, name, data):
        texts, (record, *_) = documents.extract_documents_from_records([
            {"id": "a", "type": "file", "filename": name, "base64": base64.b64encode(data).decode()}])
        return texts, record

    def state(self, name, data):
        from deeptutor.services.session.attachment_parsing import reading_state

        return reading_state(self.record(name, data)[1])

    def test_every_reason_is_plain_and_translated(self):
        cases = {
            "broken.docx": (b"PK\x03\x04broken", documents.CorruptDocumentError.notice),
            "locked.docx": (b"\xd0\xcf\x11\xe0" + b"\0" * 600, documents.OFFICE_NOTICE),
            "not.pdf": (b"hello", documents.CorruptDocumentError.notice),
            "blank.txt": (b"  \n", documents.EmptyDocumentError.notice),
        }
        for name, (data, notice) in cases.items():
            with self.subTest(name):
                self.assertEqual(("failed", notice), self.state(name, data))
        self.assertIsNone(self.state("fine.txt", "酶".encode()))
        notices = {value for name, value in vars(documents).items() if name.endswith("_NOTICE")}
        notices |= {cls.notice for cls in documents.DocumentExtractionError.__subclasses__()}
        notices |= {turn_images.UnreadablePicture.notice, turn_images.MissingPicture.notice}
        for notice in notices:
            with self.subTest(notice):
                self.assertRegex(CHINESE[notice], "[\u4e00-\u9fff]")

    def test_a_shortened_file_says_how_much_was_read(self):
        with patch.object(documents, "_current_limits", return_value=(10**6, 10**6, 500, 300)):
            texts, record = self.record("book.txt", b"x" * 9000)
        self.assertIn("(truncated, 9000 chars total)", texts[0])
        self.assertEqual("Only the first 300 of 9000 characters were read. Attach only the part you need.",
                         record["reading_notice"])
        key = "Only the first {{kept}} of {{total}} characters were read. Attach only the part you need."
        self.assertIn(key, CHINESE)
        self.assertIn(key, (DEEPTUTOR / "web/lib/service-message.ts").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
