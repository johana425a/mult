"""The outline of a goal is designed from everything its materials say (ADR 0099)."""
from __future__ import annotations

import asyncio
import itertools
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mastery_evidence_rules import PATH  # noqa: E402
from test_mastery_turn_steps import TurnCase  # noqa: E402
from test_material_notes import Model, pdf  # noqa: E402

from deeptutor.capabilities.mastery import tools as T  # noqa: E402
from deeptutor.learning import material_notes, outline_materials, topic_materials  # noqa: E402
from deeptutor.learning.models import TopicMetadata, TopicSource  # noqa: E402
from deeptutor.learning.outline_materials import hand_out  # noqa: E402
from deeptutor.learning.service import LearningService  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402


def outline(*points: dict, name: str = "动力学") -> list[dict]:
    return [{"name": name, "objective": "能推导方程", "knowledge_points": list(points)}]


POINT = {"name": "米氏方程", "type": "concept", "pages": ["A12-14"]}


class OutlineCase(TurnCase):
    def setUp(self):
        super().setUp()
        self.model = Model()
        self.window = (200_000, True)
        #: What the document reader has by now: the text, and how many of its pages are read.
        self.files: dict[str, tuple[str, int, int]] = {}
        notes = Path(LearningStore()._root) / "material-notes"
        for patcher in (
            patch.object(material_notes, "_folder", lambda: notes),
            patch.object(material_notes, "_model", lambda: self.window),
            patch.object(material_notes, "_ask_the_model", self.model),
            patch.object(topic_materials, "_read_files", self.read_files),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def read_files(self, sources, wait):
        rows = []
        for source in sources:
            text, read, count = self.files.get(source.source_id, ("", 0, 0))
            metadata = {
                "workspace_id": "ws_1", "path": source.source_id, "format": "pdf",
                "document_sha256": source.source_id, "document": {"unit_count": count},
                **({"units_read": read} if read < count else {}),
            }
            rows.append(SimpleNamespace(excerpt=text, available=bool(text), metadata=metadata))
        return rows

    def goal(self, *sources: TopicSource, **files: str):
        """A goal without an outline: files by name, with a text each."""
        for name, text in files.items():
            pages = text.count("[locator=")
            self.files[f"{name}.pdf"] = (text, pages, pages)
        rows = [
            TopicSource(id=f"src_{name}", kind="workspace_file", source_id=f"{name}.pdf",
                        label=f"{name}.pdf", position=at)
            for at, name in enumerate(files)
        ]
        self.service = LearningService(LearningStore())
        self.service.create_topic(
            PATH, name="酶学", modules=[], sources=[*rows, *sources],
            metadata=TopicMetadata(path_id=PATH, goal="能推导米氏方程"),
        )

    async def outline_turn(self, message="帮我定大纲"):
        context = await self.turn(message, mode="outline")
        context.language = "zh"
        return context

    async def build(self, context, modules, **arguments):
        return await self.call(context, T.MasteryBuildTool(), modules=modules, **arguments)

    def points(self):
        return [point for module in self.progress.modules for point in module.knowledge_points]


class TheLessonOpensThere(OutlineCase):
    async def lesson(self, message="继续"):
        """What the tutor gets before its first word, with the materials as a turn has them."""
        context = await self.turn(message)
        context.language = "zh"
        materials = topic_materials.materials_of(PATH)
        context.source_manifest, index = topic_materials.render_topic_manifest(materials)
        context.metadata["mastery_topic_source_index"] = index
        return context, (await self.loop.pre_loop(context, None)).content

    async def goal_with(self, point, **files):
        self.goal(**files)
        context = await self.outline_turn()
        await self.build(context, outline(point))
        await self.build(context, outline(point))
        self.assertEqual(len(self.points()[0].places), 1)

    async def test_on_the_pages_that_the_outline_names(self):
        # A Chinese course from an English textbook: no word of the objective stands in it.
        await self.goal_with(POINT, 书=pdf(60, name="书.pdf", script="en", chars=1500))
        context, shown = await self.lesson()
        self.assertIn("- 书.pdf, pages 12–14 (source_id ", shown)
        for page in range(1, 61):
            self.assertEqual(f"mark{page:04d}" in shown, page in {12, 13, 14}, page)
        self.assertIn("coverage: full", shown)
        self.assertEqual(context.metadata["mastery_lesson_coverage"], "full")

    async def test_long_pages_come_in_part_and_can_be_opened(self):
        await self.goal_with({**POINT, "pages": ["A5-24"]}, 书=pdf(60, chars=1500))
        _, shown = await self.lesson()
        self.assertIn('Only parts of it are shown here: read the rest with read_source, pages="5-24"', shown)
        there = {page for page in range(1, 61) if f"标记{page:04d}" in shown}
        self.assertTrue(there and there <= set(range(5, 25)), there)
        self.assertLess(len(shown), 14_000)

    async def test_a_file_that_was_saved_again_is_found_by_its_name(self):
        await self.goal_with(POINT, 书=pdf(30))
        place = self.points()[0].places[0]
        changed = self.files.pop("书.pdf")
        self.files["书.pdf"] = (changed[0].replace("标记", "新标记"), *changed[1:])
        read = self.read_files

        def another_version(sources, wait):
            rows = read(sources, wait)
            for row in rows:
                row.metadata["document_sha256"] = "f" * 64
            return rows

        with patch.object(topic_materials, "_read_files", another_version):
            context, shown = await self.lesson()
        self.assertNotIn(place.material, context.metadata["mastery_topic_source_index"])
        self.assertIn("新标记0013", shown)

    async def test_pages_that_are_gone_are_looked_up_by_words(self):
        await self.goal_with(POINT, 书=pdf(30))
        self.files["书.pdf"] = (pdf(5) + "\n米氏方程给出反应速率与底物浓度的关系。", 5, 5)
        _, shown = await self.lesson()
        self.assertNotIn("The outline takes this objective", shown)
        self.assertIn("米氏方程给出反应速率", shown)

    async def test_a_passage_without_a_page_has_to_have_its_heading_still(self):
        note = "\n\n".join(f"# 第{at}节 主题{at}\n\n" + f"内容{at:02d}说明。" * 120 for at in range(1, 13))
        notebook = TopicSource(id="src_本", kind="notebook", source_id="nb1", label="笔记本", position=1)

        def material(text):
            row = topic_materials.TopicMaterial(sid="nb-topic-nb1", kind="notebook", name="笔记本", full_text=text)
            return patch.object(topic_materials, "_load_notebook_material", lambda *_a: row)

        with material(note):
            self.goal(notebook)
            context = await self.outline_turn()
            await self.build(context, outline(POINT))
            await self.build(context, outline({**POINT, "pages": ["A7"]}))
            place = self.points()[0].places[0]
            self.assertEqual((place.label, place.first), ("第7节 主题7", ["passage", "7"]))
            self.assertIn("内容07说明", (await self.lesson())[1])
        with material("# 新的开头\n\n补充。\n\n" + note):
            shown = (await self.lesson("再讲一次"))[1]
            self.assertNotIn("The outline takes this objective", shown)


class NothingIsStoredUnread(OutlineCase):
    async def test_the_tutor_gets_the_notes_in_place_of_an_outline_without_them(self):
        self.goal(书=pdf(60))
        context = await self.outline_turn()
        held = await self.build(context, outline(POINT))
        self.assertTrue(held.success)
        self.assertIn("Nothing has been stored yet", held.content)
        self.assertIn("## A = 书.pdf (60 pages)", held.content)
        self.assertIn("[A58-60] 小节58｜标记0058、标记0059、标记0060", held.content)
        # No outline for the page to show, and the tutor may say what the book is about.
        self.assertEqual(held.metadata, {"evidence_tool": "read_source"})
        self.assertEqual(self.points(), [])
        self.assertEqual(self.model.read, {f"标记{page:04d}" for page in range(1, 61)})

        stored = await self.build(context, outline(POINT))
        self.assertEqual(json.loads(stored.content)["status"], "built")
        (point,) = self.points()
        self.assertEqual(point.topic_source_ids, ["src_书"])
        (place,) = point.places
        self.assertEqual((place.source_id, place.name, place.label), ("src_书", "书.pdf", "第 12–14 页"))
        self.assertEqual((place.first, place.last), (["page", "12"], ["page", "14"]))

    async def test_a_turn_that_ends_there_is_reminded_once(self):
        self.goal(书=pdf(30))
        context = await self.outline_turn()
        await self.build(context, outline(POINT))
        self.assertIn("mastery_build", self.loop.finish_instruction(context, "大纲已经定好了。"))
        # It has a question of its own first: the second reply goes through.
        self.assertIn("mastery_build", self.loop.finish_instruction(context, "你更想先学哪一部分？"))
        self.assertTrue(await self.loop.settle_finish(context))
        self.assertIsNone(self.loop.finish_instruction(context, "你更想先学哪一部分？"))

        context = await self.outline_turn("先学动力学")
        await self.build(context, outline(POINT))
        self.assertIsNone(self.loop.finish_instruction(context, "大纲已经定好了。"))

    async def test_the_letters_hold_for_the_whole_conversation(self):
        self.goal(书=pdf(30), 讲义=pdf(40))
        notes = await self.call(await self.outline_turn(), T.MasteryMaterialsTool())
        self.assertIn("## B = 讲义.pdf (40 pages)", notes.content)
        # The first file is taken out of the goal: what the notes called B stays B.
        self.service.store.mutate(PATH, lambda tx: tx.put_topic(
            TopicMetadata(path_id=PATH, goal="能推导米氏方程"),
            [source for source in tx.topic_sources() if source.id == "src_讲义"]))
        context = await self.outline_turn("就按这个来")
        await self.build(context, outline({**POINT, "pages": ["B33", "A2"]}))
        self.assertEqual([(place.name, place.label) for place in self.points()[0].places],
                         [("讲义.pdf", "第 33 页")])

    async def test_a_material_that_came_later_is_read_before_the_outline_grows(self):
        self.goal(书=pdf(30))
        context = await self.outline_turn()
        await self.call(context, T.MasteryMaterialsTool())
        await self.build(context, outline(POINT))
        self.files["新.pdf"] = (pdf(20, script="新"), 20, 20)
        added = TopicSource(id="src_新", kind="workspace_file", source_id="新.pdf", label="新.pdf",
                            position=9)
        self.service.store.mutate(PATH, lambda tx: tx.put_topic(
            TopicMetadata(path_id=PATH, goal="能推导米氏方程"), [*tx.topic_sources(), added]))
        context = await self.outline_turn("把新加的也排进来")
        held = await self.build(context, outline({**POINT, "name": "新内容"}), mode="append")
        self.assertIn("## B = 新.pdf (20 pages)", held.content)
        self.assertEqual(len(self.points()), 1)

    async def test_an_outline_is_stored_when_there_is_nothing_to_read(self):
        self.goal(TopicSource(id="src_kb", kind="knowledge_base", source_id="库", label="库"))
        context = await self.outline_turn()
        notes = await self.call(context, T.MasteryMaterialsTool())
        self.assertIn("rag", notes.content)
        self.assertNotIn("evidence_tool", notes.metadata)
        await self.build(context, outline(POINT))
        self.assertEqual([point.places for point in self.points()], [[]])

    async def test_a_reading_that_fails_does_not_cost_the_outline(self):
        self.goal(书=pdf(30))
        context = await self.outline_turn()
        with patch("deeptutor.capabilities.mastery.outline_notes.hand_out", side_effect=OSError):
            await self.build(context, outline(POINT))
        self.assertEqual([point.name for point in self.points()], ["米氏方程"])


class PagesOfAKnowledgePoint(OutlineCase):
    async def asyncSetUp(self):
        self.goal(书=pdf(60))
        self.context = await self.outline_turn()
        await self.call(self.context, T.MasteryMaterialsTool())

    async def test_the_tutor_hears_which_pages_nothing_is_taught_from(self):
        first = await self.build(self.context, outline(POINT, {"name": "抑制", "pages": ["A16-40"]}))
        self.assertEqual(json.loads(first.content)["pages_without_a_knowledge_point"],
                         ["A1-11", "A41-60"])
        rest = await self.build(
            self.context, outline({"name": "其余", "pages": ["A1–A11", "A41 至 60"]}), mode="append")
        self.assertNotIn("pages_without_a_knowledge_point", json.loads(rest.content))
        self.assertEqual([place.label for place in self.points()[-1].places],
                         ["第 1–11 页", "第 41–60 页"])

    async def test_pages_as_models_write_them(self):
        await self.build(self.context, outline(
            {"name": "米氏方程 [A12-14]"}, {"name": "维生素【B12】", "pages": "20-22"}, "调节", name="甲"))
        self.assertEqual(
            [(point.name, [place.label for place in point.places]) for point in self.points()],
            [("米氏方程", ["第 12–14 页"]), ("维生素【B12】", ["第 20–22 页"]), ("调节", [])])

    async def test_a_revision_keeps_the_pages_or_names_new_ones(self):
        await self.build(self.context, outline(POINT, {"name": "抑制", "pages": ["A20"]}))
        module = self.progress.modules[0]
        first, second = (point.id for point in module.knowledge_points)
        result = await self.call(
            self.context, T.MasteryReviseTool(), module_id=module.id,
            rewrite=[{"knowledge_point_id": first, "name": "米氏方程的推导"},
                     {"knowledge_point_id": second, "name": "可逆抑制", "pages": ["A21-22"]}],
            add=[{"name": "别构", "pages": ["A30"]}])
        self.assertTrue(result.success, result.content)
        self.assertEqual(
            [(point.name, point.places[0].label, point.topic_source_ids) for point in self.points()],
            [("米氏方程的推导", "第 12–14 页", ["src_书"]), ("可逆抑制", "第 21–22 页", ["src_书"]),
             ("别构", "第 30 页", ["src_书"])])


class BehindTheFirstQuestions(OutlineCase):
    async def test_the_reading_begins_with_the_conversation(self):
        self.goal(书=pdf(60))
        block = await self.loop.pre_loop(await self.outline_turn(), None)
        self.assertIn("The learner's materials are being read", block.content)
        self.assertIn("书.pdf (60 pages)", block.content)
        while material_notes._running:
            await asyncio.wait(list(material_notes._running.values()))
        asked = len(self.model.asked)
        notes = await self.call(await self.outline_turn("我学过一点"), T.MasteryMaterialsTool())
        self.assertIn("[A58-60]", notes.content)
        self.assertEqual(len(self.model.asked), asked)

    async def test_only_the_goals_own_texts_are_announced(self):
        self.goal()
        block = await self.loop.pre_loop(await self.outline_turn(), None)
        self.assertNotIn("are being read", block.content)

    async def test_the_learner_sees_how_far_it_is(self):
        self.goal(书=pdf(60))
        told = []

        async def event_sink(kind, words, metadata):
            told.append((kind, bool(words), metadata["call_state"], metadata["units_read"], metadata["unit_count"]))

        await self.call(await self.outline_turn(), T.MasteryMaterialsTool(), event_sink=event_sink)
        self.assertEqual(told[0], ("materials_reading", True, "running", 0, 60))
        self.assertEqual(told[-1][2], "complete")

    async def test_only_an_outline_sitting_reads_for_an_outline(self):
        self.goal(书=pdf(12))
        await self.build(await self.outline_turn(), outline(POINT))
        await self.build(await self.outline_turn("好"), outline(POINT))
        self.assertIn("mastery_materials", self.policy("outline").offered_tools)
        self.assertNotIn("mastery_materials", self.policy("study").offered_tools)
        refused = await T.MasteryMaterialsTool().execute(
            _mastery_path_id=PATH, _mastery_session_mode="study")
        self.assertFalse(refused.success)


class WhatIsNotThere(OutlineCase):
    async def test_a_scan_that_is_still_recognized_is_told_with_its_pages(self):
        self.goal(书=pdf(12), 扫描=pdf(20))
        self.files["扫描.pdf"] = (pdf(20), 20, 90)
        told = []

        async def tell(read, count, recognizing):
            told.append((read, count, recognizing))

        # Seven of its twenty seconds are over at every look.
        clock = SimpleNamespace(monotonic=itertools.count(0, 7).__next__)
        with patch.object(outline_materials, "time", clock), \
                patch.object(outline_materials, "_LOOK_AGAIN_SECONDS", 0):
            notes = await hand_out(PATH, language="zh", tell=tell, seconds=20)
        self.assertEqual(told[0], (20, 90, True))
        self.assertIn("## Still on its way\n- 扫描.pdf", notes.text)
        self.assertIn("the first 20 of 90 pages", notes.text)
        self.assertEqual(list(notes.names.values()), ["书.pdf", "扫描.pdf"])

    async def test_a_file_that_cannot_be_read_is_named(self):
        self.goal(书=pdf(12), 坏=pdf(1))
        self.files["坏.pdf"] = ("", 0, 0)
        notes = await hand_out(PATH, language="zh")
        self.assertIn("## Not in these notes\n- 坏.pdf: document could not be read", notes.text)

    async def test_a_model_on_this_computer_opens_what_it_needs(self):
        self.window = (200_000, False)
        self.goal(书=pdf(60))
        notes = await hand_out(PATH, language="zh")
        self.assertIn("There are only the headings of 第 1–60 页", notes.text)
        self.assertEqual(self.model.asked, [])


if __name__ == "__main__":
    import unittest

    unittest.main()
