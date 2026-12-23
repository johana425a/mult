"""A learner's own question sheet is read as it is usually written (ADR 0065)."""
import asyncio
import csv
import io

from fastapi import UploadFile
from openpyxl import Workbook
import pytest

from deeptutor.api.routers import practice as api
from deeptutor.services.practice.importing import preview
from deeptutor.services.session import sqlite_store


def sheet(*rows):
    file = io.StringIO(newline="")
    csv.writer(file).writerows(rows)
    return file.getvalue()


def read(*rows, encoding="utf-8-sig"):
    return preview(sheet(*rows).encode(encoding), "题.csv")


def one(*rows):
    result = read(*rows)
    assert result["errors"] == []
    return result["questions"][0]


class TestWaysToWriteAQuestion:
    @pytest.mark.parametrize("written", ["A、C", "A,C", "A，C", "AC", "ａ c", "赖氨酸、色氨酸"])
    def test_several_right_options(self, written):
        question = one(
            ["题目", "题型", "选项A", "选项B", "选项C", "答案"],
            ["必需氨基酸？", "多选题", "赖氨酸", "甘氨酸", "色氨酸", written],
        )
        assert (question["question_type"], question["correct_answer"]) == ("multi_choice", "A,C")

    @pytest.mark.parametrize(("answer", "kind"), [("A", "single_choice"), ("AC", "multi_choice")])
    def test_the_answer_tells_which_kind_of_choice_a_paper_means(self, answer, kind):
        question = one(
            ["题干", "题型", "A", "B", "C", "参考答案"], ["题", "选择题", "甲", "乙", "丙", answer]
        )
        assert (question["question_type"], len(question["options"])) == (kind, 3)

    @pytest.mark.parametrize(
        "cell",
        ["A. 甲 B. 乙 C. 丙", "A、甲；B、乙；C、丙", "（A）甲\n（B）乙\n（C）丙", "甲\n乙\n丙",
         '{"A": "甲", "B": "乙", "C": "丙"}'],
    )
    def test_options_in_one_cell(self, cell):
        question = one(["题目", "题型", "选项", "答案"], ["题", "单选题", cell, "B"])
        assert question["options"] == {"A": "甲", "B": "乙", "C": "丙"}

    def test_options_that_cannot_be_told_apart_are_not_guessed(self):
        result = read(["题目", "选项", "答案"], ["题", "甲乙丙", "B"])
        assert result["questions"] == [] and "could not be read" in result["errors"][0]["message"]

    def test_options_inside_the_question(self):
        question = one(
            ["题目", "题型", "答案"], ["下列说法对的是（ ）A. 甲 B. 乙 C. 丙", "单选题", "B"]
        )
        assert (question["question"], question["options"]["B"]) == ("下列说法对的是（ ）", "乙")

    @pytest.mark.parametrize(
        ("written", "key"), [("√", "T"), ("×", "F"), ("是", "T"), ("错误", "F")]
    )
    def test_a_true_or_false_mark(self, written, key):
        question = one(["题目", "题型", "答案"], ["酶都是蛋白质", "是非题", written])
        assert (question["question_type"], question["correct_answer"]) == ("true_false", key)

    def test_a_true_or_false_question_answered_by_its_letter(self):
        question = one(
            ["题目", "题型", "A", "B", "答案"], ["酶都是蛋白质", "判断题", "对", "错", "B"]
        )
        assert question["correct_answer"] == "F"

    @pytest.mark.parametrize("name", ["名词解释", "论述题", "问答题", ""])
    def test_a_question_answered_in_words_under_any_name(self, name):
        question = one(["题目", "题型", "答案"], ["同工酶", name, "催化相同反应的一组酶"])
        assert question["question_type"] == "short_answer"


class TestTheSheet:
    def test_a_title_above_the_columns_and_names_with_marks(self):
        question = one(
            ["2024 年真题"], ["题目 *", "标准答案：", "知识点"], ["同工酶", "一组酶", "酶、代谢"]
        )
        assert (question["question"], question["tags"]) == ("同工酶", ["酶", "代谢"])

    def test_the_encoding_of_older_spreadsheet_programs(self):
        result = read(["题目", "答案"], ["同工酶", "一组酶"], encoding="gb18030")
        assert result["questions"][0]["question"] == "同工酶"

    def test_quotation_marks_that_first_appear_far_down(self):
        rows = [[f"第 {number} 题的题干，写得比较长，占满开头", "甲"] for number in range(1, 400)]
        question = '他说"酶是蛋白质",对吗？\n请说明理由'
        result = read(["题目", "答案"], *rows, [question, '不全对，如"核酶"'])
        assert result["errors"] == [] and len(result["questions"]) == 400
        last = result["questions"][-1]
        assert (last["question"], last["correct_answer"]) == (question, '不全对，如"核酶"')

    def test_an_apostrophe_is_part_of_the_text(self):
        written = (
            "question,answer,explanation\n"
            "What does 'pass' do?,No-op,'pass' does nothing\n"
            "Which keyword skips?,'continue',\"Use 'continue', not 'break'\"\n"
        )
        result = preview(written.encode(), "quiz.csv")
        assert result["errors"] == []
        assert [(q["correct_answer"], q["explanation"]) for q in result["questions"]] == [
            ("No-op", "'pass' does nothing"),
            ("'continue'", "Use 'continue', not 'break'"),
        ]

    @pytest.mark.parametrize(("name", "separator"), [("a.csv", ";"), ("a.csv", "\t"), ("a.tsv", "\t")])
    def test_the_separator_is_still_found(self, name, separator):
        rows = [["题目", "答案"], [f'甲{separator}乙"丙"', "对"], ["丁", "错"]]
        file = io.StringIO(newline="")
        csv.writer(file, delimiter=separator).writerows(rows)
        result = preview(file.getvalue().encode(), name)
        assert [q["question"] for q in result["questions"]] == [f'甲{separator}乙"丙"', "丁"]

    def test_a_sheet_without_column_names_says_so_once(self):
        with pytest.raises(ValueError, match="must name the columns"):
            read(["同工酶", "一组酶"], ["辅酶", "小分子"])

    @pytest.mark.parametrize("language", ["en", "zh"])
    @pytest.mark.parametrize("format", ["csv", "xlsx"])
    def test_the_template_can_be_imported_as_it_is(self, language, format):
        file = asyncio.run(api.import_template(format, language))
        result = preview(file.body, f"template.{format}")
        assert (len(result["questions"]), result["errors"]) == (4, [])


class TestAWorkbook:
    """Papers keep each kind of question on a sheet of its own."""

    CHOICE = [["第八章 酶"], ["题目", "A", "B", "答案"], ["题一", "甲", "乙", "A"], ["题二", "甲", "乙", "乙"]]
    JUDGE = [["题干", "答案"], ["酶的本质都是蛋白质。", "错误"], ["米氏方程适用于别构酶。", "×"]]

    def read(self, sheets, change=lambda book: None):
        book = Workbook()
        book.remove(book.active)
        for name, rows in sheets.items():
            page = book.create_sheet(name)
            for row in rows:
                page.append(row)
        change(book)
        file = io.BytesIO()
        book.save(file)
        return preview(file.getvalue(), "题.xlsx")

    def test_every_sheet_is_read_and_its_name_can_tell_the_kind(self):
        result = self.read({"单选": self.CHOICE, "判断题": self.JUDGE})
        assert result["errors"] == []
        assert [(row["question_type"], row["correct_answer"]) for row in result["questions"]] == [
            ("single_choice", "A"), ("single_choice", "B"), ("true_false", "F"), ("true_false", "F"),
        ]

    def test_the_kind_in_a_row_goes_before_the_name_of_the_sheet(self):
        rows = [["题目", "题型", "答案"], ["同工酶", "名词解释", "一组酶"], ["酶是蛋白质。", "", "对"]]
        kinds = [row["question_type"] for row in self.read({"判断": rows})["questions"]]
        assert kinds == ["short_answer", "true_false"]

    def test_what_is_left_out_is_said_with_its_sheet(self):
        rows = [*self.JUDGE, [None, None], ["没有答案的题", ""]]
        result = self.read({"说明": [["请先填写答案"]], "单选": self.CHOICE, "判断": rows})
        assert len(result["questions"]) == 4
        assert [(error["sheet"], error["row"]) for error in result["errors"]] == [("说明", 1), ("判断", 5)]
        assert "must name the columns" in result["errors"][0]["message"]

    def test_a_single_sheet_needs_no_name(self):
        assert self.read({"Sheet1": [*self.CHOICE, ["题三", "甲", "乙", ""]]})["errors"][0]["sheet"] == ""
        with pytest.raises(ValueError, match="must name the columns"):
            self.read({"Sheet1": [["请先填写答案"]]})

    def test_hidden_sheets_and_formatted_empty_rows_do_not_count(self):
        def change(book):
            book["选项"].sheet_state = "hidden"
            for number in range(5, 700):
                book["单选"].cell(number, 1).number_format = "0.00"
            book["单选"].cell(3, 90).number_format = "0.00"

        result = self.read({"单选": self.CHOICE, "选项": [["甲", "乙"]]}, change)
        assert (len(result["questions"]), result["errors"]) == (2, [])

    def test_five_hundred_questions_over_all_sheets(self):
        rows = [["题目", "答案"], *([f"题 {index}", "略"] for index in range(300))]
        assert len(self.read({"上": rows})["questions"]) == 300
        with pytest.raises(ValueError, match="at most 500 questions"):
            self.read({"上": rows, "下": rows})


@pytest.fixture
def bank(tmp_path, monkeypatch):
    store = sqlite_store.SQLiteSessionStore(tmp_path / "chat.db")
    monkeypatch.setattr(api, "get_sqlite_session_store", lambda: store)
    return store


def bring_in(store, rows, target="bank"):
    file = UploadFile(io.BytesIO(sheet(*rows).encode("utf-8-sig")), filename="题.csv")
    shown = asyncio.run(api.import_preview(file, target, ""))
    counts = asyncio.run(api.import_commit(api.CommitRequest(token=shown["token"])))
    entries = asyncio.run(store.list_notebook_entries(limit=100))["items"]
    return shown, counts, {entry["question"]: entry for entry in entries}


ROWS = [
    ["题目", "题型", "A", "B", "答案", "我的答案"],
    ["一", "单选题", "甲", "乙", "A", "A"],
    ["二", "单选题", "甲", "乙", "A", "乙"],
    ["三", "单选题", "甲", "乙", "A", ""],
    ["四", "简答题", "", "", "略", "我的话"],
    ["五", "单选题", "甲", "乙", "", ""],
]


def test_a_row_that_cannot_be_read_does_not_hold_back_the_others(bank):
    shown, counts, saved = bring_in(bank, ROWS)
    assert [error["row"] for error in shown["errors"]] == [6]
    assert (shown["valid"], counts["created"], len(saved)) == (4, 4, 4)
    # The corrected file can be chosen again: only the new row is added.
    shown, counts, _ = bring_in(bank, [*ROWS[:5], ["五", "单选题", "甲", "乙", "B", ""]])
    assert (shown["errors"], counts["created"], counts["duplicates"]) == ([], 1, 4)


def test_the_learners_own_answers_in_the_sheet_count(bank):
    saved = bring_in(bank, ROWS)[2]
    assert {name: entry["result"] for name, entry in saved.items()} == {
        "一": "correct", "二": "incorrect", "三": "ungraded", "四": "ungraded",
    }
    assert saved["二"]["practice"]["is_mistake"] and saved["二"]["picked_options"] == ["B"]
    assert saved["一"]["is_correct"] and saved["一"]["practice"] is None


def test_a_sheet_of_mistakes_holds_only_mistakes(bank):
    saved = bring_in(bank, ROWS, "mistakes")[2]
    assert {entry["result"] for entry in saved.values()} == {"incorrect"}
    assert all(entry["practice"]["is_mistake"] for entry in saved.values())
