"""A lesson starts from the learner's own textbook, and its card says which part.

Contract for ADR 0060: the program looks the objective up before the tutor's
first word, in the chosen materials first; a card names only passages the tutor
had; and no document is opened while a card is posed.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "upstream" / "DeepTutor"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mastery_evidence_rules import MEMORY, PATH, MasteryCase  # noqa: E402

from deeptutor.agents.loop import pipeline as loop_pipeline  # noqa: E402
from deeptutor.capabilities.mastery import lesson_sources as L  # noqa: E402
from deeptutor.capabilities.mastery import tools as T  # noqa: E402
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability  # noqa: E402
from deeptutor.capabilities.mastery.turn_policy import prepare_turn_policy  # noqa: E402
from deeptutor.core.context import TurnRuntimeContext, UnifiedContext  # noqa: E402
from deeptutor.learning import corpus_index  # noqa: E402
from deeptutor.learning.corpus_index import (  # noqa: E402
    build_corpus_manifest,
    build_materials_manifest,
)
from deeptutor.learning.lesson_brief import build_lesson_brief, render_lesson_brief  # noqa: E402
from deeptutor.learning.topic_materials import (  # noqa: E402
    TopicMaterial,
    TopicMaterials,
    material_names,
    render_topic_manifest,
)
from deeptutor.learning.workspace_sources import render_units  # noqa: E402
from deeptutor.tools.source_pages import source_places  # noqa: E402

CHOLESTEROL = (
    "胆固醇以中性脂的形式分布在双层脂膜内，对维持生物膜的流动性有重要作用。在相变温度以上，"
    "胆固醇能抑制脂肪酸链的旋转异构化运动，降低膜的流动性；在相变温度以下，胆固醇又能阻止"
    "膜脂转为凝胶状态，使膜保持一定的流动性。"
)
ENZYME = (
    "米氏常数是反应速率达到最大反应速率一半时的底物浓度，它是酶的特征常数，与酶的浓度无关。"
    "竞争性抑制剂使表观米氏常数增大，而最大反应速率不变。"
)
ENGLISH = (
    "Cholesterol sits between the fatty acid chains. Above the transition temperature it restrains "
    "their motion and lowers the fluidity of the membrane; below it, cholesterol keeps the chains "
    "from packing into a gel."
)
JAPANESE = (
    "コレステロールは脂肪酸鎖の間に入り込む。相転移温度より高いときは脂肪酸鎖の運動を抑えて"
    "膜の流動性を下げ、低いときは鎖が密に並ぶのを防いで流動性を保つ。"
)
LESSON = (
    "胆固醇夹在脂肪酸链之间。高温时它抑制脂肪酸链的运动，降低膜的流动性；低温时它阻止膜脂"
    "变成凝胶状态，使膜保持流动性。"
)


def textbook(pages: dict[int, str], path: str = "生物化学.pdf") -> str:
    """A chosen PDF, in the words the document reader really uses."""
    units = [{"kind": "page", "text": text, "locator": {"page": n}} for n, text in pages.items()]
    return render_units(path, "a" * 64, units, partial=False)


class TheCorpus(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def brief(self, name, manifest=None, **options):
        return build_lesson_brief(
            manifest or build_corpus_manifest(self.root),
            objective_id="k0",
            objective_name=name,
            **options,
        )

    def test_line_numbers_are_those_of_the_file(self):
        lines = ["# 第一章 膜", "", "", "", "![图](data:image/png;base64,AAAA)", "", CHOLESTEROL, ""]
        lines += ["", "# 第二章 酶", "", ENZYME]
        (self.root / "笔记.md").write_text("\n".join(lines), encoding="utf-8")
        for name, line in (("胆固醇对膜流动性的作用", 7), ("米氏常数", 12)):
            excerpt = next(e for e in self.brief(name).excerpts if lines[line - 1] in e.text)
            self.assertLessEqual(excerpt.start_line, line)
            self.assertEqual(excerpt.end_line, line)

    def test_a_note_saved_by_windows_in_its_own_encoding_is_read(self):
        (self.root / "gbk.txt").write_bytes(ENZYME.encode("gbk"))
        (self.root / "utf16.txt").write_bytes(CHOLESTEROL.encode("utf-16"))
        self.assertIn("米氏常数", self.brief("米氏常数").excerpts[0].text)
        self.assertIn("胆固醇", self.brief("胆固醇").excerpts[0].text)

    def test_folders_without_material_are_not_entered(self):
        for folder in ("node_modules/pkg", ".git", ".deeptutor", "outputs"):
            (self.root / folder).mkdir(parents=True)
            (self.root / folder / "a.md").write_text(ENZYME, encoding="utf-8")
        entered = []
        walk = corpus_index.os.walk

        def spy(root, **options):
            for row in walk(root, **options):
                entered.append(Path(row[0]).name)
                yield row

        with patch.object(corpus_index.os, "walk", spy):
            manifest = build_corpus_manifest(self.root)
        self.assertEqual((manifest.documents, entered), ([], [self.root.name]))

    def test_a_folder_too_large_to_list_says_so(self):
        for number in range(6):
            (self.root / str(number)).mkdir()
            (self.root / str(number) / "a.md").write_text("其他内容", encoding="utf-8")
        with patch.object(corpus_index, "_MAX_FILES", 3):
            manifest = build_corpus_manifest(self.root)
        self.assertFalse(manifest.complete)
        text = render_lesson_brief(self.brief("米氏常数", manifest), complete=False)
        self.assertIn("too large to be searched", text)

    def test_pages_of_a_chosen_book_keep_their_numbers(self):
        chapters = ("第三章 生物膜\n\n膜由脂质和蛋白质组成。", f"第四章 酶\n\n{ENZYME}")
        book = textbook({11: chapters[0], 12: CHOLESTEROL, 30: chapters[1]})
        manifest = build_materials_manifest({"wf-1": book})
        self.assertEqual([doc.path for doc in manifest.documents], ["生物化学.pdf"])
        excerpts = self.brief("胆固醇对膜流动性的作用", manifest).excerpts
        self.assertIn(("page", "12"), [e.place for e in excerpts])
        self.assertNotIn(("page", "30"), [e.place for e in excerpts])
        self.assertNotIn("[locator=", "".join(e.text for e in excerpts))

    def test_what_an_objective_is_about(self):
        text = f"{CHOLESTEROL}\n\n{ENZYME}\n\n饱和脂肪酸的熔点较高。\n\nMembranes contain lipids."
        (self.root / "笔记.md").write_text(text, encoding="utf-8")
        for name, coverage in (
            ("酶的概念和作用机制", "full"),
            ("理解饱和脂肪酸的性质", "full"),
            ("Explain the structure of a membrane", "partial"),
            ("membrane lipids", "full"),
            ("米氏常数与别构调节", "partial"),
            ("光合磷酸化的量子产额", "none"),
            ("定义与原理", "none"),
        ):
            self.assertEqual(self.brief(name).coverage, coverage, name)
        self.assertEqual(self.brief("米氏常数与别构调节").missing, ("别构调节",))

    def test_formulas_and_spaces_do_not_hide_a_passage(self):
        chat = (
            "用米氏方程反算加入抑制剂后的表观 $K_m$：\n\n"
            r"$$K_{m,\mathrm{app}}=[S]\left(\frac{V_{\max}}{v}-1\right)$$"
            "\n\n逐组代入五组反应速率的数据，各组结果都约为 30。ATP 合酶由 Fo 和 F1 两部分组成。"
        )
        (self.root / "对话.md").write_text(chat, encoding="utf-8")
        for name in ("由速率数据反算表观Km", "由速率数据反算表观$K_m$", "ATP合酶", "ATP 合酶"):
            self.assertEqual(self.brief(name).coverage, "full", name)
        self.assertEqual(self.brief("光合磷酸化的量子产额").coverage, "none")

    def test_the_passage_on_the_subject_comes_before_general_ones(self):
        filler = [f"## 第{n}节\n\n膜的作用和机制有多种，本节讨论第{n}种情况。" for n in range(30)]
        text = "\n\n".join([*filler, f"## 胆固醇\n\n{CHOLESTEROL}"])
        (self.root / "课本.md").write_text(text, encoding="utf-8")
        brief = self.brief("胆固醇对膜流动性的作用机制", max_excerpts=2)
        self.assertTrue(any(CHOLESTEROL in e.text for e in brief.excerpts))


class TheBrief(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def context(self, materials=None, *, language="zh", rag=()):
        rows = [
            TopicMaterial(sid=sid, kind="workspace_file", name=f"讲义 '{sid}'", full_text=text)
            for sid, text in (materials or {}).items()
        ]
        manifest, index = render_topic_manifest(TopicMaterials(materials=rows))
        return UnifiedContext(
            session_id="s",
            language=language,
            source_manifest=manifest,
            knowledge_bases=list(rag),
            runtime=TurnRuntimeContext(turn_id="t", workspace=SimpleNamespace(root=self.root)),
            metadata={"mastery_mode": True, "mastery_topic_source_index": index},
        )

    async def brief(self, context, name="胆固醇对膜流动性的作用"):
        return await L.prepare_brief(context, objective_id="k0", objective_name=name)

    async def test_a_chosen_book_is_read_before_the_rest_of_the_workspace(self):
        (self.root / "别的.md").write_text(CHOLESTEROL, encoding="utf-8")
        context = self.context({"wf-1": textbook({12: CHOLESTEROL})})
        brief, text = await self.brief(context)
        self.assertEqual({e.path for e in brief.excerpts}, {"生物化学.pdf"})
        self.assertIn("[excerpt 1] 生物化学.pdf, page 12", text)
        # Silent about it: then whatever else the workspace holds.
        context = self.context({"wf-1": textbook({12: ENZYME})})
        self.assertEqual({e.path for e in (await self.brief(context))[0].excerpts}, {"别的.md"})

    async def test_a_book_nobody_chose_is_named_and_not_opened(self):
        (self.root / "资料").mkdir()
        for name in ("资料/练习.pdf", "资料/胆固醇讲义.pptx", "课本.pdf"):
            (self.root / name).write_bytes(b"%PDF-1.4")
        opened = AssertionError("no document may be opened for a lesson brief")
        with patch("integration.shared_document_extraction.extract_document", side_effect=opened):
            _, text = await self.brief(self.context())
        self.assertNotIn("NO TEXTBOOK EVIDENCE", text)
        self.assertIn("workspace_document_read", text)
        self.assertLess(text.index("资料/胆固醇讲义.pptx"), text.index("资料/练习.pdf"))
        chosen = self.context({"wf-1": textbook({1: ENZYME}, "课本.pdf")})
        self.assertNotIn("- 课本.pdf", (await self.brief(chosen))[1])

    async def test_a_chosen_book_that_was_not_all_searched_is_named(self):
        whole = textbook({1: ENZYME})
        for text, gap in (
            (
                whole.replace("read excerpt", "partial excerpt; not the entire document"),
                "only parts of it have been read so far",
            ),
            (textbook({1: ENZYME, 2: "", 3: ""}), "2 page(s) or picture(s) without text"),
        ):
            _, shown = await self.brief(self.context({"wf-1": text}))
            self.assertIn(f"- 生物化学.pdf ({gap})", shown)
            self.assertNotIn("NO TEXTBOOK EVIDENCE", shown)
        # Searched to its end, and too long to be handed over whole.
        book = textbook({page: ENZYME * 8 for page in range(1, 12)})
        _, shown = await self.brief(self.context({"wf-1": book}))
        self.assertIn("NO TEXTBOOK EVIDENCE", shown)

    async def test_a_page_reads_as_one_excerpt(self):
        page = "\n\n".join([CHOLESTEROL * 5, "胆固醇的含量因膜而异。" * 60, ENZYME * 6])
        _, shown = await self.brief(self.context({"wf-1": textbook({12: page})}), "胆固醇")
        self.assertEqual(shown.count(", page 12"), shown.count("[excerpt "))
        self.assertEqual(shown.count("[excerpt 1]"), 1)
        self.assertNotIn("[excerpt 2]", shown)

    async def test_a_short_material_is_given_whole(self):
        # A chat the learner chose words the objective in its own way. The
        # tutor read "no evidence" and told them that it said nothing about it.
        chat = "## User\n第 2 题怎么算？\n\n## Assistant\n" + ENZYME
        brief, shown = await self.brief(self.context({"tc-1": chat}), "双倒数图的斜率与截距")
        self.assertEqual((brief.coverage, brief.missing), ("partial", ()))
        self.assertIn(ENZYME, shown)
        self.assertNotIn("NO TEXTBOOK EVIDENCE", shown)
        # What the workspace holds about the objective still comes first.
        (self.root / "课本.md").write_text(CHOLESTEROL, encoding="utf-8")
        brief, _ = await self.brief(self.context({"tc-1": chat}))
        self.assertEqual({e.path for e in brief.excerpts}, {"课本.md"})

    async def test_a_knowledge_base_is_to_be_searched_first(self):
        _, text = await self.brief(self.context(rag=["生化"]))
        self.assertIn("search it with rag", text)
        self.assertNotIn("NO TEXTBOOK EVIDENCE", text)
        self.assertIn("NO TEXTBOOK EVIDENCE", (await self.brief(self.context()))[1])

    async def test_looking_it_up_does_not_stop_other_turns(self):
        def slow(*_arguments):
            time.sleep(0.4)
            return build_lesson_brief(
                build_materials_manifest({}), objective_id="k0", objective_name="酶"
            ), None

        gaps = []

        async def beat():
            last = time.monotonic()
            while True:
                await asyncio.sleep(0.02)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        heart = asyncio.create_task(beat())
        with patch.object(L, "_look_up", slow):
            await self.brief(self.context())
        heart.cancel()
        self.assertLess(max(gaps), 0.3)

    async def test_the_card_names_what_the_tutor_had(self):
        context = self.context({"wf-1": textbook({12: CHOLESTEROL, 30: ENZYME})})
        await self.brief(context)
        note = L.source_note(context, LESSON)
        self.assertIn("- 生物化学.pdf · 第 12 页", note)
        self.assertNotIn("第 30 页", note)
        self.assertEqual(L.source_note(context, ""), "")

    async def test_general_knowledge_is_called_that(self):
        for language, words in (("zh", "没有找到"), ("en", "No passage of your materials")):
            context = self.context({"wf-1": textbook({30: ENZYME})}, language=language)
            await self.brief(context, "米氏常数")
            self.assertTrue(L.source_note(context, LESSON).startswith(words))

    async def test_a_textbook_in_another_language_is_no_missing_textbook(self):
        for name, passage in (("MBOC.pdf", ENGLISH), ("細胞の分子生物学.pdf", JAPANESE)):
            with self.subTest(name):
                await self.a_foreign_textbook(name, passage)

    async def a_foreign_textbook(self, name, passage):
        # The words of a Chinese objective never stand in a book of another language.
        pages = {page: f"{passage} Section {page}. " * 9 for page in range(10, 20)}
        context = self.context({"wf-1": textbook(pages, name)})
        _, shown = await self.brief(context)
        self.assertNotIn("NO TEXTBOOK EVIDENCE", shown)
        self.assertIn(f"- {name} (written in another language: look up its own terms", shown)
        # What the tutor opened of it is named, and not called the model's own knowledge.
        text = context.metadata["mastery_topic_source_index"]["wf-1"]
        opened, details = source_places(text, "12-14")
        MasteryLoopCapability().after_tools(context, SimpleNamespace(
            tool_messages=[{"tool_call_id": "c1", "name": "read_source", "content": opened}],
            tool_metadata_by_id={"c1": {**details, "source_id": "wf-1"}},
            sources_by_id={},
        ))
        note = L.source_note(context, LESSON)
        self.assertEqual(note.splitlines()[0], f"- {name} · 第 12–14 页")
        self.assertIn("语言不同", note)
        self.assertNotIn("通用知识", note)

    async def test_a_document_that_was_opened_during_the_turn_is_named_by_its_path(self):
        context = self.context({})
        MasteryLoopCapability().after_tools(context, SimpleNamespace(
            tool_messages=[{"tool_call_id": "c1", "name": "read_source",
                            "content": textbook({12: CHOLESTEROL}, "膜.pdf")}],
            tool_metadata_by_id={"c1": {"source_id": "wf-2", "source_path": "膜.pdf"}},
            sources_by_id={},
        ))
        self.assertIn("- 膜.pdf · 第 12 页", L.source_note(context, LESSON))

    async def test_what_the_tutor_reads_in_the_turn_counts_too(self):
        book = textbook({12: CHOLESTEROL})
        unit = {"text": CHOLESTEROL, "locator": {"slide": 3}}
        for name, content, details, cited, expected in (
            ("read_source", book, {"source_id": "wf-1"}, None, "生物化学.pdf · 第 12 页"),
            (
                "workspace_document_read",
                json.dumps({"units": [unit]}, ensure_ascii=False),
                {"workspace_document": {"path": "膜.pptx", "units": [unit]}},
                None,
                "膜.pptx · 第 3 张幻灯片",
            ),
            ("workspace_read", CHOLESTEROL, {"workspace_read": {"path": "膜.md"}}, None, "膜.md"),
            (
                "rag",
                "…",
                {"answer": "…"},
                [{"title": "生化.pdf", "page": 7, "content": CHOLESTEROL}],
                "生化.pdf · 第 7 页",
            ),
        ):
            context = self.context({"wf-1": book})
            dispatch = SimpleNamespace(
                tool_messages=[{"tool_call_id": "c1", "name": name, "content": content}],
                tool_metadata_by_id={"c1": details},
                sources_by_id={"c1": cited} if cited else {},
            )
            MasteryLoopCapability().after_tools(context, dispatch)
            self.assertIn(f"- {expected}", L.source_note(context, LESSON), name)

    async def test_every_round_of_tools_reaches_the_capability(self):
        dispatch = SimpleNamespace(tool_messages=[])
        seen = []
        capability = SimpleNamespace(
            name="x", is_active=lambda _c: True, after_tools=lambda c, d: seen.append((c, d))
        )
        pipeline = SimpleNamespace(
            event_source="chat",
            tool_lookup=None,
            _augment_tool_kwargs=None,
            _capability_rebinding_tools=lambda _c: (),
            _t=lambda *_a, **_k: "",
            _active_loop_capabilities=lambda _c: (capability,),
        )
        context = self.context()

        async def answered(**_options):
            return dispatch

        with patch.object(loop_pipeline, "dispatch_tool_calls", answered):
            result = await loop_pipeline.AgenticLoopPipeline._dispatch_tool_calls(
                pipeline, tool_calls=[], context=context, stream=None, iteration_index=0
            )
        self.assertIs(result, dispatch)
        self.assertEqual(seen, [(context, dispatch)])


class OtherActionsInACourse(unittest.TestCase):
    """A quiz, a report or a drawing started from the title page of the textbook."""

    def excerpts(self, request, objective=""):
        from deeptutor.services.session._turn_runtime_shared import _course_excerpts

        pages = {n: f"目录第 {n} 页 绪论 前言 " + "……" * 300 for n in range(1, 20)}
        index = {"wf-1": textbook({**pages, 212: CHOLESTEROL, 330: ENZYME})}
        return _course_excerpts("", index, request, objective)

    def test_the_request_decides_which_passages_are_given(self):
        first = self.excerpts("帮我出 5 道关于米氏常数的选择题", "胆固醇对膜流动性的作用")[0]
        self.assertIn("生物化学.pdf, page 330", first)

    def test_a_request_without_a_subject_is_about_the_current_objective(self):
        self.assertIn("page 212", self.excerpts("再来五题", "胆固醇对膜流动性的作用")[0])

    def test_nothing_found_still_shows_how_the_material_begins(self):
        self.assertIn("目录第 1 页", self.excerpts("hello")[0])

    def test_the_excerpts_keep_their_limit(self):
        self.assertLessEqual(sum(map(len, self.excerpts("绪论 前言"))), 12_600)


class TheCard(MasteryCase):
    async def test_posing_a_card_opens_no_document(self):
        self.build(MEMORY)
        with tempfile.TemporaryDirectory() as folder:
            for number in range(3):
                (Path(folder) / f"课本{number}.pdf").write_bytes(b"%PDF-1.4")
            context = UnifiedContext(
                session_id="session",
                user_message="继续",
                language="zh",
                runtime=TurnRuntimeContext(
                    turn_id="t", workspace=SimpleNamespace(root=folder, workspace_id="w")
                ),
                metadata={
                    "mastery_mode": True,
                    "mastery_path_id": PATH,
                    "mastery_session_mode": "study",
                    "learner_message": "继续",
                },
            )
            await prepare_turn_policy(context)
            loop = MasteryLoopCapability()
            context.extension("mastery")[L._STATE_KEY] = [
                L.Passage("膜.pdf", ("page", "12"), CHOLESTEROL)
            ]
            arguments = {
                "knowledge_point_id": "k0",
                "question": "关于胆固醇对膜流动性的作用，哪一项说法正确？",
                "question_type": "choice",
                "options": [
                    {"label": "A", "body": "高温时降低膜的流动性"},
                    {"label": "B", "body": "任何温度都提高流动性"},
                    {"label": "C", "body": "只存在于细菌的细胞膜"},
                ],
                "expected_answer": "A",
                "teaching_text": LESSON,
            }
            opened = AssertionError("a card must not wait for a document")
            with patch(
                "integration.shared_document_extraction.extract_document", side_effect=opened
            ) as extract:
                result = await T.MasteryQuizTool().execute(
                    **loop.augment_kwargs("mastery_quiz", arguments, context)
                )
        self.assertTrue(result.success, result.content)
        extract.assert_not_called()
        self.assertIn(
            "- 膜.pdf · 第 12 页", result.metadata["mastery_question"]["source_footer"]
        )


class TheManifest(unittest.TestCase):
    def test_names_are_read_back_from_the_rows_the_tutor_sees(self):
        names = {"nb-1": "酶 \"动力学\" 'v2'", "bk-2": "第 3 章\\膜", "wf-3": "it's here"}
        rows = [
            TopicMaterial(sid=sid, kind="notebook", name=name, full_text="x", note="note")
            for sid, name in names.items()
        ]
        rows.append(TopicMaterial(sid="", kind="knowledge_base", name="库", note="search with rag"))
        self.assertEqual(
            material_names(render_topic_manifest(TopicMaterials(materials=rows))[0]), names
        )


if __name__ == "__main__":
    unittest.main()
