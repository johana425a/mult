"""Offline regression for HKUDS/DeepTutor 11baf1e8 with the packaged media store."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "runtime" / "deeptutor-packages"


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # runtime/ is not in a fresh checkout; the app creates runtime/temp at start.
        (ROOT / "runtime" / "temp").mkdir(parents=True, exist_ok=True)
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=ROOT / "runtime" / "temp"))
        self.enterContext(patch.dict(os.environ, {"DEEPTUTOR_HOME": folder, "DEEPTUTOR_WORKSPACE_ROOT": folder}))
        self.enterContext(patch.object(sys, "path", [str(PACKAGES), str(ROOT), *sys.path]))
        from deeptutor.video_learning import service

        self.assertTrue(Path(service.__file__).is_relative_to(PACKAGES))
        self.service = service
        self.store = service.TimedMediaStore(Path(folder) / "video")
        self.media_id = service.material_id_for("testClip001")
        self.store.save({
            "type": "timed_media", "material_id": self.media_id,
            "source": {"url": "https://youtu.be/testClip001", "video_id": "testClip001"},
            "metadata": {"duration_seconds": 90}, "learning": {"last_position": 5},
            "_caption_text_version": 1,
        })
        settings = service.normalize_video_learning_settings({
            "default_provider": "invidious",
            "invidious": {"api_base_url": "https://video.invalid"},
        })
        self.lookup = self.enterContext(patch.object(service, "get_timed_media_store", return_value=self.store))
        self.enterContext(patch.object(service, "load_video_learning_settings", return_value=settings))
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.calls = 0
        client = httpx.AsyncClient
        self.enterContext(patch.object(service.httpx, "AsyncClient",
            lambda **kwargs: client(transport=httpx.MockTransport(self.provider), **kwargs)))

    async def provider(self, request):
        self.assertEqual(request.url.path, "/api/v1/videos/testClip001")
        self.calls += 1
        self.started.set()
        await self.resume.wait()
        return httpx.Response(200, json={"formatStreams": [{"type": "video/mp4", "itag": 18}]})

    async def test_position_and_mark_survive_inflight_discovery(self):
        from deeptutor.video_learning.marks import create_mark

        pending = asyncio.create_task(self.service.material_with_playback(self.media_id))
        await asyncio.wait_for(self.started.wait(), timeout=2)
        with self.store.lock(self.media_id):
            current = self.store.get(self.media_id, lock_held=True)
            current["learning"]["last_position"] = 32
            create_mark(current, {"kind": "review", "start_seconds": 16, "note": "Review later"})
            self.store.save(current)
        self.resume.set()
        result = await pending
        self.assertEqual(result["learning"], current["learning"])
        self.assertEqual(result["playback"]["start_seconds"], 32)
        self.assertEqual(result["playback"]["format_id"], "18")
        saved = self.store.get(self.media_id)
        self.assertEqual(saved["learning"], current["learning"])
        self.assertEqual(saved["updated_at"], result["updated_at"])
        self.lookup.assert_called_once_with()
        self.assertEqual(result, await self.service.material_with_playback(self.media_id))
        self.assertEqual(self.calls, 1)

    async def test_cancellation_before_discovery_finishes_never_writes(self):
        before = self.store.get(self.media_id)
        pending = asyncio.create_task(self.service.material_with_playback(self.media_id))
        await asyncio.wait_for(self.started.wait(), timeout=2)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(self.store.get(self.media_id), before)


if __name__ == "__main__":
    unittest.main()
