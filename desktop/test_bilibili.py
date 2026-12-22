"""Bilibili desktop bridge tests with a private temporary catalog and mocked metadata."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "runtime" / "deeptutor-packages"), str(ROOT)]
from integration.bilibili_bridge import install_bilibili_routes


class BilibiliTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # runtime/ is not in a fresh checkout; the app creates runtime/temp at start.
        (ROOT / "runtime" / "temp").mkdir(parents=True, exist_ok=True)
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="bilibili-test-", dir=ROOT / "runtime" / "temp"))
        self.enterContext(patch.dict(os.environ, {
            "DEEPTUTOR_HOME": folder, "DEEPTUTOR_WORKSPACE_ROOT": folder,
            "DEEPTUTOR_WORKSPACE_ALLOWED_ROOTS": folder, "DEEPTUTOR_VERSION_CHECK_ENABLED": "false",
        }))
        from deeptutor.reading import ReadingCatalogStore, ReadingStore
        from deeptutor.reading.ingestion import url_material_id
        from deeptutor.services.workspace.context import WorkspaceScope

        root = Path(folder)
        self.scope = WorkspaceScope("", root, root)
        self.catalog = ReadingCatalogStore(root)
        self.store = ReadingStore(root)
        self.enterContext(patch("deeptutor.reading.catalog_store.ReadingCatalogStore", return_value=self.catalog))
        self.enterContext(patch("deeptutor.reading.ReadingStore", return_value=self.store))
        self.enterContext(patch("deeptutor.services.workspace.context.resolve_workspace_scope",
                                side_effect=lambda _: self.scope))
        self.enterContext(patch("deeptutor.services.workspace.activity.data_activity", return_value=nullcontext()))
        self.url = "https://www.bilibili.com/video/BVabcdefghij/?p=2"
        self.material = url_material_id(self.url)
        self.record(self.url)
        app = FastAPI()

        def authenticate(request):
            if request.headers.get("x-test") != "local":
                raise HTTPException(401)

        install_bilibili_routes(app, authenticate)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fixture.invalid", headers={"x-test": "local"}))
        self.get_path = f"/api/contest/internal/bilibili-source/{self.material}"
        self.post_path = f"/api/contest/internal/bilibili-subtitles/{self.material}"
        remote = self.enterContext(patch.object(httpx, "AsyncClient", autospec=True))
        self.metadata = remote.return_value.__aenter__.return_value.get
        self.metadata.return_value = httpx.Response(200, request=httpx.Request("GET", "https://fixture.invalid/"),
            json={"code": 0, "data": {"bvid": "BVabcdefghij", "pages": [{"cid": 1}, {"cid": 22}]}})

    def record(self, url):
        self.catalog.upsert_material(material_id=self.material, content_id=self.material, title="Fixture",
            filename="fixture.vtt", source_url=url, source_kind="bilibili", render_mode="video", status="ready")

    async def payload(self):
        response = await self.client.get(self.get_path)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["cid"], 22)
        return {"proof": response.json()["proof"], "language": "zh",
                "cues": [{"content": "Fixture", "from": 0.125, "to": 1.75}]}

    async def test_caption_commit_preserves_timing_and_keeps_the_event_loop_free(self):
        payload = await self.payload()
        self.metadata.assert_awaited_once()
        self.assertEqual(self.metadata.await_args.args, ("https://api.bilibili.com/x/web-interface/view",))
        original = self.store.ingest_units
        loop_thread = threading.get_ident()

        def commit(*args, **kwargs):
            from deeptutor.services.workspace.context import get_workspace_scope
            self.assertNotEqual(threading.get_ident(), loop_thread)
            self.assertEqual(get_workspace_scope(), self.scope)
            return original(*args, **kwargs)

        with patch.object(self.store, "ingest_units", side_effect=commit):
            result = await self.client.post(self.post_path, json=payload)
        self.assertEqual(result.json(), {"status": "ready", "segments": 1, "language": "zh"})
        evidence = self.store.bilibili_source_evidence(self.material)
        self.assertEqual((evidence["page"], evidence["cid"]), (2, 22))
        self.assertEqual((evidence["first_cue_seconds"], evidence["last_cue_end_seconds"]), (0.125, 1.75))
        repeated = await self.client.post(self.post_path, json=payload)
        self.assertEqual(repeated.status_code, 409)

    async def test_workspace_account_change_and_video_replacement_refuse_old_proofs(self):
        original = self.scope
        payload = await self.payload()
        self.scope = replace(self.scope, account_root=self.scope.account_root / "different")
        self.assertEqual((await self.client.post(self.post_path, json=payload)).status_code, 409)
        self.scope = original
        payload = await self.payload()
        self.record(self.url.replace("p=2", "p=1"))
        self.assertEqual((await self.client.post(self.post_path, json=payload)).status_code, 409)
        self.assertFalse((self.store.root / self.material).exists())

    async def test_authentication_archive_and_missing_page_fail_before_writing(self):
        self.assertEqual((await self.client.get(self.get_path, headers={"x-test": ""})).status_code, 401)
        self.scope = replace(self.scope, archived=True)
        self.assertEqual((await self.client.get(self.get_path)).status_code, 403)
        self.metadata.assert_not_awaited()
        self.scope = replace(self.scope, archived=False)
        self.record(self.url.replace("p=2", "p=3"))
        self.assertEqual((await self.client.get(self.get_path)).status_code, 409)

    async def test_distinct_proofs_for_identical_content_preserve_a_single_revision(self):
        payloads = [await self.payload(), await self.payload()]
        results = await asyncio.gather(*(self.client.post(self.post_path, json=payload) for payload in payloads))
        self.assertEqual([r.status_code for r in results], [200, 200])
        self.assertEqual(self.store.manifest(self.material).revision, 1)


if __name__ == "__main__":
    unittest.main()
