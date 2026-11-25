from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from deeptutor.api.routers import mastery_path  # noqa: E402
from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    LearningModule,
    LearningProgress,
)


class FakeStore:
    def __init__(self, progress):
        self._progress = progress

    def load(self, path_id):
        return self._progress


class MasteryStateApiTests(unittest.TestCase):
    def setUp(self):
        module = LearningModule(
            id="m1",
            name="模块一",
            order=0,
            knowledge_points=[
                KnowledgePoint(id="k1", name="点一", type="memory", module_id="m1")
            ],
        )
        self.progress = LearningProgress(book_id="b", modules=[module])
        self.progress.current_module_id = "m1"
        self.progress.mastery_levels = {"k1": 0.3}
        app = FastAPI()
        app.include_router(mastery_path.router, prefix="/api/mastery-paths")
        self.client = TestClient(app)

    def test_returns_snapshot_without_side_effects(self):
        with patch.object(
            mastery_path, "LearningStore", lambda: FakeStore(self.progress)
        ):
            response = self.client.get(
                "/api/mastery-paths/state",
                params={"path_id": "b", "mode": "study"},
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["state_id"], "study_quiz")
        self.assertEqual(payload["pending_action"], "quiz")
        self.assertNotIn("explain", payload["allowed_actions"])

    def test_missing_path_is_404(self):
        with patch.object(
            mastery_path, "LearningStore", lambda: FakeStore(None)
        ):
            response = self.client.get(
                "/api/mastery-paths/state", params={"path_id": "b"}
            )
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
