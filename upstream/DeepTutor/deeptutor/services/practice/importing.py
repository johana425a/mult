"""Bounded, non-executing parsers for the learner's CSV, XLSX and JSON files."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
import re
import zipfile

from deeptutor.services.practice.answers import option_keys, true_false

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 500
MAX_CELL = 20000
MAX_COLUMNS = 64
# Column names and question types as `_name` leaves them.
ALIASES = {
    "question": ("question", "stem", "题目", "题干", "问题", "试题"),
    "question_type": ("questiontype", "type", "题型", "题目类型", "类型"),
    "correct_answer": ("correctanswer", "answer", "答案", "正确答案", "参考答案", "标准答案"),
    "explanation": ("explanation", "rationale", "解析", "答案解析", "详解", "解释"),
    "difficulty": ("difficulty", "难度"),
    "tags": ("tags", "category", "标签", "分类", "知识点", "章节"),
    "user_answer": ("useranswer", "response", "我的答案", "作答", "我的作答", "你的答案"),
    "options": ("options", "choices", "选项"),
}
_OPTION_COLUMN = re.compile(r"(?:选项|option|choice)?([a-j])(?:选项|项)?")
_TYPE_NAMES = {
    "single_choice": ("singlechoice", "multiplechoice", "mcq", "单选", "单项选择"),
    "multi_choice": ("multichoice", "multipleselect", "多选", "多项选择", "不定项选择", "不定项"),
    "true_false": ("truefalse", "trueorfalse", "判断", "判断对错", "判断正误", "是非", "正误"),
    "fill_blank": ("fillblank", "fillinblank", "fillintheblank", "填空"),
    "short_answer": ("shortanswer", "essay", "freeresponse", "简答"),
    "coding": ("coding", "code", "编程", "代码"),
}
TYPES = {name: kind for kind, names in _TYPE_NAMES.items() for name in names}


# "A. …", "（B）…", "C、…": an option written in running text.
_OPTION_MARK = re.compile(
    r"(?:^|(?<=[\s;,\uff0c\uff1b\u3002)\uff09]))[(\uff08]?([A-J])[)\uff09.、\uff0e:\uff1a]\s*"
)


def _name(text: object) -> str:
    """A column or a type as it is meant: "选项 A" and "A选项：" are one name."""
    return re.sub(r"[\W_]+", "", str(text)).lower()


def _cell(value: object) -> str:
    text = "" if value is None else str(value).strip()
    if len(text) > MAX_CELL:
        raise ValueError("A cell exceeds 20,000 characters")
    return text


def _names_columns(row: list) -> bool:
    names = {_name(value) for value in row}
    return all(names & set(ALIASES[field]) for field in ("question", "correct_answer"))


def parse_rows(data: bytes, filename: str) -> list[tuple[int, dict]]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Choose a non-empty file up to 5 MB")
    suffix = Path(filename).suffix.lower()
    if suffix == ".json":
        rows = json.loads(data.decode("utf-8-sig"))
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("JSON must contain an array of question objects")
        if len(rows) > MAX_ROWS:
            raise ValueError("Import at most 500 questions at a time")
        return list(enumerate(rows, 1))
    if suffix in {".csv", ".tsv"}:
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = data.decode("gb18030")
        try:
            dialect = csv.Sniffer().sniff(content[:8192], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel_tab if suffix == ".tsv" else csv.excel
        rows = []
        try:
            for row in csv.reader(io.StringIO(content, newline=""), dialect):
                if len(row) > MAX_COLUMNS:
                    raise ValueError("Import at most 64 columns at a time")
                rows.append(row)
                if len(rows) > MAX_ROWS + 1:
                    raise ValueError("Import at most 500 questions at a time")
        except csv.Error as exc:
            raise ValueError("Invalid CSV data or a cell exceeds the supported size") from exc
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 30 * 1024 * 1024:
                raise ValueError("The expanded workbook exceeds 30 MB")
            if len(archive.infolist()) > 2000:
                raise ValueError("The workbook contains too many parts")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book.active
            if sheet is None:
                raise ValueError("The workbook has no active worksheet")
            if (sheet.max_column or 0) > MAX_COLUMNS:
                raise ValueError("Import at most 64 columns at a time")
            rows = []
            for cells in sheet.iter_rows():
                if len(cells) > MAX_COLUMNS:
                    raise ValueError("Import at most 64 columns at a time")
                if any(cell.data_type == "f" for cell in cells):
                    raise ValueError("Replace spreadsheet formulas with values before importing")
                rows.append([cell.value for cell in cells])
                if len(rows) > MAX_ROWS + 1:
                    raise ValueError("Import at most 500 questions at a time")
        finally:
            book.close()
    else:
        raise ValueError("Supported formats: .xlsx, .csv, .tsv and .json")
    if not any(_cell(value) for row in rows for value in row):
        raise ValueError("The file is empty")
    # A sheet often starts with its title, and names the columns below that.
    first = next((index for index, row in enumerate(rows[:5]) if _names_columns(row)), None)
    if first is None:
        raise ValueError("The first row must name the columns, at least the question and the answer")
    headers = [_cell(value).lower() for value in rows[first]]
    nonempty = [header for header in headers if header]
    if len(nonempty) != len(set(nonempty)):
        raise ValueError("Column names must be unique")
    if len(rows) > MAX_ROWS + 1:
        raise ValueError("Import at most 500 questions at a time")
    return [
        (n, dict(zip(headers, row, strict=False)))
        for n, row in enumerate(rows[first + 1 :], first + 2)
        if any(_cell(value) for value in row)
    ]


def _listed_options(text: str) -> tuple[str, dict[str, str]]:
    """What stands before the first option, and the options, of one piece of text."""
    before, *parts = _OPTION_MARK.split(text)
    options = {
        letter: body.strip(" \t\r\n;,\uff0c\uff1b") for letter, body in zip(parts[::2], parts[1::2], strict=True)
    }
    in_order = "".join(parts[::2]) == "ABCDEFGHIJ"[: len(options)]
    if len(options) < 2 or not in_order or not all(options.values()):
        return text, {}
    return before.strip(), options


def _options_cell(value: object) -> object:
    """Options that share one cell: JSON, "A. … B. …", or one on each line."""
    text = _cell(value)
    if not isinstance(value, str) or not text:
        return value or {}
    if text[0] in "{[":
        try:
            return json.loads(text)
        except ValueError:
            pass
    lines = [line.strip() for line in re.split(r"[\n|]", text) if line.strip()]
    options = _listed_options(text)[1] or (lines if len(lines) > 1 else {})
    if not options:
        raise ValueError("The options could not be read. Give each one its own column: A, B, C")
    return options


def _truth(options: dict, value: str) -> bool | None:
    """True or false, also by way of an option: "A" where A reads 对."""
    named = option_keys(options, value)
    return true_false(options[named[0]] if len(named) == 1 else value)


def normalize_question(raw: dict) -> dict:
    row: dict = {}
    for key, value in raw.items():
        if not _cell(row.get(_name(key))):
            row[_name(key)] = value
    fields = {
        key: next((row[name] for name in names if _cell(row.get(name))), "")
        for key, names in ALIASES.items()
    }
    question, answer = _cell(fields["question"]), _cell(fields["correct_answer"])
    if not question or not answer:
        raise ValueError("Question and correct answer are required")
    options = _options_cell(fields["options"])
    if isinstance(options, list):
        options = {chr(65 + i): value for i, value in enumerate(options)}
    if not isinstance(options, dict) or len(options) > 10:
        raise ValueError("Options must contain at most 10 named choices")
    options = {
        str(key).strip().upper(): _cell(value) for key, value in options.items() if _cell(value)
    }
    for column, value in row.items():
        named = _OPTION_COLUMN.fullmatch(column)
        if named and _cell(value):
            options[named[1].upper()] = _cell(value)
    user_answer = _cell(fields["user_answer"])
    stated = re.sub("题$", "", _name(_cell(fields["question_type"])))
    kind = TYPES.get(stated, "")
    if not options and (kind in {"single_choice", "multi_choice"} or stated == "选择"):
        question, options = _listed_options(question)
    if kind == "true_false":
        truth, said = _truth(options, answer), _truth(options, user_answer)
        if truth is None:
            raise ValueError("A true/false answer must be true or false")
        options = {"T": "True", "F": "False"}
        answer = "T" if truth else "F"
        user_answer = user_answer if said is None else "T" if said else "F"
    elif options and kind in {"", "single_choice", "multi_choice"}:
        keys = option_keys(options, answer, multiple=True)
        # Papers write 选择题 over both kinds; the answer says which it is.
        kind = kind or ("multi_choice" if len(keys) > 1 else "single_choice")
        if not keys or (kind == "single_choice" and len(keys) > 1):
            raise ValueError("The answer must name existing option keys (multi-choice: A,C)")
        answer = ",".join(keys)
        said_keys = option_keys(options, user_answer, multiple=kind == "multi_choice")
        user_answer = ",".join(said_keys) or user_answer
    if len(options) < 2 and (kind in {"single_choice", "multi_choice"} or stated == "选择"):
        raise ValueError("Choice questions need at least two options")
    # 名词解释, 论述题 and other names of a paper are answered in words.
    kind = kind or "short_answer"
    tags_value = fields["tags"]
    tags = tags_value if isinstance(tags_value, list) else re.split(r"[,;、\uff0c\uff1b\n]", _cell(tags_value))
    tags = list(dict.fromkeys(_cell(tag) for tag in tags if _cell(tag)))
    if len(tags) > 20 or any(len(tag) > 100 for tag in tags):
        raise ValueError("Use at most 20 tags, each up to 100 characters")
    result = dict(
        question=question,
        question_type=kind,
        options=options,
        correct_answer=answer,
        explanation=_cell(fields["explanation"]),
        difficulty=_cell(fields["difficulty"]),
        user_answer=user_answer,
        tags=tags,
    )
    identity = {
        key: result[key] for key in ("question", "question_type", "options", "correct_answer")
    }
    result["question_id"] = (
        "import:"
        + hashlib.sha256(
            json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
    )
    return result


def preview(data: bytes, filename: str) -> dict:
    questions, errors = [], []
    for number, row in parse_rows(data, filename):
        try:
            questions.append(normalize_question(row))
        except (ValueError, TypeError) as exc:
            errors.append({"row": number, "message": str(exc)})
    if not questions and not errors:
        raise ValueError("The file contains no questions")
    return {"questions": questions, "errors": errors}
