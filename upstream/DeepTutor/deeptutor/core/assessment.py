"""Assessment values shared by producers, persistence, and the HTTP API."""

from collections.abc import Mapping
from typing import Any, Literal, cast, get_args

AssessmentSource = Literal[
    "deep_question",
    "mastery_path",
    "immersive_reading",
    "book",
    "partner_chat",
    "import",
    "practice_review",
    "classroom",
]
QuestionOriginType = Literal["conversation", "external_import", "document_analysis"]
AssessmentType = Literal["quiz", "focus_check", "qualitative", "review"]
AssessmentResult = Literal["correct", "incorrect", "partial", "ungraded", "voided"]

ASSESSMENT_SOURCES = frozenset(get_args(AssessmentSource))
QUESTION_ORIGIN_TYPES = frozenset(get_args(QuestionOriginType))
ASSESSMENT_TYPES = frozenset(get_args(AssessmentType))
ASSESSMENT_RESULTS = frozenset(get_args(AssessmentResult))


def result_of(entry: Mapping[str, Any]) -> AssessmentResult:
    """How an answered question was judged; "ungraded" while nobody has judged it.

    ``is_correct`` is false for a wrong answer and for one that is still waiting
    for a judgement, so it only decides for entries that have no ``result``.
    """
    stored = str(entry.get("result") or "").strip()
    if stored in ASSESSMENT_RESULTS:
        return cast(AssessmentResult, stored)
    known = entry.get("is_correct")
    return "ungraded" if known is None else "correct" if known else "incorrect"


#: For lists of answers that a model reads.
RESULT_MARKS: dict[str, str] = {
    "correct": "✓",
    "incorrect": "✗",
    "partial": "◐ (partly correct)",
    "ungraded": "? (not judged yet)",
    "voided": "– (withdrawn)",
}
