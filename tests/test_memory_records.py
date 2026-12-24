"""The raw records of the memory page."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deeptutor.api.routers import memory
from deeptutor.services.memory import trace


class RawRecords(unittest.TestCase):
    def test_the_latest_searches_come_first(self):
        folder = tempfile.TemporaryDirectory(prefix="memory-records-")
        self.addCleanup(folder.cleanup)
        for day in range(1, 4):
            rows = [{"id": f"kb:{day}-{n}", "ts": f"2026-12-0{day}T10:00:{n:02d}+00:00", "surface": "kb", "kind": "query",
                     "payload": {}} for n in range(3)]
            Path(folder.name, f"2026-12-0{day}.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
        app = FastAPI()
        app.include_router(memory.router, prefix="/api/memory")
        with mock.patch.object(trace, "trace_dir", lambda _surface: Path(folder.name)), TestClient(app) as page:
            def seen(**params):
                return [row["id"] for row in page.get("/api/memory/trace/kb", params=params).json()["events"]]

            self.assertEqual(seen(limit=4), ["kb:3-2", "kb:3-1", "kb:3-0", "kb:2-2"])
            self.assertEqual(seen(limit=4, offset=7), ["kb:1-1", "kb:1-0"])
            self.assertEqual(len(seen()), 9)


if __name__ == "__main__":
    unittest.main()
