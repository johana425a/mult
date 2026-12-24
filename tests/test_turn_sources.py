"""What a quiz and a report read of the learner's files (ADR 0089)."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "upstream" / "DeepTutor"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from deeptutor.agents._shared import turn_sources as module
from deeptutor.agents._shared.read_through import read_through
from deeptutor.agents._shared.turn_sources import (
    COURSE,
    EARLIER,
    TurnSource,
    TurnSources,
    turn_sources,
)
from deeptutor.core.context import Attachment, UnifiedContext
from deeptutor.utils.passages import tokens_in

SAID = {
    3: "米氏方程描述反应速度与底物浓度的关系，Km 是反应速度达到最大速度一半时的底物浓度。",
    12: "竞争性抑制剂与底物争夺活性中心，Km 增大而 Vmax 不变。",
    30: "别构酶的动力学曲线呈 S 形，不符合米氏方程。",
}
CHAPTERS = {1: "第一章 绪论", 11: "第二章 抑制作用", 25: "第三章 别构调节"}


def page(number: int, length: int = 850) -> str:
    """A page of a handout with something on it that no other page has."""
    words = f"这一页讲的是第{number}种辅料的保存办法，编号{number * 37}，与别的页没有关系。"
    text = "\n".join(filter(None, [CHAPTERS.get(number), SAID.get(number)]))
    return f"--- Page {number} ---\n{text}\n" + words * (length // len(words))


def handout(pages: int = 60) -> str:
    return "\n\n".join(page(number) for number in range(1, pages + 1))


def sources(
    request: str = "", *more: TurnSource, text: str | None = None, note: str = "", **given
) -> TurnSources:
    first = TurnSource("at-1", "讲义.pdf", handout() if text is None else text, note=note)
    return TurnSources([first, *more], request=request, language="zh", **given)


def pages_of(passages) -> list[int]:
    return [int(passage.place[1]) for passage in passages]


def opened(request: str, **given) -> set[int]:
    """The pages that a step can see when it has room for all of them."""
    return set(pages_of(sources(request, **given).for_topic("", limit=10**6)))


class ThePicturesOfAStep(unittest.TestCase):
    """A scan of forty pages sent its first twelve with every question, seven megabytes."""

    SCANNED, FIGURE = 450_000, 60_000

    @staticmethod
    def scan(pages: int, pictures: int = 12) -> str:
        marks = {number: f"\n[图片 {number}: image-{number:02d}.jpg]" for number in range(1, pictures + 1)}
        return "\n\n".join(page(number) + marks.get(number, "") for number in range(1, pages + 1))

    @staticmethod
    def taken(*numbers: int, size: int = SCANNED, document: str = "1") -> list[Attachment]:
        return [
            Attachment(type="image", id=f"{document}-e{number:02d}", base64="A" * (size * 4 // 3))
            for number in numbers
        ]

    def shown(self, given: TurnSources, pictures: list[Attachment], **step) -> list[str]:
        chosen, self.said = given.pictures(pictures, **step)
        return [picture.id for picture in chosen]

    def test_a_question_brings_the_pages_that_it_is_about(self):
        given = sources(text=self.scan(60))
        pictures = self.taken(*range(1, 13))
        self.assertIn("1-e03", self.shown(given, pictures, passages=given.for_step("米氏方程 Km")))
        self.assertIn("第 3 页的 [图片 3]", self.said)
        there = self.shown(given, pictures, passages=given.for_step("竞争性抑制剂"))
        self.assertIn("1-e12", there)
        self.assertNotIn("1-e03", there)
        # The pictures that the application takes out of a long file end before page 30.
        self.assertEqual(self.shown(given, pictures, passages=given.for_step("别构酶", limit=1_000)), [])
        self.assertEqual(self.said, "")

    def test_what_is_closest_goes_first_when_there_is_room_for_four(self):
        given = sources(text=self.scan(12))
        whole = given.for_topic("竞争性抑制剂")
        self.assertEqual(len(whole), 12)
        there = self.shown(given, self.taken(*range(1, 13)), passages=whole)
        self.assertEqual((len(there), "1-e12" in there), (4, True))
        self.assertEqual(there, sorted(there))

    def test_the_page_that_is_named_goes_first(self):
        for pages in (12, 60):
            with self.subTest(pages=pages):
                given = sources("根据第 9 页出两道题", text=self.scan(pages))
                there = self.shown(given, self.taken(*range(1, 13)), about="根据第 9 页出两道题")
                self.assertEqual(there, ["1-e09"])

    def test_figures_of_a_short_handout_all_go_along(self):
        given = sources(text=self.scan(8, pictures=8))
        figures = self.taken(*range(1, 9), size=self.FIGURE)
        self.assertEqual(len(self.shown(given, figures, about="看图题")), 8)

    def test_a_step_that_plans_sees_the_first_pages(self):
        given = sources(text=self.scan(60))
        self.assertEqual(self.shown(given, self.taken(*range(1, 13))), ["1-e01", "1-e02", "1-e03", "1-e04"])

    def test_what_the_learner_attached_always_goes_along(self):
        own = Attachment(type="image", id="abc", filename="板书.jpg", base64="A" * 9_000_000)
        given = sources(text=self.scan(60))
        there = self.shown(given, [own, *self.taken(*range(1, 13))], passages=given.for_step("米氏方程 Km"))
        self.assertEqual(there[0], "abc")
        self.assertIn("1-e03", there)
        self.assertTrue(self.said.startswith("随这条消息的图片依次是：学习者发来的 1 张图片；《讲义.pdf》"))
        self.assertEqual(self.shown(given, [own], passages=given.for_step("别构酶")), ["abc"])
        self.assertEqual(self.shown(TurnSources(), [own]), ["abc"])
        self.assertEqual(self.said, "")

    def test_a_picture_goes_with_every_passage_of_its_page(self):
        first = "--- Page 1 ---\n葡萄糖激酶的动力学曲线\n" + "讲义的开头。" * 500 + "\n[图片 1: image-01.jpg]"
        given = sources(text="\n\n".join([first, *(page(number) for number in range(2, 41))]))
        passages = given.for_step("葡萄糖激酶", limit=1_300)
        self.assertEqual([(passage.place, "[图片 1" in passage.text) for passage in passages], [(("page", "1"), False)])
        self.assertEqual(self.shown(given, self.taken(1), passages=passages), ["1-e01"])

    def test_a_file_without_words_is_its_pictures(self):
        for request in ("", "酶"):
            given = sources(request, TurnSource("at-2", "照片.pdf", note="no text layer"), text=self.scan(60))
            pictures = self.taken(1, 2, 3, document="2", size=self.FIGURE)
            self.assertEqual(self.shown(given, pictures, about="酶"), ["2-e01", "2-e02", "2-e03"])
            self.assertEqual(
                self.shown(given, pictures, passages=given.for_step("米氏方程")),
                ["2-e01", "2-e02", "2-e03"],
            )

    def test_pages_that_are_not_read_yet_are_shown_to_a_step_about_all_of_it(self):
        given = sources(text=self.scan(3, pictures=3), note="still being read")
        self.assertEqual(
            self.shown(given, self.taken(*range(1, 13), size=self.FIGURE)),
            [f"1-e{number:02d}" for number in range(1, 13)],
        )

    def test_a_picture_that_is_not_at_hand_counts_as_a_page(self):
        given = sources(text=self.scan(12))
        there = self.shown(given, [Attachment(type="image", id=f"1-e{n:02d}", url="/x") for n in range(1, 13)])
        self.assertEqual(len(there), 4)

    def test_the_pictures_of_a_file_that_came_twice_go_once(self):
        """The page sends the files of an outline again when the learner confirms it."""
        first = TurnSource("at-1", "讲义.pdf", self.scan(12))
        kept = module._without_copies([first, TurnSource("at-0", "讲义.pdf", self.scan(12)[:5_000], EARLIER)])
        self.assertEqual([(source.id, source.copies) for source in kept], [("at-1", ("at-0",))])
        pictures = [*self.taken(*range(1, 13)), *self.taken(1, 2, 3, 4, document="0")]
        self.assertEqual(self.shown(TurnSources(kept), pictures), ["1-e01", "1-e02", "1-e03", "1-e04"])

    def test_english(self):
        given = TurnSources([TurnSource("at-1", "a.pdf", self.scan(12))], language="en")
        self.shown(given, self.taken(1))
        self.assertIn("[图片 1] from “a.pdf”, page 1.", self.said)


class WhatARequestIsAbout(unittest.TestCase):
    def test_words_that_only_ask_are_not_a_subject(self):
        for request in (
            "根据这份讲义出 5 道选择题",
            "帮我把附件做成一套测验",
            "只考重点内容，难一点",
            "Please make 5 multiple-choice questions from the attached file",
            "写一份报告",
            "再仿一套，只要选择题",
            "换一批",
            "继续",
            "再出几道难一点的",
            "仿照刚才的试卷再出一套",
            "同样的题型再来 3 道，不要和前面重复",
            "帮我出一套期末模拟卷",
            "题目太简单了，再难一些",
            "Another set, harder",
            "Ten more like these, only multiple choice",
        ):
            with self.subTest(request):
                self.assertEqual(sources(request, text="").subjects, [])

    def test_the_subject_is_what_is_left(self):
        for request, subject in (
            ("出 5 道关于米氏方程的题", "米氏方程"),
            ("根据讲义写一份关于竞争性抑制的报告", "竞争性抑制"),
            ("Make a quiz about inhibition", "inhibition"),
            # Words that ask for more also stand in names.
            ("再出 3 道关于再灌注损伤的题", "再灌注损伤"),
            ("关于再出血的预防出题", "再出血"),
            ("出几道格式塔心理学的题", "格式塔心理学"),
            ("DNA 重复序列，出 3 道题", "重复序列"),
            ("换热器，再来一套", "换热器"),
            ("More problems about set theory", "theory"),
        ):
            with self.subTest(request):
                self.assertIn(subject, sources(request, text="").subjects)

    def test_pages_and_chapters_are_places_and_no_subject(self):
        for request, first, last in (
            ("根据第三章出题", 25, 60),
            ("根据第二章出 3 道题", 11, 24),
            ("第 12 到 20 页，出 5 道题", 12, 20),
            ("只考前 10 页", 1, 10),
            ("第5页", 5, 5),
            ("Questions about pages 12-14, please", 12, 14),
        ):
            with self.subTest(request):
                asked = sources(request)
                plan = asked.plan(lookup=True, numbered=True)
                self.assertEqual(asked.subjects, [])
                for number in (first, last):
                    self.assertIn(f"第 {number} 页", plan)
                for number in {first - 1, last + 1} - {0, 61}:
                    self.assertNotIn(f"] 第 {number} 页", plan)

    def test_a_chapter_is_found_in_an_english_book(self):
        text = "\n".join(
            f"--- Page {number} ---\nChapter {number}\n" + f"Fact {number * 13} stands here. " * 200
            for number in range(1, 9)
        )
        plan = sources("第三章出题", text=text).plan(lookup=True, numbered=True)
        self.assertIn("第 3 页", plan)
        self.assertNotIn("第 4 页", plan)

    def test_a_table_of_contents_is_not_the_chapter(self):
        contents = "--- Page 1 ---\n目录\n第一章 绪论\n第二章 抑制作用\n第三章 别构调节\n"
        body = "\n\n".join(page(number) for number in range(1, 41)).replace("--- Page 1 ---", "--- Page 0 ---")
        plan = sources("第三章", text=contents + body).plan(lookup=True, numbered=True)
        self.assertNotIn("] 第 1 页", plan)
        self.assertIn("] 第 25 页", plan)

    def test_every_place_that_is_named_counts(self):
        for request, pages in (
            ("第三章和第一章各出 5 道", {*range(1, 11), *range(25, 61)}),
            ("只考第 3、5–6、9 页", {3, 5, 6, 9}),
            ("pages 12-14 and 18", {12, 13, 14, 18}),
            ("第 55 页以后", set(range(55, 61))),
            ("前两章", set(range(1, 25))),
            ("根据第二章第 12 页", {12}),
        ):
            with self.subTest(request):
                self.assertEqual(opened(request), pages)

    def test_a_section_is_looked_for_in_its_chapter(self):
        text = "\n\n".join(
            f"--- Page {number} ---\n{title}\n{'这一页讲的内容各不相同。' * 250}{number}"
            for number, title in enumerate(
                ("第一章 绪论", "第一节 历史", "第二节 命名", "第二章 抑制", "第一节 可逆抑制", "第二节 不可逆抑制"), 1
            )
        )
        self.assertEqual(opened("第二章第二节", text=text), {6})
        self.assertEqual(opened("第二章，第一节", text=text), {5})
        # Neither is lost when the document has no such section.
        self.assertEqual(opened("第二章第九节", text=text), {4, 5, 6})

    def test_sections_with_a_number_of_their_own(self):
        titles = ("3.1 定义", "3.2 竞争性抑制", "3.2.1 动力学", "3.2 mM 的底物", "3.3 小结", "4.1 别构")
        text = "\n\n".join(
            f"--- Page {number} ---\n{title}\n{'这一页讲的内容各不相同。' * 250}{number}"
            for number, title in enumerate(titles, 1)
        )
        for request, pages in (
            ("根据 3.2 节出题", {2, 3, 4}),
            ("第3.1节和第4.1节", {1, 6}),
            ("第三章", {1, 2, 3, 4, 5}),
            ("sections 3.2 to 3.3", {2, 3, 4, 5}),
        ):
            with self.subTest(request):
                self.assertEqual(opened(request, text=text), pages)

    def test_a_number_that_names_no_place(self):
        for request in ("出三章的题", "写一份 5 页的报告", "写成 3 页左右", "2 节课的内容", "pH 3.2 时的活性"):
            with self.subTest(request):
                plan = sources(request).plan()
                self.assertNotIn("指定", plan)
                self.assertIn("第 1 页", plan)
                self.assertIn("第 60 页", plan)

    def test_a_confirmed_outline_keeps_to_the_pages_of_the_request(self):
        found = sources("根据第 12 到 14 页写报告")
        self.assertEqual(set(pages_of(found.for_topic("酶的结构", "概述"))), {12, 13, 14})
        # The learner has changed a part of it: that part names its pages itself.
        pages = set(pages_of(found.for_topic("别构", "讲义第 40–41 页")))
        self.assertLessEqual({40, 41}, pages)
        self.assertLessEqual(pages, {12, 13, 14, 40, 41})

    def test_a_part_of_an_outline_may_be_about_the_other_file(self):
        found = sources("根据第 12 到 14 页写报告", TurnSource("at-2", "实验.pdf", handout(9)))
        self.assertEqual({p.source.name for p in found.for_topic("实验.pdf 的步骤")}, {"实验.pdf"})

    def test_a_place_that_is_not_there_is_said(self):
        plan = sources("根据第九章出题").plan(lookup=True, numbered=True)
        self.assertIn("请求指定了第九章，但在资料里没有找到", plan)
        self.assertIn("[1] 第 1 页", plan)
        # One of two is there.
        plan = sources("根据第三章和第九章出题").plan()
        self.assertIn("请求指定了第九章，但在资料里没有找到", plan)
        self.assertIn("请求指定的第三章，下面只列这一部分", plan)
        self.assertNotIn("第 24 页", plan)


class WhatAStepReads(unittest.TestCase):
    def test_a_short_handout_goes_whole_into_every_step(self):
        short = sources("出题", text=handout(5))
        self.assertTrue(short.short)
        for number in range(1, 6):
            self.assertIn(page(number).splitlines()[-1], short.common())
        self.assertEqual(short.for_step("米氏方程"), [])
        self.assertEqual(short.index, {}, "nothing is left to look up")

    def test_a_long_one_is_shown_from_the_first_page_to_the_last(self):
        plan = sources("根据这份讲义出题").plan(lookup=True, numbered=True)
        self.assertLess(len(plan), module.PLAN_CHARS * 1.1)
        shown = [number for number in range(1, 61) if f"] 第 {number} 页" in plan]
        self.assertIn(1, shown)
        self.assertIn(60, shown)
        self.assertGreater(len(shown), 30)
        self.assertIn("没有列全", plan)
        self.assertIn("第二章 抑制作用 (第 11 页)", plan)
        self.assertEqual(sources("出题").common(), "")

    def test_what_the_request_is_about_is_shown_in_full(self):
        plan = sources("出 5 道关于别构酶的题").plan(lookup=True, numbered=True)
        about = plan.split("] 第 30 页\n", 1)[1]
        self.assertTrue(about.startswith(SAID[30]))
        self.assertIn("[1] 第 1 页（节选）", plan)

    def test_a_question_gets_the_pages_that_it_is_about(self):
        long = sources("根据这份讲义出题")
        self.assertIn(12, pages_of(long.for_step("竞争性抑制剂对 Vmax 的影响")))
        self.assertIn(3, pages_of(long.for_step("米氏方程中 Km 的含义")))
        self.assertEqual(long.for_step("光合作用"), [])
        written = long.written(long.for_step("别构酶"))
        self.assertIn("### 《讲义.pdf》第 30 页", written)
        self.assertLess(len(written), module.STEP_CHARS * 1.2)

    def test_the_plan_can_name_passages_in_any_language(self):
        long = sources("Make a quiz")
        self.assertEqual(pages_of(long.for_step("allosteric enzymes", [30])), [30])
        self.assertEqual(long.for_step("allosteric enzymes", [999]), [])

    def test_a_question_stays_within_the_pages_that_were_asked_for(self):
        within = sources("根据第 1 到 5 页出题")
        found = pages_of(within.for_step("米氏方程"))
        self.assertIn(3, found)
        self.assertLessEqual(max(found), 5, "page 30 speaks of it, too")

    def test_a_small_model_gets_less(self):
        self.assertLess(len(sources("出题", window=8_000).plan(lookup=True, numbered=True)), 4_000)
        self.assertFalse(sources("出题", text=handout(5), window=8_000).short)

    def test_every_file_gets_its_share(self):
        second = TurnSource("at-2", "补充.docx", "补充材料说明了镁离子的作用。" * 20)
        plan = sources("根据这两份资料出题", second).plan(lookup=True, numbered=True)
        self.assertIn("《补充.docx》", plan)
        self.assertEqual(plan.count("镁离子"), 20)
        self.assertLess(len(plan), module.PLAN_CHARS * 1.1)

    def test_a_digest_names_only_what_its_step_can_use(self):
        long = sources("根据这份讲义出题")
        plain = long.plan()
        self.assertNotIn("read_source", plain)
        self.assertNotIn("at-1", plain)
        self.assertNotIn("[1]", plain)
        self.assertIn("第 1 页（节选）\n", plain)
        self.assertIn("read_source", long.plan(lookup=True))
        self.assertIn("id: at-1", long.plan(lookup=True))
        self.assertIn("id: at-1", long.listing())
        self.assertEqual(sources("出题", text="短文").listing(), "", "every step has all of it")

    def test_a_part_of_a_report_starts_from_the_pages_that_its_outline_names(self):
        long = sources("根据讲义写一份报告")
        for title, about, pages in (
            ("Competitive inhibition", "讲义第 12–13 页：竞争性抑制（competitive inhibition）", [12, 13]),
            ("别构调节", "依据《讲义》第三章，说明曲线为什么呈 S 形", [30]),
            ("竞争性抑制", "", [12]),
        ):
            with self.subTest(title):
                found = pages_of(long.for_topic(title, about))
                self.assertLessEqual(set(pages), set(found))
        self.assertLess(sum(len(p.text) for p in long.for_topic("竞争性抑制")), module.TOPIC_CHARS * 1.1)
        # Whoever wrote the outline has read everything: the pages it names are not cut short.
        self.assertLessEqual(set(range(20, 41)), set(pages_of(long.for_topic("辅料", "《讲义》第 20–40 页"))))
        whole = long.for_topic("综述", "《讲义》第 1–60 页")
        self.assertLess(sum(len(p.text) for p in whole), module.NAMED_CHARS * 1.1)
        self.assertGreater(max(pages_of(whole)), 55)
        # No word in common and no page: something from every part is better than nothing.
        spread = pages_of(long.for_topic("Allosteric regulation"))
        self.assertIn(1, spread)
        self.assertGreater(max(spread), 40)
        short = sources("写报告", text=handout(5))
        self.assertEqual(pages_of(short.for_topic("米氏方程")), [1, 2, 3, 4, 5])

    def test_a_part_of_a_report_reads_the_file_that_it_names(self):
        both = sources("写一份报告", TurnSource("at-2", "课本.pdf", handout(40)))
        found = both.for_topic("竞争性抑制", "《课本》第 12 页")
        self.assertEqual({passage.source.id for passage in found}, {"at-2"})
        self.assertEqual({p.source.id for p in both.for_topic("竞争性抑制", "两份资料的第 12 页")}, {"at-1", "at-2"})

    def test_a_course_without_the_subject_gives_a_report_nothing(self):
        course = TurnSources([TurnSource("wf-1", "课本.pdf", handout(40), COURSE)], request="写一份关于光合作用的报告", language="zh")
        self.assertEqual(course.for_topic("光合作用"), [])

    def test_sheets_and_slides_are_places_too(self):
        text = "--- Sheet: 酶活 ---\n" + "温度 37 活性 98\n" * 1200 + "--- Slide 4 ---\n" + SAID[30]
        found = sources("出题", text=text).for_step("别构酶")
        self.assertIn(("slide", "4"), [passage.place for passage in found])


class AllOfItIsRead(unittest.TestCase):
    """The step that plans reads what the learner attached from the first page to the last."""

    def planned(self, request: str = "出 5 道题", window: int = 1_000_000, **given) -> str:
        return sources(request, window=window, **given).plan(numbered=True, whole=True)

    def test_sixty_pages_and_three_hundred(self):
        for pages, chars in ((60, 850), (300, 1_000)):
            text = "\n\n".join(page(number, chars) for number in range(1, pages + 1))
            planned = self.planned(text=text)
            self.assertIn("全文如下", planned)
            for number in range(1, pages + 1):
                self.assertIn(f"编号{number * 37}，", planned)

    def test_a_chapter_is_read_whole_and_nothing_else(self):
        planned = self.planned("根据第二章出 5 道题")
        self.assertEqual(
            [number for number in range(1, 61) if f"第{number}种辅料" in planned],
            list(range(11, 25)),
        )

    def test_other_steps_go_by_passages(self):
        self.assertLess(len(sources("出 5 道题", window=1_000_000).plan(lookup=True)), 26_000)

    def test_a_model_with_a_small_window_reads_it_in_parts(self):
        some = sources("出 5 道题", window=32_768)
        self.assertNotIn("全文如下", some.plan(numbered=True, whole=True))
        parts = some.in_parts(numbered=True)
        self.assertGreater(len(parts), 1)
        for number in range(1, 61):
            self.assertIn(f"编号{number * 37}，", "".join(parts))
        self.assertGreaterEqual(sum(some.pages_in_parts()), 60)
        sizes = [tokens_in(part) for part in parts]
        self.assertLess(max(sizes), 32_768 * 0.8)
        self.assertGreater(min(sizes), max(sizes) * 0.8)

    def test_an_english_text_takes_fewer_requests(self):
        text = "\n\n".join(
            f"--- Page {n} ---\n" + f"Page {n} explains how an enzyme binds its substrate. " * 40
            for n in range(1, 61)
        )
        self.assertEqual(sources("quiz me", text=text, window=65_536).in_parts(), [])
        self.assertGreater(len(sources("出题", text=handout(120), window=65_536).in_parts()), 1)

    def test_a_library_goes_by_passages_and_the_learner_hears_it(self):
        long = "\n\n".join(page(number, 2_000) for number in range(1, 260))
        some = sources("出 5 道题", text=long, window=1_000_000)
        self.assertTrue(some.too_long)
        self.assertLess(len(some.plan(numbered=True, whole=True)), 26_000)
        self.assertIn("第几章或第几页", some.notice())
        chapter = sources("第二章出 5 道题", text=long, window=1_000_000)
        self.assertFalse(chapter.too_long)
        self.assertEqual(chapter.notice(), "")

    def test_the_materials_of_a_course_are_searched_for_its_objective(self):
        course = TurnSource("wf-1", "教材.pdf", handout(), COURSE, "material")
        some = TurnSources([course], request="出 5 道题", focus="别构酶", language="zh", window=10**6)
        self.assertFalse(some.too_long)
        self.assertLess(len(some.plan(numbered=True, whole=True)), 26_000)


class ReadInParts(unittest.TestCase):
    def read(self, answer, **given):
        asked, told = [], []

        async def ask(system, user, part, count):
            asked.append((system, user, part, count))
            await asyncio.sleep(0)
            return answer(part)

        async def tell(read, count):
            told.append((read, count))

        some = sources("出 5 道酶的题", window=32_768)
        notes = asyncio.run(read_through(some, "出 5 道酶的题", ask, tell=tell, **given))
        return some, notes, asked, told

    def test_every_part_is_read_once_and_the_notes_make_the_plan(self):
        some, notes, asked, told = self.read(lambda part: f"[{part}] 第 {part} 页：要点 {part}", numbered=True)
        self.assertGreater(len(asked), 1)
        self.assertEqual({count for *_, count in asked}, {len(asked)})
        everything = "".join(user for _, user, *_ in asked)
        for number in range(1, 61):
            self.assertIn(f"编号{number * 37}，", everything)
        self.assertIn("出 5 道酶的题", asked[0][1])
        self.assertIn("段落编号", asked[0][0])
        planned = some.plan(numbered=True, whole=True, notes=notes)
        for part in range(1, len(asked) + 1):
            self.assertIn(f"要点 {part}", planned)
        self.assertIn("从头到尾读完", planned)
        self.assertNotIn("节选", planned)
        self.assertEqual(told[-1], (None, None))
        self.assertGreaterEqual(told[-2][0], 60)

    def test_without_one_part_the_plan_goes_by_passages(self):
        def one_fails(part):
            if part == 2:
                raise RuntimeError("the model is busy")
            return "要点"

        for answer in (one_fails, lambda part: "" if part == 1 else "要点"):
            some, notes, _, told = self.read(answer)
            self.assertEqual(notes, "")
            self.assertEqual(told[-1], (None, None))
            self.assertIn("没有列全", some.plan(whole=True, notes=notes))

    def test_one_request_needs_no_notes(self):
        async def ask(*_):
            raise AssertionError("nothing to ask")

        for some in (sources("出题", window=10**6), sources("出题", text="很短", window=8_000), TurnSources()):
            self.assertEqual(asyncio.run(read_through(some, "出题", ask)), "")


class WhichSourcesCount(unittest.TestCase):
    course = TurnSource("wf-1", "课本.pdf", handout(40), COURSE)
    before = TurnSource("at-0", "上周讲义.pdf", handout(40), EARLIER)

    def test_what_came_with_the_message_goes_first(self):
        both = sources("根据这份讲义出题", self.course, self.before)
        self.assertEqual([source.id for source in both.main], ["at-1"])
        plan = both.plan(lookup=True, numbered=True)
        self.assertIn("这门课程还有下面这些资料", plan)
        self.assertIn("《上周讲义.pdf》（id: at-0", plan)
        self.assertEqual(set(both.index), {"at-1", "wf-1", "at-0"})

    def test_an_earlier_file_is_not_the_subject_of_every_later_request(self):
        about = TurnSources([self.before], request="出 5 道关于拿破仑战争的题", language="zh")
        self.assertEqual(about.main, ())
        self.assertIn("请求说的就是它们时才用", about.plan(lookup=True, numbered=True))
        again = TurnSources([self.before], request="再出 5 道题", language="zh")
        self.assertEqual(again.main, (self.before,))
        named = TurnSources([self.before], request="关于别构酶再出 5 道题", language="zh")
        self.assertEqual(named.main, (self.before,))

    def test_an_exam_paper_stays_the_subject_whatever_the_next_message_says(self):
        """"Now about Napoleon" in the settings for imitating a paper is still about that paper."""
        given = {"request": "换成关于拿破仑战争的", "language": "zh"}
        self.assertEqual(TurnSources([self.course, self.before], **given).main, (self.course,))
        same = TurnSources([self.course, self.before], same_files=True, **given)
        self.assertEqual(same.main, (self.before,))
        locked = TurnSource("at-0", "试卷.pdf", "", EARLIER, note="is encrypted")
        self.assertEqual(TurnSources([locked], **given).unread, ())
        self.assertEqual(TurnSources([self.course, locked], same_files=True, **given).unread, (locked,))

    def test_the_course_is_read_around_the_knowledge_point(self):
        learning = TurnSources([self.course], request="出 3 道题", focus="竞争性抑制", language="zh")
        plan = learning.plan(lookup=True, numbered=True)
        self.assertIn(SAID[12], plan)
        self.assertNotIn("] 第 40 页", plan)

    def test_another_text_is_another_key(self):
        self.assertEqual(sources("甲").key, sources("乙").key)
        self.assertNotEqual(sources(text="甲").key, sources(text="乙").key)
        self.assertEqual(TurnSources().key, "")

    def test_no_sources_no_words(self):
        nothing = TurnSources(request="出题")
        self.assertEqual((nothing.plan(), nothing.common(), nothing.notice()), ("", "", ""))
        self.assertEqual(nothing.for_step("Km"), [])
        self.assertFalse(nothing.short)


class WhatCouldNotBeRead(unittest.TestCase):
    def broken(self, note: str, text: str = "", request: str = "根据这份讲义出题", language="zh"):
        source = TurnSource("at-1", "讲义.pdf", text, note=note)
        return TurnSources([source], request=request, language=language)

    def test_the_model_is_told_not_to_guess(self):
        plan = self.broken("is encrypted and cannot be read").plan(lookup=True, numbered=True)
        self.assertIn("《讲义.pdf》没有读出文字", plan)
        self.assertIn("不要猜测", plan)

    def test_the_learner_hears_why_and_what_helps(self):
        for note, said in (
            ("this PDF is encrypted; it cannot be quoted", "有密码"),
            ("workspace_document_locked", "有密码"),
            (".doc is an old Office format without a text reader here", "docx"),
            ("skipped: the attachments of this message are too large together", "太大"),
            ("has no text layer; workspace_document_no_readable_text", "图片"),
            (".zip files have no text reader here", "这种格式"),
            ("EOF marker not found", "损坏"),
        ):
            with self.subTest(note):
                notice = self.broken(note).notice()
                self.assertIn("《讲义.pdf》没能读出来", notice)
                self.assertIn(said, notice)
                self.assertNotRegex(notice, "[a-z]{6}", "the words of the program stay out of it")
        self.assertIn("password", self.broken("is encrypted", language="en").notice())

    def test_a_part_is_a_part(self):
        partly = self.broken("still being read on this computer; the first 9 of 60 pages are there", handout(9))
        self.assertIn("只读到一部分", partly.notice())
        self.assertIn("过一会儿", partly.notice())
        self.assertIn("只读出了一部分", partly.plan(lookup=True, numbered=True))

    def test_pages_that_are_there_do_not_wait_for_the_others(self):
        note = "still being read on this computer; the first 35 of 60 pages are there"
        for request, missing in (
            ("根据第 12 到 14 页出题", False),
            ("第 35 页", False),
            ("根据第 34 到 36 页出题", True),
            ("根据第 12 页以后出题", True),
            ("根据第三章出题", True),
            ("根据附件出题", True),
        ):
            with self.subTest(request):
                given = sources(request, text=handout(35), note=note)
                self.assertEqual("只读到一部分" in given.notice(), missing)
                self.assertEqual("只读出了一部分" in given.plan(lookup=True), missing)
        cut = sources("根据第 12 到 14 页出题", text=handout(35), note="its text was truncated")
        self.assertIn("只读到一部分", cut.notice())  # Nobody reads on: the learner should know.

    def test_a_request_that_names_a_subject_can_do_without_the_file(self):
        self.assertTrue(self.broken("is encrypted").nothing_to_go_by)
        self.assertFalse(self.broken("is encrypted", request="关于米氏方程出题").nothing_to_go_by)
        self.assertFalse(self.broken("", handout(2)).nothing_to_go_by)


class TheSourcesOfATurn(unittest.TestCase):
    """From the context of a turn, with the files that the upload could not read."""

    def collect(self, rows, texts, *, read=None, told=None, goes_on=False, same_files=False, request="出题", **given):
        asked, self.waits = [], []

        async def ground(source, *, wait, **_options):
            asked.append(source.metadata["path"])
            self.waits.append(wait)
            await asyncio.sleep(given.pop("seconds", 0))
            return read

        async def progress(_source, **_options):
            return SimpleNamespace(units_read=7, unit_count=40)

        context = UnifiedContext(
            session_id="s", user_message=f"[Workspace Context]\n米氏方程\n\n[User Question]\n{request}",
            language="zh", source_manifest=given.pop("manifest", ""),
            metadata={"learner_message": request, "source_entries": rows, "source_index": texts, **given},
        )
        with mock.patch.object(module, "ground_workspace_source", ground), \
                mock.patch.object(module, "reading_progress", progress), \
                mock.patch.object(module, "_TELL_SECONDS", 0.01), \
                mock.patch("deeptutor.learning.workspace_sources._trusted_workspace_id", lambda: "ws_1"):
            found = asyncio.run(turn_sources(context, tell=told, goes_on=goes_on, same_files=same_files))
        self.asked = asked
        return found

    @staticmethod
    def row(source_id="at-1", **fields):
        return {"id": source_id, "name": "扫描讲义.pdf", "kind": "attachment", "age": 0, "note": "", "file": "", **fields}

    @staticmethod
    def answer(text="", **metadata):
        excerpt = f'[Workspace document: a.pdf; sha256=0; read excerpt]\n[locator={{"page": 1}}; extraction=ocr]\n{text}'
        return SimpleNamespace(
            available=bool(text), excerpt=excerpt if text else "",
            metadata={"units": [{"text": text, "assets": []}], "format": "pdf", "document": {"unit_count": 40}, **metadata},
        )

    def test_the_words_of_the_learner_are_the_request_and_not_the_context_around_them(self):
        self.assertEqual(self.collect([self.row()], {"at-1": "正文"}).subjects, [])

    def test_a_scan_is_read_from_the_file(self):
        row = self.row(note="has no text layer", file="chat/attachments/a.pdf")
        found = self.collect([row], {}, read=self.answer("别构酶呈 S 形"))
        self.assertEqual(self.asked, ["chat/attachments/a.pdf"])
        self.assertIn("别构酶呈 S 形", found.main[0].text)
        self.assertEqual(found.notice(), "")

    def test_a_text_that_was_cut_is_read_to_its_end(self):
        cut = "前面的正文... (truncated, 400000 chars total; turn quota hit)"
        found = self.collect([self.row(file="a.pdf")], {"at-1": cut}, read=self.answer("从头到尾"))
        self.assertIn("从头到尾", found.main[0].text)
        kept = self.collect([self.row(file="a.pdf")], {"at-1": cut}, read=self.answer(read_error="workspace_document_gone"))
        self.assertIn("前面的正文", kept.main[0].text)
        self.assertIn("只读到一部分", kept.notice())

    def test_a_file_that_has_its_text_is_not_opened_again(self):
        self.collect([self.row(file="a.pdf")], {"at-1": "全文"})
        self.assertEqual(self.asked, [])
        self.collect([self.row(note="is empty")], {})
        self.assertEqual(self.asked, [], "without a file there is nothing to open")

    def test_five_more_questions_are_about_the_scan_of_the_message_before(self):
        before = self.row("at-0", name="上次的扫描讲义.pdf", note="has no text layer", file="old.pdf", age=1)
        found = self.collect([before], {}, read=self.answer("别构酶呈 S 形"))
        self.assertEqual((self.asked, [source.id for source in found.main]), (["old.pdf"], ["at-0"]))
        self.assertGreater(self.waits[0], 60)
        locked = self.collect([before], {}, read=self.answer(read_error="workspace_document_locked"))
        self.assertTrue(locked.nothing_to_go_by)
        self.assertIn("《上次的扫描讲义.pdf》没能读出来", locked.notice())
        # A file that came with this message is what the request is about.
        self.collect([self.row(), before], {"at-1": "正文"})
        self.assertEqual(self.asked, [])

    def test_a_request_with_a_subject_does_not_wait_for_an_old_scan(self):
        before = self.row(note="has no text layer", file="old.pdf", age=3)
        found = self.collect([before], {}, request="关于拿破仑出 5 道题", read=self.answer(read_error="still_being_read"))
        self.assertLess(self.waits[0], 5)
        self.assertEqual((found.main, found.unread, found.notice()), ((), (), ""))
        self.assertFalse(found.nothing_to_go_by)
        # An exam paper that is imitated once more is waited for.
        same = self.collect([before], {}, request="关于拿破仑出 5 道题", read=self.answer("试卷"), same_files=True)
        self.assertGreater(self.waits[0], 60)
        self.assertEqual([source.id for source in same.main], ["at-1"])

    def test_a_confirmed_outline_goes_on_with_the_files_of_its_request(self):
        rows = [self.row("at-0", name="讲义.pdf", age=1), self.row("at-9", name="去年的.pdf", age=4)]
        texts = {"at-0": handout(), "at-9": "别的内容"}
        found = self.collect(rows, texts, goes_on=True)
        self.assertEqual([source.origin for source in found.all], [module.MESSAGE, EARLIER])
        self.assertEqual([source.origin for source in self.collect(rows, texts).all], [EARLIER, EARLIER])

    def test_a_file_that_was_sent_again_counts_once(self):
        rows = [self.row("at-1", name="讲义.pdf"), self.row("at-0", name="讲义.pdf", age=1), self.row("at-2", name="补充.pdf", age=1)]
        found = self.collect(rows, {"at-1": "正文", "at-0": "正文", "at-2": "补充"})
        self.assertEqual([source.id for source in found.all], ["at-1", "at-2"])

    def test_the_page_hears_how_far_it_is(self):
        heard = []

        async def told(read, count):
            heard.append((read, count))

        row = self.row(note="has no text layer", file="a.pdf")
        self.collect([row], {}, read=self.answer("正文"), told=told, seconds=0.05)
        self.assertIn((7, 40), heard)
        self.assertEqual(heard[-1], (None, None))

    def test_the_materials_of_a_course_have_their_names(self):
        manifest = "[Topic Materials]\n- id=wf-9  type=workspace_file  name='第八章 酶.pdf'  size=~3 KB"
        found = self.collect(
            [], {}, manifest=manifest, mastery_topic_source_index={"wf-9": handout(3)}, mastery_objective="米氏方程"
        )
        self.assertEqual([(s.name, s.origin) for s in found.main], [("第八章 酶.pdf", COURSE)])

    def test_a_turn_without_rows_still_has_its_texts(self):
        context = UnifiedContext(session_id="s", user_message="出题", language="zh", metadata={"source_index": {"x": "正文"}})
        self.assertEqual(asyncio.run(turn_sources(context)).main[0].text, "正文")


if __name__ == "__main__":
    unittest.main()
