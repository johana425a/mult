"""Faults in DeepTutor's study tools that must stay fixed (ADR 0034).

Most fixes come from DeepTutor releases after v1.6.14, the version DeepSteam is
built on; a few are DeepSteam's own. Each test states the outcome a learner
sees, not the helper that produces it.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DEEPTUTOR = ROOT / "upstream" / "DeepTutor"
if str(DEEPTUTOR) not in sys.path:
    sys.path.insert(0, str(DEEPTUTOR))


class TemporaryFolderCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class AnswerReadingTests(unittest.TestCase):
    options = {"A": "Mitochondrion", "B": "Ribosome"}

    def read(self, reply: str) -> str:
        from deeptutor.learning.pending import (
            is_readable_choice_answer,
            resolve_choice_submission,
        )

        label = resolve_choice_submission(reply, self.options)
        return label if is_readable_choice_answer(reply, self.options) else ""

    def test_rejecting_an_option_is_not_choosing_it(self):
        for reply in ("不选B", "我不选 B", "肯定不是选B", "应该不是B", "not B", "I don't pick B"):
            with self.subTest(reply=reply):
                self.assertEqual(self.read(reply), "")

    def test_a_choice_with_its_reason_is_an_answer(self):
        for reply in ("B，因为它合成蛋白质", "B because it makes protein", "没学过，选B吧"):
            with self.subTest(reply=reply):
                self.assertEqual(self.read(reply), "B")

    def test_a_true_false_question_without_options_is_graded(self):
        from deeptutor.services.practice.answers import check_answer

        entry = {"question_type": "true_false", "options_json": "{}", "correct_answer": "错误"}
        self.assertIs(check_answer(entry, "错"), True)
        self.assertIs(check_answer(entry, "对"), False)


class SavedDataTests(TemporaryFolderCase):
    """A busy or damaged file never costs the learner the rest of their data."""

    def test_overlapping_windows_readers_do_not_empty_the_library_list(self):
        import deeptutor.knowledge.manager as manager_module

        names = ("kb0", "kb1", "kb2")
        for name in names:
            (self.folder / name).mkdir()
        catalog = self.folder / "kb_config.json"
        catalog.write_text(
            json.dumps({"knowledge_bases": {n: {"path": n, "status": "ready"} for n in names}}),
            "utf-8",
        )

        read, held = Path.read_text, [catalog.name]

        def held_for_a_moment(path, *args, **kwargs):
            # Windows refuses to open a file that somebody replaces or checks.
            if path.name in held:
                held.remove(path.name)
                raise PermissionError(13, "Permission denied")
            return read(path, *args, **kwargs)

        with (
            mock.patch.object(Path, "read_text", held_for_a_moment),
            mock.patch("deeptutor.services.file_io.time.sleep"),
        ):
            manager = manager_module.KnowledgeBaseManager(base_dir=str(self.folder))
            manager.update_kb_status(name="kb0", status="processing")
        self.assertEqual(held, [])
        saved = json.loads(catalog.read_text("utf-8"))["knowledge_bases"]
        self.assertEqual(sorted(saved), list(names))

    @contextmanager
    def held_for_a_moment(self, name, times=1):
        """Windows refuses to open or replace a file that a virus scan holds."""
        read, move, held = Path.read_text, Path.replace, {"read": times, "replace": times}

        def refuse(kind, path):
            if Path(path).name == name and held[kind]:
                held[kind] -= 1
                raise PermissionError(13, "Permission denied")

        def read_text(path, *args, **kwargs):
            refuse("read", path)
            return read(path, *args, **kwargs)

        def replace(path, target):
            refuse("replace", target)
            return move(path, target)

        with (
            mock.patch.object(Path, "read_text", read_text),
            mock.patch.object(Path, "replace", replace),
            mock.patch("deeptutor.services.file_io.time.sleep"),
        ):
            yield held

    def test_a_held_model_list_still_names_the_models(self):
        from deeptutor.services.config.model_catalog import ModelCatalogService

        path = self.folder / "model_catalog.json"
        catalog = ModelCatalogService(path=path)
        catalog.update(lambda value: value["services"]["llm"]["profiles"].append(
            {"id": "own", "name": "Own", "binding": "openai", "models": [
                {"id": "own-model", "name": "Own model", "model": "own-model"}]}))
        with self.held_for_a_moment(path.name) as held:
            profiles = catalog.load()["services"]["llm"]["profiles"]
            catalog.update(lambda value: value["services"]["llm"].update(active_profile_id="own"))
        self.assertEqual(held, {"read": 0, "replace": 0})
        self.assertIn("own", [row["id"] for row in profiles])
        self.assertIn("own", [row["id"] for row in catalog.load()["services"]["llm"]["profiles"]])

    def test_saving_one_choice_while_the_settings_are_held_keeps_the_others(self):
        from deeptutor.services.settings import interface_settings

        path = self.folder / "interface.json"
        interface_settings.atomic_update(path, lambda stored: {**stored, "theme": "dark", "language": "zh"})
        with self.held_for_a_moment(path.name) as held:
            interface_settings.atomic_update(path, lambda stored: {**stored, "theme": "light"})
        self.assertEqual(held, {"read": 0, "replace": 0})
        self.assertEqual(json.loads(path.read_text("utf-8")), {"theme": "light", "language": "zh"})
        # Held for longer than anybody waits: this change is lost, the rest is not.
        with self.held_for_a_moment(path.name, times=5), self.assertRaises(PermissionError):
            interface_settings.atomic_update(path, lambda stored: {**stored, "theme": "dark"})
        self.assertEqual(json.loads(path.read_text("utf-8")), {"theme": "light", "language": "zh"})

    def test_adding_a_tool_server_while_the_list_is_held_keeps_the_others(self):
        from deeptutor.services.mcp import user_config
        from deeptutor.services.mcp.config import MCPConfig, MCPServerConfig

        path = self.folder / "mcp.json"
        with mock.patch.object(user_config, "user_mcp_path", lambda owner: path):
            user_config._write_raw("learner", MCPConfig(servers={"one": MCPServerConfig(url="https://one.example/mcp")}))
            with self.held_for_a_moment(path.name):
                self.assertEqual(list(user_config._read_raw("learner").servers), ["one"])
            with self.held_for_a_moment(path.name, times=5), self.assertRaises(PermissionError):
                user_config._read_raw("learner")

    def test_one_damaged_notebook_does_not_hide_the_others(self):
        from deeptutor.services.notebook.service import NotebookManager

        manager = NotebookManager(str(self.folder))
        healthy = manager.create_notebook("Healthy")
        damaged = self.folder / "broken.json"
        damaged.write_text("null", "utf-8")
        manager.index_file.write_text('{"notebooks": null}', "utf-8")
        listed = {row["id"]: row for row in manager.list_notebooks()}
        self.assertEqual(listed[healthy["id"]]["name"], "Healthy")
        self.assertTrue(listed["broken"]["unreadable"])
        self.assertEqual(damaged.read_text("utf-8"), "null")

    def test_same_named_documents_are_all_added(self):
        from deeptutor.knowledge.initializer import KnowledgeBaseInitializer

        sources = []
        for volume in ("a", "b"):
            path = self.folder / volume / "full.md"
            path.parent.mkdir()
            path.write_text(f"volume {volume}", "utf-8")
            sources.append(str(path))
        library = KnowledgeBaseInitializer(kb_name="kb", base_dir=str(self.folder / "kbs"))
        library.raw_dir.mkdir(parents=True, exist_ok=True)
        staged = library.copy_documents(sources)
        self.assertEqual(
            {Path(path).read_text("utf-8") for path in staged}, {"volume a", "volume b"}
        )


class SearchInADocumentTests(unittest.TestCase):
    def test_a_word_next_to_chinese_stays_whole(self):
        from deeptutor.reading.search import terms_of

        self.assertEqual(terms_of('ChatGPT如何训练'), ('chatgpt', 't如', '如何', '何训', '训练'))
        self.assertEqual(terms_of('用Python和Java'), ('python', 'java', '用p', 'n和', '和j'))
        # Digits belong to the label around them, and a lone letter is no word.
        self.assertEqual(terms_of('第12章'), ('第1', '12', '2章'))
        self.assertEqual(terms_of('维生素C缺乏'), ('维生', '生素', '素c', 'c缺', '缺乏'))

    def test_the_page_about_the_question_comes_first(self):
        from deeptutor.reading.search import search_units

        units = [(1, 'The chapter that might catch the path at the top, what a match.'),
                 (2, '训练模型需要大量数据，并且要反复验证。')]
        self.assertEqual([hit.locator for hit in search_units(units, 'ChatGPT如何训练模型').hits], [2])
        units = [(1, 'a photograph of the lab'), (5, '溶液的pH值为7')]
        self.assertEqual([hit.locator for hit in search_units(units, 'pH值是多少').hits], [5, 1])


class ReadingAndBookTests(TemporaryFolderCase):
    def test_cutting_a_long_section_keeps_its_code_as_code(self):
        from deeptutor.reading.extract import SECTION_HARD_CHARS, split_into_sections

        code = "```python\n" + "\n\n".join(["value = 1"] * SECTION_HARD_CHARS) + "\n```"
        pieces = split_into_sections(f"Before\n\n{code}\n\nAfter", markdown=True)
        self.assertGreater(len(pieces), 1)
        for piece in pieces:
            self.assertLessEqual(len(piece), SECTION_HARD_CHARS)
            self.assertEqual(piece.count("```") % 2, 0, "a fence was cut in two")

    def test_a_heading_keeps_the_sharp_that_belongs_to_it(self):
        from deeptutor.reading.extract import _MD_HEADING

        titles = {"# Learning C#": "Learning C#", "## Notes ##": "Notes"}
        for line, title in titles.items():
            self.assertEqual(_MD_HEADING.match(line).group("title"), title)

    def test_the_answers_of_a_reading_quiz_stay_on_the_server(self):
        from deeptutor.api.routers.reading_extensions import _public_quiz_question

        shown = _public_quiz_question(
            {
                "id": "q1",
                "prompt": "?",
                "choices": ["a", "b"],
                "correct_choice_index": 1,
                "explanation": "b, because",
            }
        )
        self.assertEqual(shown, {"id": "q1", "prompt": "?", "choices": ["a", "b"], "can_answer": True})

    def test_a_long_material_name_keeps_its_extension(self):
        from deeptutor.reading.store import _safe_filename

        name = _safe_filename("細胞生物學" * 40 + ".pdf", fallback="upload")
        self.assertTrue(name.endswith(".pdf"), name)
        self.assertLessEqual(len(name.encode("utf-8")), 255)

    def test_exported_code_may_contain_a_fence(self):
        from deeptutor.book.export import _fenced_code

        block = _fenced_code("```\ninner\n```", "md")
        self.assertTrue(block.startswith("````md\n") and block.endswith("\n````"))


class AnimationTests(unittest.TestCase):
    def test_an_animation_length_is_not_guessed_from_other_words(self):
        from deeptutor.agents.math_animator.duration_utils import parse_target_duration_seconds

        self.assertIsNone(parse_target_duration_seconds("Show 3 squares on a grid"))
        self.assertEqual(parse_target_duration_seconds("做一个 1 分 30 秒的动画"), 90.0)


class OutlineEditTests(unittest.TestCase):
    """The outline editor never undoes what the tutor did while it was open."""

    def setUp(self):
        import os

        from deeptutor.api.routers import mastery_path

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        environment = mock.patch.dict(os.environ, {"DEEPTUTOR_HOME": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        for name, value in (
            ("_cancel_active_learning_turn", mock.AsyncMock()),
            ("LearningStore", lambda: self.store),
        ):
            patched = mock.patch.object(mastery_path, name, value)
            patched.start()
            self.addCleanup(patched.stop)
        from deeptutor.learning.service import LearningService
        from deeptutor.learning.storage import LearningStore

        self.store = LearningStore(root=Path(folder.name) / "learning")
        self.service = LearningService(self.store)
        self.api = mastery_path
        self.service.replace_modules_for_path("bio", self.outline("Km"))

    @staticmethod
    def outline(*objectives):
        from deeptutor.learning.models import KnowledgePoint, LearningModule

        points = [
            KnowledgePoint(
                id=f"bio_m0_kp{index}", name=name, type="concept", module_id="bio_m0"
            )
            for index, name in enumerate(objectives)
        ]
        return [LearningModule(id="bio_m0", name="Enzymes", order=0, knowledge_points=points)]

    def names(self):
        progress = self.store.load("bio")
        return progress and [p.name for m in progress.modules for p in m.knowledge_points]

    def save(self, name, revision):
        import asyncio

        progress = self.store.load("bio")
        module = {"id": "bio_m0", "name": "Enzymes", "knowledge_points": [
            {"id": progress.modules[0].knowledge_points[0].id if progress else "bio_m0_kp0", "name": name}]}
        body = self.api.EditTopicMapRequest(modules=[module], expected_revision=revision)
        with mock.patch.object(self.api, "_topic_payload", return_value={}):
            return asyncio.run(self.api.edit_topic_map("bio", body))

    def test_a_save_from_an_old_window_changes_nothing(self):
        from fastapi import HTTPException

        opened = self.store.load("bio").version
        self.service.replace_modules_for_path("bio", self.outline("Km", "Vmax"))
        with self.assertRaises(HTTPException) as refused:
            self.save("Michaelis constant", opened)
        self.assertEqual(refused.exception.status_code, 409)
        self.assertEqual(self.names(), ["Km", "Vmax"])
        self.save("Michaelis constant", self.store.load("bio").version)
        self.assertEqual(self.names(), ["Michaelis constant"])

    def test_a_deleted_course_does_not_come_back(self):
        from fastapi import HTTPException

        opened = self.store.load("bio").version
        self.api._cancel_active_learning_turn.side_effect = lambda _id: self.store.delete("bio")
        with self.assertRaises(HTTPException) as refused:
            self.save("Michaelis constant", opened)
        self.assertEqual(refused.exception.status_code, 404)
        self.assertIsNone(self.names())


if __name__ == "__main__":
    unittest.main(verbosity=2)
