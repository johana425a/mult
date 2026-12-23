"""What a saved answer says: which options it names, and whether it is right.

The practice grade and the marks on a question card use this one reading, so
that a card can never show another choice than the one that was graded
(ADR 0065). Prose and qualitative work uses self-assessment.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import re
import unicodedata

#: Question types where more than one option can be right.
MULTIPLE_CHOICE = frozenset({"multi_choice", "multiple_select"})
_WRITTEN = frozenset({"qualitative", "short_answer", "essay", "free_response"})
_TRUE_FALSE = frozenset({"concept", "true_false"})

# "A,C", "A;C", "A、C", then the same with spaces only.
_LIST_MARKS = re.compile(r"[,;、\uff0c\uff1b\n]+")
_LIST_MARKS_AND_SPACE = re.compile(r"[,;、\uff0c\uff1b\s]+")


def _folded(text: object) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).upper().split())


def true_false(value: object) -> bool | None:
    """True or false in any wording a learner or a question sheet uses."""
    text = str(value or "").strip().casefold()
    if text in {"true", "t", "对", "正确", "是", "√", "✓", "✔", "yes", "y", "1"}:
        return True
    if text in {"false", "f", "错", "错误", "否", "×", "✗", "✘", "x", "no", "n", "0"}:
        return False
    return None


def entry_options(entry: Mapping) -> dict[str, str]:
    """The options of a bank entry, or of its raw row, as ``{key: text}``."""
    options = entry.get("options")
    if not options:
        try:
            options = json.loads(entry.get("options_json") or "{}")
        except (TypeError, ValueError):
            options = {}
    if isinstance(options, list):
        options = {chr(ord("A") + index): text for index, text in enumerate(options[:26])}
    if not isinstance(options, dict):
        return {}
    return {str(key): "" if text is None else str(text) for key, text in options.items()}


def _named_option(options: Mapping[str, str], value: str) -> str:
    """The key of the one option written as *value*: "B", its text, "B. text".

    The exact spelling goes first, because "Aa" and "aa" can be two options.
    """
    text = value.strip()
    if text in options:
        return text
    same = [key for key, body in options.items() if text and body.strip() == text]
    if len(same) == 1:
        return same[0]
    needle = _folded(text)
    letter = needle.strip(" .:()[]\u3002\uff1a\uff08\uff09\u3010\u3011")
    if not letter:
        return ""
    for key in options:
        if _folded(key) == letter:
            return key
    alike = [
        key
        for key, body in options.items()
        if needle
        in {_folded(body), f"{_folded(key)}. {_folded(body)}", f"{_folded(key)}) {_folded(body)}"}
    ]
    return alike[0] if len(alike) == 1 else ""


def option_keys(options: Mapping[str, str], value: object, *, multiple: bool = False) -> list[str]:
    """The options *value* names, in the order of the options.

    Empty when a part of it names no option: a malformed old answer must not
    invent a grade, nor a mark on an option.
    """
    text = str(value or "").strip()
    if not text:
        return []
    readings = [[text], _LIST_MARKS.split(text), _LIST_MARKS_AND_SPACE.split(text)]
    if multiple:
        readings.append(list(text))  # "AC"
    for parts in readings:
        named = [_named_option(options, part) for part in parts if part.strip()]
        if named and all(named):
            return [key for key in options if key in named]
    return []


def _read(entry: Mapping, options: Mapping[str, str], value: object) -> list[str]:
    kind = entry.get("question_type")
    keys = option_keys(options, value, multiple=kind in MULTIPLE_CHOICE)
    if keys or kind not in _TRUE_FALSE:
        return keys
    truth = true_false(value)
    alike = [key for key, text in options.items() if true_false(text) is truth]
    return alike if truth is not None and len(alike) == 1 else []


def right_options(entry: Mapping) -> list[str]:
    """The options that are right, or nothing when the saved key is unreadable."""
    return _read(entry, entry_options(entry), entry.get("correct_answer"))


def _picked(entry: Mapping, options: Mapping[str, str], said: str) -> list[str]:
    keys = _read(entry, options, said)
    if keys or not options or entry.get("question_type") in MULTIPLE_CHOICE:
        return keys
    from deeptutor.learning.pending import resolve_choice_submission

    label = resolve_choice_submission(said, options)
    return [label] if label else []


def picked_options(entry: Mapping) -> list[str]:
    """The options the learner chose, also when they wrote it out ("我选 B")."""
    return _picked(entry, entry_options(entry), str(entry.get("user_answer") or ""))


def explanation_question(name: str) -> str:
    """The question of an explanation whose own wording was not kept."""
    if re.search(r"[\u3400-\u9fff]", name):
        return f"用自己的话说明：{name}"
    return f"Explain in your own words: {name}"


def split_tutor_note(entry: Mapping) -> dict[str, str]:
    """Question, answer and explanation of a graded explanation from before ADR 0065.

    Those rows had only the objective's name as their question, and the tutor's
    comment where the learner's answer belongs.
    """
    question, answer = str(entry.get("question") or ""), str(entry.get("user_answer") or "")
    explanation = str(entry.get("explanation") or "")
    if (
        entry.get("source") == "mastery_path"
        and entry.get("assessment_type") == "qualitative"
        and question
        and question == entry.get("section_title")
    ):
        return {
            "question": explanation_question(question),
            "user_answer": "",
            "explanation": explanation or answer,
        }
    return {"question": question, "user_answer": answer, "explanation": explanation}


def check_answer(entry: Mapping, answer: str) -> bool | None:
    """Right, wrong, or ``None`` when only the learner can compare."""
    kind = entry.get("question_type", "")
    options = entry_options(entry)
    if kind in _TRUE_FALSE and not options:
        expected_bool = true_false(entry.get("correct_answer"))
        if expected_bool is None:
            return None
        return true_false(answer) is expected_bool
    if not options or kind in _WRITTEN:
        return None
    expected = right_options(entry)
    if not expected:
        return None  # A malformed legacy answer key must never invent a grade.
    return _picked(entry, options, answer) == expected


__all__ = [
    "MULTIPLE_CHOICE",
    "check_answer",
    "entry_options",
    "explanation_question",
    "option_keys",
    "picked_options",
    "right_options",
    "split_tutor_note",
    "true_false",
]
