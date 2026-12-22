"""Offline tests for the reader's post-import requests in the packaged backend."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "runtime" / "deeptutor-packages"


class RefreshTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # runtime/ is not in a fresh checkout; the app creates runtime/temp at start.
        (ROOT / "runtime" / "temp").mkdir(parents=True, exist_ok=True)
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="reading-test-", dir=ROOT / "runtime/temp"))
        self.enterContext(patch.dict(os.environ, {
            "DEEPTUTOR_HOME": folder, "DEEPTUTOR_WORKSPACE_ROOT": folder,
            "DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS": folder, "DEEPTUTOR_VERSION_CHECK_ENABLED": "false",
        }))
        self.enterContext(patch.object(sys, "path", [str(PACKAGES), str(ROOT), *sys.path]))
        from deeptutor.api.routers import reading
        from deeptutor.reading import ReadingCatalogStore, ReadingStore

        self.assertTrue(Path(reading.__file__).is_relative_to(PACKAGES))
        self.reading = reading
        self.writer = ReadingStore(folder)
        self.reader = ReadingStore(folder)
        self.material = "abcd" * 4
        ReadingCatalogStore(folder).upsert_material(
            material_id=self.material, content_id=self.material, title="Example", filename="example.vtt",
            source_kind="bilibili", source_url="https://www.bilibili.com/video/BVabcdefghij/",
            render_mode="video", status="ready")
        self.enterContext(patch.object(reading, "_store", return_value=self.reader))
        self.enterContext(patch.object(reading, "assert_learning_material", return_value=None))

    def publish(self, label, count=3):
        from deeptutor.reading.models import UnitReference

        self.writer.ingest_units(
            self.material, filename="example.vtt", unit="segment", mime="text/vtt",
            extractor="bilibili-subtitles", render_mode="video",
            units=[f"{label} {i}" for i in range(count)],
            unit_refs=[UnitReference(locator=i+1, source_href=f"#t={i}.25", title=label) for i in range(count)])

    async def test_reopening_video_does_not_block_chat_loop(self):
        self.publish("saved")
        original = self.reading._detail
        event_loop = threading.get_ident()

        def detail(*args):
            self.assertNotEqual(threading.get_ident(), event_loop)
            return original(*args)

        with patch.object(self.reading, "_detail", side_effect=detail):
            result = await self.reading.get_material(self.material)
        self.assertEqual(result.unit_count, 3)

    async def test_catalog_lookups_are_bounded_and_all_cues_survive(self):
        self.publish("saved", 100)
        with patch.object(self.reader, "_catalog_row", wraps=self.reader._catalog_row) as reads:
            result = await self.reading.get_transcript(self.material)
        self.assertFalse(result["truncated"])
        self.assertEqual(len(result["segments"]), 100)
        self.assertEqual(result["segments"][-1], {
            "locator": 100, "text": "saved 99", "title": "saved", "source_href": "#t=99.25"})
        self.assertLess(reads.call_count, 30)

    async def test_missing_cue_is_reported_without_dropping_following_text(self):
        self.publish("saved")
        original = self.reader._unit_file

        def missing(directory, locator):
            if locator == 2:
                return directory / "missing.txt"
            return original(directory, locator)

        with patch.object(self.reader, "_unit_file", side_effect=missing):
            result = await self.reading.get_transcript(self.material)
        self.assertTrue(result["truncated"])
        self.assertEqual([seg["locator"] for seg in result["segments"]], [1, 3])

    async def test_repeat_changes_return_conflict_instead_of_inconsistent_cues(self):
        self.publish("old")
        original = self.reader.iter_units
        swaps = iter(("middle", "new"))

        def swap(material_id):
            for locator, text in original(material_id):
                yield locator, text
                if locator == 1:
                    self.publish(next(swaps))

        with patch.object(self.reader, "iter_units", side_effect=swap):
            with self.assertRaises(self.reading.HTTPException) as exc:
                await self.reading.get_transcript(self.material)
        self.assertEqual(exc.exception.status_code, 409)

    async def test_refresh_during_read_does_not_mix_revisions(self):
        self.publish("old")
        original = self.reader.iter_units

        def swap(material_id):
            for locator, text in original(material_id):
                yield locator, text
                if locator == 1 and text == "old 0":
                    self.publish("new")

        with patch.object(self.reader, "iter_units", side_effect=swap):
            result = await self.reading.get_transcript(self.material)
        self.assertEqual(result["revision"], 2)
        self.assertEqual([seg["text"] for seg in result["segments"]], ["new 0", "new 1", "new 2"])
        self.assertTrue(all(seg["title"] == "new" for seg in result["segments"]))

    def test_other_store_cannot_recover_a_live_publication(self):
        from deeptutor.reading import directory_commit

        self.publish("old")
        original = directory_commit._atomic_replace
        ready, resume, started = threading.Event(), threading.Event(), threading.Event()

        def pause(old, new):
            if Path(old).name == self.material:
                ready.set()
                self.assertTrue(resume.wait(5))
            original(old, new)

        def read():
            started.set()
            return self.reader.manifest(self.material)

        with patch.object(directory_commit, "_atomic_replace", side_effect=pause), ThreadPoolExecutor(2) as pool:
            writing = pool.submit(self.publish, "new")
            try:
                self.assertTrue(ready.wait(5))
                reading = pool.submit(read)
                self.assertTrue(started.wait(5))
                with self.assertRaises(TimeoutError):
                    reading.result(0.15)
            finally:
                resume.set()
            writing.result(5)
            self.assertEqual(reading.result(5).revision, 2)
        self.assertEqual(self.reader.unit_text(self.material, 1), "new 0")


if __name__ == "__main__":
    unittest.main()
