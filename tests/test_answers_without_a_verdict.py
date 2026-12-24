"""An answer that nobody has judged is not a mistake.

The quiz compared a written answer letter by letter with the model answer and
stored it as wrong. Every place that reads the stored answers has to keep
"wrong" and "not judged yet" apart.
"""
import asyncio

import pytest

from deeptutor.agents.question.agents.followup_agent import FollowupAgent
from deeptutor.agents.question.history import load_session_quiz_history
from deeptutor.agents.question.pipeline import QuestionPipeline
from deeptutor.api.routers import sessions as api
from deeptutor.book.inputs import _format_quiz_entry
from deeptutor.core.assessment import result_of
from deeptutor.services.memory.snapshot import adapters
from deeptutor.services.session import _turn_runtime_shared as shared
from deeptutor.services.session import sqlite_store
from deeptutor.tools.question_bank import run_question_bank

ANSWERS = [
    ("q_1", "酶的本质是什么？", "correct"),
    ("q_2", "底物是什么？", "incorrect"),
    ("q_3", "说明诱导契合。", "ungraded"),
    ("q_4", "比较两种抑制。", "partial"),
]


@pytest.fixture
def bank(tmp_path, monkeypatch):
    store = sqlite_store.SQLiteSessionStore(tmp_path / "chat.db")
    monkeypatch.setattr(sqlite_store, "get_sqlite_session_store", lambda: store)
    monkeypatch.setattr(api, "get_sqlite_session_store", lambda: store)
    monkeypatch.setattr(adapters, "_iter_chat_dbs", lambda: [("", tmp_path / "chat.db")])

    async def fill():
        session = await store.create_session("测验")
        await store.begin_turn(session["id"], "deep_question", turn_id="t1")
        payload = api.QuizResultsRequest(
            turn_id="t1",
            answers=[
                {"question_id": key, "question": text, "question_type": "written",
                 "user_answer": "我的回答", "correct_answer": "参考答案",
                 # The page can only say "not right" for the last three.
                 "is_correct": result == "correct", "result": result}
                for key, text, result in ANSWERS
            ],
        )
        return session["id"], await api.record_quiz_results(session["id"], payload)

    session_id, reply = asyncio.run(fill())
    return store, session_id, reply


def entries(store, **query):
    return asyncio.run(store.list_notebook_entries(limit=50, **query))["items"]


def test_the_verdict_reaches_the_question_bank(bank):
    store, _, reply = bank
    assert reply["notebook_count"] == 4
    assert {row["question_id"]: row["result"] for row in entries(store)} == {
        key: result for key, _, result in ANSWERS
    }
    assert {row["question_id"] for row in entries(store, is_correct=False)} == {"q_2", "q_4"}


def test_the_note_in_the_conversation_scores_only_judged_answers(bank):
    lines = bank[2]["content"].splitlines()
    assert "(Correct)" in lines[1]
    assert "(Incorrect, correct: 参考答案)" in lines[2]
    assert "(Not judged yet, reference answer: 参考答案)" in lines[3]
    assert "(Partly correct, correct: 参考答案)" in lines[4]
    assert "Score: 1/3 (33%)" in lines
    assert "Not judged yet: 1" in lines[-1]


def test_nothing_judged_gives_no_score():
    item = api.QuizResultItem(question="说明诱导契合。", result="ungraded", is_correct=False)
    assert "Score" not in api._format_quiz_results_message([item])


def test_a_page_without_results_works_as_before():
    right = api.QuizResultItem(question="a", is_correct=True, correct_answer="x")
    wrong = api.QuizResultItem(question="b", is_correct=False, correct_answer="y")
    odd = api.QuizResultItem(question="c", is_correct=False, result="maybe")
    text = api._format_quiz_results_message([right, wrong, odd])
    assert "Answered: (blank) (Correct)" in text
    assert "(Incorrect, correct: y)" in text
    assert text.endswith("Score: 1/3 (33%)")


def test_the_result_wins_over_the_yes_or_no():
    assert api.QuizResultItem(question="a", is_correct=True, result="partial").is_correct is False
    assert api.QuizResultItem(question="a", is_correct=False, result="correct").is_correct is True


def test_the_next_quiz_does_not_plan_around_a_mistake_that_was_none(bank):
    history = asyncio.run(load_session_quiz_history(bank[1]))
    assert [(row.question, row.is_correct) for row in history] == [
        ("酶的本质是什么？", True), ("底物是什么？", False),
        ("说明诱导契合。", None), ("比较两种抑制。", False),
    ]
    pipeline = QuestionPipeline.__new__(QuestionPipeline)
    pipeline.language = "zh"
    lines = pipeline._render_quiz_history(history).splitlines()
    assert ["做对", "做错", "未知", "部分做对"] == [line.split("[")[1].split("]")[0] for line in lines]


def test_what_the_tutor_is_told_about_the_answer(bank):
    rows = {row["question_id"]: row for row in entries(bank[0])}
    assert "not judged yet" in shared._format_question_bank_entry(rows["q_3"])
    assert "incorrect" not in shared._format_question_bank_entry(rows["q_3"])
    assert "partly correct" in shared._format_question_bank_entry(rows["q_4"])
    for context, words in [
        ({"question": "q", "is_correct": False, "result": "ungraded"}, "unknown"),
        ({"question": "q", "is_correct": None}, "unknown"),
        ({"question": "q", "is_correct": False}, "incorrect"),
        ({"question": "q", "is_correct": False, "result": "partial"}, "partly correct"),
        ({"question": "q", "is_correct": True}, "correct"),
    ]:
        followup = shared._format_followup_question_context(context, "zh")
        assert any(line.endswith(f": {words}") for line in followup.splitlines()), (words, followup)
        assert f": {words}" in FollowupAgent._render_question_context(context)


def test_the_followup_chat_keeps_the_verdict():
    raw = {"question_id": "q_3", "question": "说明诱导契合。", "is_correct": False, "result": "ungraded"}
    context = shared._extract_followup_question_context({"followup_question_context": raw})
    assert result_of(context) == "ungraded"


def test_lists_mark_an_unjudged_answer_as_open(bank):
    text = asyncio.run(run_question_bank(action="list", store=bank[0])).text
    line = next(line for line in text.splitlines() if "诱导契合" in line)
    assert "✗" not in line and "not judged yet" in line
    wrong = asyncio.run(run_question_bank(action="list", filter_mode="wrong", store=bank[0])).text
    assert "诱导契合" not in wrong and "底物是什么" in wrong
    row = next(row for row in entries(bank[0]) if row["question_id"] == "q_3")
    assert _format_quiz_entry(row).startswith("- [? (not judged yet)]")


def test_memory_does_not_remember_it_as_a_mistake(bank):
    seen = {row.metadata["question_id"]: row.metadata["is_correct"] for row in adapters.read_quiz_entities()}
    assert seen == {"q_1": True, "q_2": False, "q_3": None, "q_4": False}


def test_memory_reads_a_workspace_that_has_no_results_yet(tmp_path, monkeypatch, bank):
    import sqlite3

    with sqlite3.connect(tmp_path / "chat.db") as conn:
        for trigger, in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            conn.execute(f"DROP TRIGGER {trigger}")
        conn.execute("ALTER TABLE notebook_entries DROP COLUMN result")
    assert len(adapters.read_quiz_entities()) == 4


def test_a_later_judgement_replaces_the_open_one(bank):
    store, session_id, _ = bank
    item = {"question_id": "q_3", "question": "说明诱导契合。", "user_answer": "我的回答",
            "result": "correct", "turn_id": "t1", "is_correct": True}
    asyncio.run(store.upsert_notebook_entries(session_id, [item]))
    row = next(row for row in entries(store) if row["question_id"] == "q_3")
    assert (row["result"], row["is_correct"], row["resolved"]) == ("correct", True, True)


def judged(bank, question_id, result, answer="我的回答"):
    """Send one verdict for a stored question; the row and whether it is a mistake."""
    store, session_id, _ = bank
    item = {"question_id": question_id, "question": "题目", "user_answer": answer,
            "result": result, "turn_id": "t1", "is_correct": result == "correct"}
    asyncio.run(store.upsert_notebook_entries(session_id, [item]))
    row = next(row for row in entries(store) if row["question_id"] == question_id)
    mistakes = {row["question_id"] for row in entries(store, mistakes_only=True)}
    return row, question_id in mistakes


def test_a_first_verdict_is_not_an_improvement(bank):
    row, mistake = judged(bank, "q_3", "correct")
    assert (row["score_trend"], mistake) == ("new", False)


def test_a_corrected_verdict_takes_the_mistake_back(bank):
    """Earlier versions stored every written answer as wrong; "I got it right" repairs it."""
    row, mistake = judged(bank, "q_2", "correct")
    assert (row["score_trend"], mistake) == ("new", False)
    row, mistake = judged(bank, "q_2", "incorrect")
    assert (row["score_trend"], mistake) == ("new", True)
    _, mistake = judged(bank, "q_2", "ungraded")
    assert not mistake


def test_a_photographed_answer_is_the_same_answer_too(bank):
    store, session_id, _ = bank
    item = {"question_id": "q_5", "question": "画出曲线。", "turn_id": "t1", "is_correct": False,
            "user_answer_images": [{"id": "a", "url": "/a.png"}]}
    asyncio.run(store.upsert_notebook_entries(session_id, [item]))
    asyncio.run(store.upsert_notebook_entries(session_id, [{**item, "is_correct": True}]))
    assert "q_5" not in {row["question_id"] for row in entries(store, mistakes_only=True)}


def test_a_better_answer_keeps_the_mistake_on_record(bank):
    row, mistake = judged(bank, "q_2", "correct", answer="酶作用的物质")
    assert (row["score_trend"], mistake) == ("improved", True)
    row, _ = judged(bank, "q_2", "incorrect", answer="不知道")
    assert row["score_trend"] == "declined"


def test_a_mistake_already_practised_stays_on_record(bank):
    store, _, _ = bank
    row = next(row for row in entries(store) if row["question_id"] == "q_2")
    with store._connect() as conn:
        conn.execute("UPDATE practice_review_state SET review_count = 1 WHERE entry_id = ?", (row["id"],))
    assert judged(bank, "q_2", "correct")[1]
