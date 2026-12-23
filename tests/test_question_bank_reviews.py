"""The question bank tells the truth about an answer and about its next review.

Contract for ADR 0065. Every case goes through the store and the endpoints that
the question bank, the practice page and the Today page use, on a real database
in a temporary folder.
"""
import asyncio
import json
import sqlite3
import time

import pytest

from deeptutor.api.routers import practice as practice_api
from deeptutor.api.routers import question_notebook as api
from deeptutor.capabilities.mastery import tools as mastery
from deeptutor.capabilities.mastery.loop import MasteryLoopCapability
from deeptutor.core.context import Attachment, UnifiedContext
from deeptutor.learning import today
from deeptutor.learning.assessment import AssessmentRecord, record_assessment
from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule
from deeptutor.learning.service import LearningService
from deeptutor.learning.storage import LearningStore
from deeptutor.services.practice.answers import check_answer, picked_options, right_options
from deeptutor.services.practice.storage import PracticeStore
from deeptutor.services.session import sqlite_store

DAY = 86400
OPTIONS = {"A": "胃蛋白酶", "B": "葡萄糖", "C": "淀粉酶, 唾液中", "D": "水"}


@pytest.fixture
def bank(tmp_path, monkeypatch):
    store = sqlite_store.SQLiteSessionStore(tmp_path / "chat.db")
    for owner in (sqlite_store, api, practice_api):
        monkeypatch.setattr(owner, "get_sqlite_session_store", lambda: store)
    monkeypatch.setattr("deeptutor.services.session.get_sqlite_session_store", lambda: store)
    monkeypatch.setattr("deeptutor.services.session.get_session_store", lambda: store)
    monkeypatch.setattr(
        "deeptutor.learning.assessment._get_learning_store",
        lambda: LearningStore(root=tmp_path / "learning"),
    )
    asyncio.run(store.create_session("练习", session_id="s1"))
    return store


def answer(store, question_id="q1", user_answer="B", right=False, **fields):
    """What a quiz, a lesson or a book saves when a question is answered."""
    item = {
        "question_id": question_id, "turn_id": "t1", "question": f"题目 {question_id}",
        "question_type": "single_choice", "options": OPTIONS, "correct_answer": "A",
        "user_answer": user_answer, "is_correct": right, **fields,
    }
    asyncio.run(store.upsert_notebook_entries("s1", [item]))
    return saved(store, question_id)


def saved(store, question_id="q1"):
    listing = asyncio.run(store.list_notebook_entries(limit=100))["items"]
    return next(row for row in listing if row["question_id"] == question_id)


def change(entry, **fields):
    asyncio.run(api.update_entry(entry["id"], api.EntryUpdateRequest(**fields)))


def in_queue(store, days=30.0):
    return PracticeStore(store.db_path).queue("UTC", now=time.time() + days * DAY, limit=100)


class TestReadingAnAnswer:
    @pytest.mark.parametrize("text", ["A,C", "A、C", "a；c", "C A", "AC", "A\nC"])
    def test_every_way_to_write_several_options(self, text):
        entry = {"question_type": "multi_choice", "options": OPTIONS, "correct_answer": text}
        assert right_options(entry) == ["A", "C"]
        assert check_answer(entry, "C,A") is True
        assert check_answer(entry, "A") is False

    def test_several_options_written_out_with_a_comma_inside_one_are_not_guessed(self):
        entry = {"question_type": "multi_choice", "options": OPTIONS,
                 "correct_answer": "胃蛋白酶、淀粉酶, 唾液中"}
        assert right_options(entry) == []

    @pytest.mark.parametrize(
        ("said", "picked"),
        [("B", ["B"]), ("b.", ["B"]), ("葡萄糖", ["B"]), ("B) 葡萄糖", ["B"]), ("我选B，因为它最小", ["B"]),
         ("淀粉酶, 唾液中", ["C"]), ("不选B", []), ("都不是", []), ("", [])],
    )
    def test_a_pick_in_the_learners_words(self, said, picked):
        assert picked_options(
            {"question_type": "single_choice", "options": OPTIONS, "user_answer": said}
        ) == picked

    def test_an_unreadable_key_gives_neither_a_mark_nor_a_grade(self):
        entry = {"question_type": "single_choice", "options": OPTIONS, "correct_answer": "vitamin A"}
        assert right_options(entry) == []
        assert check_answer(entry, "A") is None

    def test_options_that_differ_only_in_case_are_told_apart(self):
        entry = {"question_type": "single_choice", "correct_answer": "aa",
                 "options": {"A": "Aa", "B": "AA", "C": "aa"}}
        assert right_options(entry) == ["C"]
        assert check_answer(entry, "B") is False

    def test_a_letter_names_its_option_before_a_text_that_looks_like_it(self):
        entry = {"question_type": "single_choice", "options": {"A": "B", "B": "A"},
                 "correct_answer": "B"}
        assert right_options(entry) == ["B"]

    def test_true_and_false_in_any_wording(self):
        entry = {"question_type": "true_false", "options": {"T": "True", "F": "False"},
                 "correct_answer": "正确", "user_answer": "false"}
        assert (right_options(entry), picked_options(entry)) == (["T"], ["F"])
        assert check_answer(entry, "T") is True

    def test_options_kept_as_a_list_do_not_hide_the_whole_bank(self, bank):
        answer(bank, "q1")
        answer(bank, "q2")
        with sqlite3.connect(bank.db_path) as conn:
            conn.execute("UPDATE notebook_entries SET options_json='[\"甲\", 2]' WHERE question_id='q1'")
        listing = asyncio.run(api.list_entries(**listing_defaults()))
        assert {item.question_id: item.options for item in listing.items}["q1"] == {"A": "甲", "B": "2"}


def listing_defaults(**fields):
    """The endpoint's own defaults; calling it directly does not fill them in."""
    return {
        "category_id": None, "mistakes_only": False, "uncategorized": False, "bookmarked": None,
        "is_correct": None, "course_id": "", "source": "", "material_id": "", "section_id": "",
        "assessment_type": "", "result": "", "mastery_path_id": "", "knowledge_point_id": "",
        "resolved": None, "score_trend": "", "search": "", "sort": "recent", "limit": 50,
        "offset": 0, **fields,
    }


class TestResolved:
    def test_a_resolved_question_is_in_no_review_and_in_no_count_of_them(self, bank):
        entry = answer(bank)
        assert in_queue(bank) == [entry["id"]]
        change(entry, resolved=True)
        assert in_queue(bank) == []
        practice = PracticeStore(bank.db_path)
        later = time.time() + 30 * DAY
        summary = practice.overview("UTC", now=later)
        assert (summary["total"], summary["mistakes"]) == (1, 1)
        assert (summary["due"], summary["overdue"], summary["paused"]) == (0, 0, 1)
        assert summary["next_due_at"] is None
        assert practice.due_entries(now=later) == []
        assert asyncio.run(practice_api.summary("UTC"))["paused"] == 1

    def test_reopening_brings_it_back_when_it_was_due(self, bank):
        entry = answer(bank)
        due = PracticeStore(bank.db_path).next_reviews([entry["id"]])
        change(entry, resolved=True)
        change(entry, resolved=False)
        assert PracticeStore(bank.db_path).next_reviews([entry["id"]]) == due

    def test_a_question_answered_right_still_comes_back(self, bank):
        # Every right answer is stored as resolved, which pauses nothing.
        entry = answer(bank, user_answer="A", right=True)
        assert entry["resolved"] is True
        assert in_queue(bank) == [entry["id"]]

    def test_a_former_mistake_answered_right_can_be_paused_too(self, bank):
        answer(bank)
        entry = answer(bank, user_answer="A", right=True)
        assert entry["practice"]["is_mistake"] and in_queue(bank) == [entry["id"]]
        change(entry, resolved=True)
        assert in_queue(bank) == []

    def test_another_wrong_answer_brings_it_back_the_same_one_saved_again_does_not(self, bank):
        change(answer(bank, user_answer="B"), resolved=True)
        entry = answer(bank, user_answer="B")  # The quiz page saves all answers again.
        assert (entry["resolved"], in_queue(bank)) == (True, [])
        entry = answer(bank, user_answer="D")
        assert (entry["resolved"], in_queue(bank)) == (False, [entry["id"]])

    def test_forgetting_it_in_an_open_practice_brings_it_back(self, bank):
        entry = answer(bank)
        change(entry, resolved=True)
        PracticeStore(bank.db_path).review(entry["id"], "request-000000001", 0, "again", "B")
        assert in_queue(bank) == [entry["id"]]

    def test_it_leaves_the_recent_mistakes_of_today(self, bank):
        asyncio.run(record_assessment(AssessmentRecord(
            session_id="s1", turn_id="t1", question_id="q1", question="题目", user_answer="B",
            options=OPTIONS, correct_answer="A", is_correct=False, question_type="single_choice",
        )))

        def recent():
            with sqlite3.connect(bank.db_path) as conn:
                conn.row_factory = sqlite3.Row
                return [row["entry_id"] for row in today._recent_mistakes(conn, time.time())]

        entry = saved(bank)
        assert recent() == [entry["id"]]
        change(entry, resolved=True)
        assert recent() == []

    def test_questions_resolved_before_this_rule_are_paused(self, tmp_path, bank):
        entry = answer(bank)
        with sqlite3.connect(bank.db_path) as conn:
            conn.execute("UPDATE notebook_entries SET resolved=1")
            conn.execute("DROP TRIGGER practice_reopen")
            conn.execute("DROP TRIGGER practice_capture_update")
            conn.execute("ALTER TABLE practice_review_state DROP COLUMN paused")
        upgraded = sqlite_store.SQLiteSessionStore(bank.db_path)
        assert in_queue(upgraded) == []
        change(entry, resolved=False)
        assert in_queue(upgraded) == [entry["id"]]


class TestTheFirstReviewCountsFromTheAnswer:
    @pytest.mark.parametrize(
        "fields", [{"bookmarked": True}, {"followup_session_id": "chat"}, {"ai_judgment": "✅ 正确"}]
    )
    def test_a_note_about_the_answer_does_not_move_it(self, bank, fields):
        entry = answer(bank, user_answer="A", right=True)
        with sqlite3.connect(bank.db_path) as conn:
            conn.execute("UPDATE notebook_entries SET updated_at = updated_at - ?", (2 * DAY,))
        due = PracticeStore(bank.db_path).next_reviews([entry["id"]])
        change(entry, **fields)
        assert PracticeStore(bank.db_path).next_reviews([entry["id"]]) == due


class TestAStoredReview:
    def test_the_thoughts_saved_with_an_older_one_are_not_shown(self, bank):
        change(answer(bank), ai_judgment="<think>漏减 1，所以错。</think>\n\n⚠️ 部分正确")
        assert saved(bank)["ai_judgment"] == "⚠️ 部分正确"


class TestWithdrawnQuestion:
    def test_it_is_no_mistake_and_never_comes_back(self, bank):
        answer(bank)
        entry = answer(bank, result="voided")
        assert entry["result"] == "voided"
        assert not entry["practice"]["is_mistake"]
        assert in_queue(bank) == []
        assert PracticeStore(bank.db_path).overview("UTC")["mistakes"] == 0

    def test_one_withdrawn_earlier_leaves_the_mistakes_on_the_next_start(self, bank):
        answer(bank, result="voided")
        with sqlite3.connect(bank.db_path) as conn:
            conn.execute(
                "INSERT INTO practice_review_state(entry_id, is_mistake, first_wrong_at, due_at) "
                "SELECT id, 1, created_at, created_at FROM notebook_entries"
            )
        upgraded = sqlite_store.SQLiteSessionStore(bank.db_path)
        assert not saved(upgraded)["practice"]["is_mistake"]


class TestSearch:
    """What the learner types is found the way they read it on the page."""

    @pytest.fixture
    def searched(self, bank):
        answer(bank, "unit", question="Km 的单位与下列哪一项相同？")
        answer(
            bank, "formula", question=r"$v = \frac{V_{max}[S]}{K_m + [S]}$ 描述什么？",
            options={}, correct_answer="反应速率",
        )
        answer(bank, "percent", question="转化率是 50% 时", options={"A": "a_b", "B": "x"})
        return bank

    @pytest.mark.parametrize(
        ("text", "found"),
        [
            ("Km 单位", {"unit"}),  # not side by side in the question
            ("单位\u3000km", {"unit"}),
            ("单位 淀粉酶", {"unit"}),  # one word stands in an option
            ("单位 没有的词", set()),
            ("km", {"unit", "formula"}),  # written $K_m$
            ("K_m", {"unit", "formula"}),
            ("vmax 速率", {"formula"}),
            ("50%", {"percent"}),
            ("5%0", set()),
            ("_", {"formula", "percent"}),
            ("  ", {"unit", "formula", "percent"}),
        ],
    )
    def test_every_word_counts_and_formula_marks_do_not(self, searched, text, found):
        rows = asyncio.run(searched.list_notebook_entries(search=text))
        assert {row["question_id"] for row in rows["items"]} == found
        assert rows["total"] == len(found)

    def test_a_pasted_page_is_no_error(self, searched):
        text = " ".join(f"word{index}" for index in range(3_000))
        assert asyncio.run(searched.list_notebook_entries(search=text))["total"] == 0


def test_the_card_gives_the_date_a_linked_question_really_comes_back(bank, monkeypatch):
    entry = answer(bank, mastery_path_id="path", knowledge_point_id="kp", source="mastery_path")
    objective = time.time() + 9 * DAY
    monkeypatch.setattr(
        "deeptutor.services.practice.storage.objective_due_from_store",
        lambda store=None: lambda keys: {key: objective for key in keys},
    )
    shown = asyncio.run(api.list_entries(**listing_defaults())).items[0]
    assert shown.practice["due_at"] == objective
    assert asyncio.run(api.get_entry(entry["id"])).practice["due_at"] == objective


class TestAnExplanationInALesson:
    PROMPT = "请用自己的话解释胆固醇如何调节细胞膜的流动性，并说明高温和低温下的不同作用。"
    SAID = "高温时胆固醇限制磷脂运动，低温时它防止磷脂紧密堆积"

    @pytest.fixture
    def lesson(self, bank, tmp_path, monkeypatch):
        root = tmp_path / "learning"
        monkeypatch.setattr(LearningStore, "__init__", lambda self, *a, **k: setattr(self, "_root", root))
        root.mkdir(exist_ok=True)
        LearningService(LearningStore()).replace_modules_for_path(
            "path",
            [LearningModule(id="m", name="膜", order=0, knowledge_points=[
                KnowledgePoint(id="k", name="胆固醇的双向调节", type=KnowledgeType.CONCEPT, module_id="m"),
                KnowledgePoint(id="k2", name="膜蛋白", type=KnowledgeType.CONCEPT, module_id="m")])],
            identity_mode="explicit",
        )
        LearningStore().mutate(
            "path", lambda tx: (setattr(tx.progress, "diagnostic_state", "done"), tx.touch())
        )

    def ask(self):
        result = asyncio.run(mastery.MasteryExplainTool().execute(
            _mastery_path_id="path", _mastery_session_mode="study", _session_id="s1", _turn_id="t1",
            knowledge_point_id="k", prompt=self.PROMPT,
        ))
        assert result.success, result.content

    def judge(self, attachments=(), **verdict):
        result = asyncio.run(self.assess(attachments, **verdict))
        assert result.success, result.content
        return saved(self.store, "qual:k")

    def assess(self, attachments=(), **verdict):
        """The turn of the learner's answer, with what the real turn hands the tool."""
        context = UnifiedContext(
            session_id="s1", user_message=self.SAID, attachments=list(attachments),
            metadata={"turn_id": "t2", "learner_message": self.SAID, "mastery_path_id": "path",
                      "mastery_session_mode": "study", "mastery_mode": True},
        )
        filled = MasteryLoopCapability().augment_kwargs(
            "mastery_assess",
            {"knowledge_point_id": "k", "_session_id": "s1", "_turn_id": "t2", **verdict},
            context,
        )
        return mastery.MasteryAssessTool().execute(**filled)

    def test_it_is_saved_as_question_answer_reference_and_comment(self, bank, lesson):
        self.store = bank
        self.ask()
        entry = self.judge(
            passed=True, feedback="两种温度都说清了。", correct_answer="胆固醇双向缓冲膜的流动性。",
            error_pattern="别漏掉相变温度",
        )
        assert entry["question"] == self.PROMPT
        assert entry["user_answer"] == self.SAID
        assert entry["correct_answer"] == "胆固醇双向缓冲膜的流动性。"
        assert entry["explanation"].startswith("两种温度都说清了。")
        assert "别漏掉相变温度" in entry["explanation"]

    def test_a_bank_that_is_busy_for_long_gets_it_too(self, bank, lesson, monkeypatch):
        """Others are saving, or a virus scanner holds the file: the tutor goes on, and nothing is lost."""
        monkeypatch.setattr(mastery, "_QUESTION_BANK_SECONDS", 0.01)

        async def lesson_goes_on():
            free = asyncio.Event()

            async def when_free(record):
                await free.wait()
                return await record_assessment(record)

            monkeypatch.setattr("deeptutor.learning.assessment.record_assessment", when_free)
            assert (await self.assess(passed=True)).success
            free.set()
            await asyncio.gather(*mastery._question_bank_saves)

        asyncio.run(lesson_goes_on())
        assert saved(bank, "qual:k")["user_answer"] == self.SAID

    def test_without_a_card_the_question_says_what_to_explain(self, bank, lesson):
        self.store = bank
        assert self.judge(passed=True)["question"] == "用自己的话说明：胆固醇的双向调节"

    def test_a_photographed_answer_is_kept_and_stays_in_the_conversation(self, bank, lesson):
        self.store = bank
        photo = Attachment(type="image", url="/api/attachments/s1/a1/p.png", filename="p.png",
                           mime_type="image/png", id="a1")
        images = self.judge([photo], passed=True)["user_answer_images"]
        # No id: deleting the saved question deletes only what it owns.
        assert images == [{"url": photo.url, "filename": "p.png", "mime_type": "image/png"}]

    def test_an_older_one_no_longer_passes_the_comment_off_as_the_answer(self, bank):
        answer(bank, "qual:k", user_answer="说清了构象。", right=True, question="蛋白质构象",
               question_type="written", options={}, correct_answer="", source="mastery_path",
               assessment_type="qualitative", section_title="蛋白质构象")
        entry = saved(bank, "qual:k")
        assert entry["question"] == "用自己的话说明：蛋白质构象"
        assert (entry["user_answer"], entry["explanation"]) == ("", "说清了构象。")
        with sqlite3.connect(bank.db_path) as conn:  # Read differently, not rewritten.
            assert conn.execute("SELECT question, user_answer FROM notebook_entries").fetchone() == (
                "蛋白质构象", "说清了构象。")
