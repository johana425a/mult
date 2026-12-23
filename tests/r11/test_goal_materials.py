"""The materials of a learning goal can be changed after it was created (ADR 0069)."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from deeptutor.api.routers import mastery_path  # noqa: E402
from deeptutor.learning.models import (  # noqa: E402
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    SourcePlace,
)
from deeptutor.learning.storage import LearningStore  # noqa: E402


def material(name: str, **extra) -> dict:
    return {
        "kind": "workspace_file",
        "source_id": name,
        "label": name,
        "metadata": {"workspace_id": "ws_1", "path": name},
        **extra,
    }


class AGoal(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="goal-materials-")
        self.addCleanup(directory.cleanup)
        self.store = LearningStore(directory.name)
        for replacement in (
            patch.object(mastery_path, "LearningStore", lambda: self.store),
            patch.object(mastery_path, "_cancel_active_learning_turn", self.stopped),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        app = FastAPI()
        app.include_router(mastery_path.router, prefix="/api/mastery-paths")
        self.client = TestClient(app)
        self.topic = self.client.post(
            "/api/mastery-paths/topics",
            json={
                "name": "酶学",
                "goal": "能推导米氏方程",
                "sources": [
                    {"kind": "goal", "label": "学习目标", "excerpt": "能推导米氏方程"},
                    material("第一章.pdf"),
                    material("第二章.pdf"),
                ],
            },
        ).json()
        self.path = f"/api/mastery-paths/topics/{self.topic['path_id']}"

    async def stopped(self, _path_id):
        raise AssertionError("the tutor's answer was stopped")


class WhatTheyAreCalled(AGoal):
    def test_a_long_question_can_be_a_material(self):
        question = "下列关于酶的叙述，\n正确的是哪一项？" * 20
        asked = {"kind": "question_bank", "source_id": "7", "label": question, "excerpt": question}
        created = self.client.post("/api/mastery-paths/topics", json={
            "name": "酶", "goal": "会做题", "sources": [asked]})
        added = self.client.patch(f"{self.path}/sources", json={"add": [asked]})
        for response in (created, added):
            self.assertEqual(response.status_code, 200, response.text[:300])
            source = response.json()["sources"][-1]
            self.assertEqual((len(source["label"]), source["label"][:9], source["label"][-1]),
                             (200, "下列关于酶的叙述，", "…"))
            self.assertEqual(source["excerpt"], question)


class HowFarTheyAreRead(AGoal):
    def test_the_tutor_finds_them_read(self):
        begun = []

        async def progress(source, *, whole, wait):
            begun.append((source.source_id, whole, wait))

        with patch("deeptutor.learning.workspace_sources.reading_progress", progress):
            self.client.post("/api/mastery-paths/topics", json={
                "name": "代谢", "goal": "能画出糖酵解",
                "sources": [material("糖酵解.pdf"), {"kind": "notebook", "source_id": "nb", "label": "笔记"}],
            })
            self.assertEqual(begun, [("糖酵解.pdf", True, 0.0)])
            self.client.patch(f"{self.path}/sources", json={"add": [material("第三章.pdf")]})
        self.assertIn(("第三章.pdf", True, 0.0), begun)

    def ask(self, *sources, status: int = 200, **body) -> list[dict]:
        response = self.client.post(
            "/api/mastery-paths/materials/progress", json={"sources": list(sources), **body}
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json().get("materials")

    def test_each_file_says_how_far_it_is(self):
        from deeptutor.learning.whole_documents import Progress

        asked = []

        async def progress(source, *, whole, wait):
            asked.append((source.source_id, whole))
            return Progress("reading", units_read=6, unit_count=300, seconds_left=441.0, recognized=True)

        with patch("deeptutor.learning.workspace_sources.reading_progress", progress):
            rows = self.ask(
                {"kind": "knowledge_base", "source_id": "kb", "label": "知识库"}, material("扫描版.pdf")
            )
            self.ask(material("扫描版.pdf"), whole=True)
        self.assertEqual([row["state"] for row in rows], ["ready", "reading"])
        self.assertEqual((rows[1]["units_read"], rows[1]["unit_count"]), (6, 300))
        self.assertEqual(asked, [("扫描版.pdf", False), ("扫描版.pdf", True)])

    def test_a_file_of_another_workspace_is_not_opened(self):
        with patch(
            "deeptutor.learning.workspace_sources.current_workspace_id", lambda: "ws_2"
        ), patch("deeptutor.learning.workspace_sources._read_document", self.stopped):
            row = self.ask(material("第一章.pdf"))[0]
        self.assertEqual((row["state"], row["error"]), ("failed", "workspace_document_scope_mismatch"))

    def test_nobody_asks_about_nothing(self):
        self.ask(status=422)


class OpeningOne(AGoal):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory(prefix="goal-files-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        published = []

        class Service:
            binding_by_id = staticmethod(lambda workspace_id: workspace_id)
            resolve = staticmethod(lambda _binding, path: self.folder / path)

            @staticmethod
            def publish(binding, items):
                published.append((binding, items[0]["path"]))
                return [SimpleNamespace(to_dict=lambda: {"filename": items[0]["path"], "url": "/files/x"})]

        self.published = published
        for replacement in (
            patch("deeptutor.services.workspace.get_content_workspace_service", Service),
            patch("deeptutor.learning.workspace_sources.current_workspace_id", lambda: "ws_1"),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)

    def open(self, label: str, status: int = 200) -> dict:
        source = next(row for row in self.client.get(self.path).json()["sources"] if row["label"] == label)
        response = self.client.post(f"{self.path}/sources/{source['id']}/open")
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_the_file_itself_is_shown(self):
        (self.folder / "第一章.pdf").write_bytes(b"%PDF")
        self.assertEqual(self.open("第一章.pdf")["item"], {"filename": "第一章.pdf", "url": "/files/x"})
        self.assertEqual(self.published, [("ws_1", "第一章.pdf")])

    def test_a_file_that_was_deleted_says_so(self):
        self.assertEqual(self.open("第二章.pdf", 404)["detail"], {"code": "workspace_document_gone"})
        self.assertEqual(self.published, [])

    def test_only_files_of_this_goal_are_opened(self):
        self.open("学习目标", 404)
        self.assertEqual(self.client.post(f"{self.path}/sources/source_x/open").status_code, 404)
        self.assertEqual(self.published, [])


class GoalMaterials(AGoal):
    def change(self, status: int = 200, **body) -> dict:
        response = self.client.patch(f"{self.path}/sources", json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def names(self, topic: dict | None = None) -> list[str]:
        return [row["label"] for row in (topic or self.client.get(self.path).json())["sources"]]

    def ids(self) -> dict[str, str]:
        return {row["label"]: row["id"] for row in self.client.get(self.path).json()["sources"]}

    def test_a_wrong_file_is_replaced_without_starting_over(self):
        before = self.ids()
        topic = self.change(add=[material("第三章.pdf")], remove=[before["第一章.pdf"]])
        self.assertEqual(self.names(topic), ["学习目标", "第二章.pdf", "第三章.pdf"])
        self.assertEqual(self.names(), self.names(topic))
        self.assertEqual(self.ids()["第二章.pdf"], before["第二章.pdf"])
        self.assertGreater(topic["path_revision"], self.topic["path_revision"])

    def test_the_outline_and_what_was_learned_stay(self):
        ids = self.ids()
        path_id = self.topic["path_id"]

        def pages(name, first, last):
            return SourcePlace(source_id=ids[name], material=name, name=name, label=f"第 {first}–{last} 页",
                               first=["page", str(first)], last=["page", str(last)])

        def outline(tx):
            points = [
                KnowledgePoint(id="k1", name="米氏方程", type=KnowledgeType.CONCEPT, module_id="m1",
                               topic_source_ids=[ids["第一章.pdf"], ids["第二章.pdf"]],
                               places=[pages("第一章.pdf", 12, 14), pages("第二章.pdf", 3, 5)],
                               required_visual_tasks=["identification"]),
                KnowledgePoint(id="k2", name="双倒数图", type=KnowledgeType.CONCEPT, module_id="m1",
                               topic_source_ids=[ids["第一章.pdf"]]),
            ]
            tx.progress.modules = [LearningModule(id="m1", name="动力学", order=0, knowledge_points=points)]
            tx.progress.mastery_levels = {"k1": 1.0}
            tx.touch()

        self.store.mutate(path_id, outline)
        self.change(remove=[ids["第一章.pdf"]])
        progress = self.store.load(path_id)
        first, second = progress.modules[0].knowledge_points
        self.assertEqual(first.topic_source_ids, [ids["第二章.pdf"]])
        self.assertEqual([place.name for place in first.places], ["第二章.pdf"])
        self.assertEqual(second.topic_source_ids, [])
        self.assertEqual(progress.mastery_levels, {"k1": 1.0})
        # The editor of the outline sends these ids back, and refuses one that it does not know.
        # It shows neither the pages nor the exam's demands, so they stay as they are.
        module = progress.modules[0].model_dump(mode="json")
        shown = ("id", "name", "type", "topic_source_ids")
        module["knowledge_points"] = [
            {key: point[key] for key in shown} for point in reversed(module["knowledge_points"])
        ]
        module["knowledge_points"][1]["name"] = "米氏方程的推导"
        with patch.object(mastery_path, "_cancel_active_learning_turn", AsyncMock()):
            saved = self.client.put(f"{self.path}/map", json={"modules": [module]})
        self.assertEqual(saved.status_code, 200, saved.text)
        second, first = self.store.load(path_id).modules[0].knowledge_points
        self.assertEqual((first.name, second.places), ("米氏方程的推导", []))
        self.assertEqual(first.places, [pages("第二章.pdf", 3, 5)])
        self.assertEqual(first.required_visual_tasks, ["identification"])
        # The learner opens them from there.
        report = self.client.get(f"/api/mastery-paths/progress/{path_id}/objectives/{first.id}").json()
        (place,) = report["objective"]["places"]
        self.assertEqual((place["label"], place["first"]), ("第 3–5 页", ["page", "3"]))
        self.assertEqual((place["source"]["id"], place["source"]["source_id"]), (ids["第二章.pdf"], "第二章.pdf"))
        self.assertNotIn("excerpt", place["source"])

    def test_the_goal_itself_cannot_be_taken_out(self):
        self.change(remove=list(self.ids().values()))
        self.assertEqual(self.names(), ["学习目标"])

    def test_the_same_file_is_not_kept_twice(self):
        self.change(add=[material("第二章.pdf"), material("第三章.pdf"), material("第三章.pdf", label="又一次")])
        self.assertEqual(self.names(), ["学习目标", "第一章.pdf", "第二章.pdf", "第三章.pdf"])

    def test_a_document_of_the_reading_library_is_the_same_under_another_title(self):
        def row(title):
            return material("0a1b2c3d", label=title, metadata={
                "material_id": "0a1b2c3d", "content_workspace_id": "", "path": title})

        self.change(add=[row("扫描件")])
        self.change(add=[row("生物化学")])
        self.assertEqual(self.names(), ["学习目标", "第一章.pdf", "第二章.pdf", "扫描件"])

    def test_nothing_changed_is_no_new_version(self):
        self.assertEqual(self.change()["path_revision"], self.topic["path_revision"])

    def test_there_is_room_for_a_course_and_the_limit_is_said(self):
        self.change(add=[material(f"{n}.pdf") for n in range(29)])
        self.assertEqual(len(self.names()), 32)
        self.assertIn("31", self.change(422, add=[material("one more.pdf")])["detail"])
        self.assertEqual(len(self.names()), 32)

    def test_a_goal_that_is_gone_is_said_so(self):
        self.path = "/api/mastery-paths/topics/topic_gone"
        self.change(404, add=[material("第三章.pdf")])


class WhatDoesNotStopTheTutor(AGoal):
    """Only what changes the outline or the open question ends the answer that is being written."""

    def test_a_new_name(self):
        saved = self.client.patch(f"/api/mastery-paths/progress/{self.topic['path_id']}", json={"name": "酶动力学"})
        self.assertEqual((saved.status_code, saved.json()["name"]), (200, "酶动力学"))
        gone = self.client.patch("/api/mastery-paths/progress/topic_gone", json={"name": "x"})
        self.assertEqual(gone.status_code, 404)

    def test_the_review_target(self):
        saved = self.client.put(f"{self.path}/review-settings", json={"desired_retention": 0.95})
        self.assertEqual(saved.json()["review_settings"]["desired_retention"], 0.95)
        gone = self.client.put("/api/mastery-paths/topics/topic_gone/review-settings", json={"desired_retention": 0.95})
        self.assertEqual(gone.status_code, 404)

    def test_the_exam_target(self):
        path = "/api/mastery-paths/progress/{}/score-target"
        saved = self.client.put(path.format(self.topic["path_id"]), json={"target_score": 120})
        self.assertEqual(saved.json()["target_score"], 120)
        self.assertEqual(self.client.put(path.format("topic_gone"), json={"target_score": 120}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
