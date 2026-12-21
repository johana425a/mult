"""Isolated races between caption refreshes, playback discovery and reading-state saves."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "runtime/deeptutor-packages"


class CrossReadingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="cross-reading-"))
        self.enterContext(patch.dict(os.environ, {
            "DEEPTUTOR_HOME": folder, "DEEPTUTOR_WORKSPACE_ROOT": folder,
            "DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS": folder, "DEEPTUTOR_VERSION_CHECK_ENABLED": "false",
        }))
        self.enterContext(patch.object(sys, "path", [str(PACKAGES), str(ROOT), *sys.path]))
        from deeptutor.api.routers import reading
        from deeptutor.reading import ReadingStore, ReadingCatalogStore, ingestion, store
        from deeptutor.video_learning import service

        for module in (reading, ingestion, store, service):
            self.assertTrue(Path(module.__file__).is_relative_to(PACKAGES))
        self.root = Path(folder)
        self.api, self.files, self.ingestion, self.video = reading, store, ingestion, service
        self.catalog = ReadingCatalogStore(folder)
        self.writer, self.reader = ReadingStore(folder), ReadingStore(folder)
        self.url = "https://www.bilibili.com/video/BVabcdefghij/?p=2"
        self.mid = ingestion.url_material_id(self.url)
        self.record = self.catalog.upsert_material(
            material_id=self.mid, content_id=self.mid, source_kind="bilibili", source_url=self.url,
            filename="test.vtt", title="Fixture", render_mode="video", status="ready")
        self.enterContext(patch.object(reading, "_store", return_value=self.reader))
        self.enterContext(patch.object(reading, "assert_learning_material"))
        self.enterContext(patch.object(reading, "_record_reading_position"))
        self.enterContext(patch("deeptutor.services.workspace.activity.data_activity", side_effect=nullcontext))

    def publish(self, label="verified"):
        return self.writer.ingest_units(
            self.mid, filename="test.vtt", unit="segment", mime="text/vtt",
            extractor="bilibili-subtitles", render_mode="video", units=[label+" 1", label+" 2"],
            source_type="bilibili_authenticated_subtitles", source_url=self.url,
            assets={"bilibili-source.json": json.dumps({"cid": 22, "page": 2}).encode()})

    def test_edit_during_directory_replacement_survives_across_stores(self):
        self.publish()
        old = self.reader.add_bookmark(self.mid, 1)
        note = self.reader.save_annotation(self.mid, self.api.Annotation("", 1, note="old"))
        paused, resume = threading.Event(), threading.Event()
        original = self.files._publish_material

        def pause(*args):
            paused.set()
            self.assertTrue(resume.wait(5))
            original(*args)

        def edit():
            self.reader.save_position(self.mid, self.api.ReadingPosition(locator=2, percentage=0.25))
            self.reader.add_bookmark(self.mid, 2, "new bookmark")
            self.reader.delete_bookmark(self.mid, old.bookmark_id)
            self.reader.save_annotation(self.mid, self.api.Annotation("", 2, note="new note"))
            self.reader.delete_annotation(self.mid, note.annotation_id)

        with patch.object(self.files, "_publish_material", side_effect=pause), ThreadPoolExecutor(2) as pool:
            commit = pool.submit(self.publish, "replacement")
            try:
                self.assertTrue(paused.wait(5))
                editing = pool.submit(edit)
                with self.assertRaises(TimeoutError):
                    editing.result(0.2)
            finally:
                resume.set()
            self.assertEqual(commit.result(5).revision, 2)
            editing.result(5)
        self.assertEqual(self.writer.position(self.mid).locator, 2)
        self.assertEqual([row.label for row in self.writer.bookmarks(self.mid)], ["new bookmark"])
        self.assertEqual([row.note for row in self.writer.annotations(self.mid)], ["new note"])

    async def test_state_operations_do_not_hold_the_chat_loop(self):
        self.publish()
        api = self.api
        loop = threading.get_ident()
        calls = []

        def wrap(operation):
            def check(*args, **kwargs):
                calls.append((operation.__name__, threading.get_ident()))
                return operation(*args, **kwargs)
            return check

        for name in ("position", "save_position", "bookmarks", "add_bookmark", "delete_bookmark",
                     "annotations", "save_annotation", "delete_annotation"):
            self.enterContext(patch.object(self.reader, name, side_effect=wrap(getattr(self.reader, name))))
        await api.save_position(self.mid, api.PositionPayload(locator=2))
        self.assertEqual((await api.get_position(self.mid)).locator, 2)
        bookmark = await api.add_bookmark(self.mid, api.BookmarkPayload(locator=1))
        self.assertEqual(len((await api.list_bookmarks(self.mid)).bookmarks), 1)
        await api.delete_bookmark(self.mid, bookmark.bookmark_id)
        mark = await api.save_annotation(self.mid, api.AnnotationPayload(locator=1, note="mark"))
        self.assertEqual(len(await api.list_annotations(self.mid)), 1)
        await api.delete_annotation(self.mid, mark.annotation_id)
        self.assertEqual([name for name, tid in calls if tid == loop], [])

    async def test_cancelled_save_retains_ownership_until_worker_exits(self):
        self.publish()
        started, resume = threading.Event(), threading.Event()
        original = self.reader.save_position

        def delayed(*args):
            started.set()
            self.assertTrue(resume.wait(4))
            return original(*args)

        with patch.object(self.reader, "save_position", side_effect=delayed):
            task = asyncio.create_task(self.api.save_position(self.mid, self.api.PositionPayload(locator=2)))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                resume.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.reader.position(self.mid).locator, 2)

    def public_import(self, cid):
        module = self.ingestion

        async def load(*args):
            return module.BilibiliMedia("Public", "", 99, 2, cid,
                                        [module.TranscriptSegment(1.25, 2.4, "public")], [])

        return module.ReadingIngestionService(self.reader, self.catalog, bilibili_loader=load)

    async def test_duplicate_link_cannot_downgrade_verified_captions(self):
        self.publish()
        importer = self.public_import(22)
        importer.queue_url(self.url)
        record = await importer.process_url(self.mid)
        self.assertEqual(record.status.value, "ready")
        self.assertTrue(record.filename.endswith(".vtt"))
        self.assertEqual(self.reader.manifest(self.mid).revision, 1)
        self.assertEqual(self.reader.unit_text(self.mid, 2), "verified 2")
        self.assertEqual(self.reader.bilibili_source_evidence(self.mid)["cid"], 22)
        self.assertEqual(self.publish("explicit refresh").revision, 2)
        self.assertEqual(self.reader.unit_text(self.mid, 2), "explicit refresh 2")

    async def test_changed_bilibili_cid_does_not_inherit_verified_track(self):
        self.publish()
        await self.public_import(23).process_url(self.mid)
        self.assertEqual(self.reader.unit_text(self.mid, 1), "public")
        self.assertEqual(self.reader.bilibili_source_evidence(self.mid), {})

    async def test_public_import_waits_for_an_inflight_desktop_revision(self):
        original = self.files._publish_material
        paused, resume = threading.Event(), threading.Event()

        def pause(*args):
            paused.set()
            self.assertTrue(resume.wait(5))
            original(*args)

        with patch.object(self.files, "_publish_material", side_effect=pause):
            desktop = asyncio.create_task(asyncio.to_thread(self.publish))
            try:
                self.assertTrue(await asyncio.to_thread(paused.wait, 3))
                public = asyncio.create_task(self.public_import(22).process_url(self.mid))
                await asyncio.sleep(0.1)
                self.assertFalse(public.done())
            finally:
                resume.set()
            await asyncio.wait_for(asyncio.gather(desktop, public), 5)
        self.assertEqual(self.reader.manifest(self.mid).revision, 1)
        self.assertEqual(self.reader.unit_text(self.mid, 2), "verified 2")
        self.assertEqual(self.reader.bilibili_source_evidence(self.mid)["cid"], 22)

    def playback(self):
        video = self.video
        store = video.TimedMediaStore(self.root / "video")
        mid = video.material_id_for("testClip001")
        store.save({"type": "timed_media", "material_id": mid,
                    "source": {"url": "https://youtu.be/testClip001", "video_id": "testClip001"},
                    "metadata": {"duration_seconds": 90}, "learning": {"last_position": 8},
                    "_caption_text_version": 1})
        self.enterContext(patch.object(video, "get_timed_media_store", return_value=store))
        self.enterContext(patch.object(video, "load_video_learning_settings",
                                      return_value={"default_provider": "invidious"}))
        return store, mid

    async def test_late_discovery_cannot_erase_newer_formats_or_captions(self):
        store, mid = self.playback()
        started, resume = asyncio.Event(), asyncio.Event()

        async def discover(*args):
            first = not started.is_set()
            if first:
                started.set()
                await resume.wait()
            label = "obsolete" if first else "current"
            cues = [] if first else [{"start": 0, "end": 4, "text": "fresh"}]
            return self.video.ProviderResolution({"title": label}, cues, "en", "fixture",
                                                 [{"format_id": label}])

        with patch.dict(self.video.PROVIDER_RESOLVERS, {"invidious": discover}):
            stale = asyncio.create_task(self.video.material_with_playback(mid))
            await asyncio.wait_for(started.wait(), 2)
            current = await self.video.material_with_playback(mid)
            resume.set()
            self.assertEqual(await stale, current)
        self.assertEqual(store.get(mid)["transcript"]["cues"][0]["text"], "fresh")
        self.assertEqual(current["playback"]["format_id"], "current")

    async def test_format_discovery_preserves_explicit_transcript_and_provider_metadata(self):
        store, mid = self.playback()

        async def discover(*args):
            latest = store.get(mid)
            latest.update(transcript={"language": "zh"}, segments=[{"text": "user"}],
                          provider_cache={"other": True}, metadata={"title": "renamed"})
            store.save(latest)
            return self.video.ProviderResolution(
                {"title": "stale"}, [{"start": 0, "end": 1, "text": "stale"}], "en",
                "fixture", [{"format_id": "18"}])

        with patch.dict(self.video.PROVIDER_RESOLVERS, {"invidious": discover}):
            current = await self.video.material_with_playback(mid)
        self.assertEqual(current["metadata"]["title"], "renamed")
        self.assertEqual(current["segments"], [{"text": "user"}])
        self.assertEqual(current["transcript"]["language"], "zh")
        self.assertEqual(current["playback"]["format_id"], "18")
        self.assertTrue(store.get(mid)["provider_cache"]["other"])


if __name__ == "__main__":
    unittest.main()
