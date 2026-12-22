"""Classroom quiz answers as learning evidence (ADR 0021).

An answer graded in an OpenMAIC classroom becomes one immutable attempt in
the shared record (ADR 0019): it lands in the Question Notebook, a wrong or
partly right answer gets a review card, and when the lesson was made for a
Mastery objective the answer is evidence for that objective.

Grading stays where it happened: choice questions by the answer key, short
answers by the classroom grader against the question's scoring points. This
module only maps that result onto the record. ``earned / points`` is the
evidence quality.
"""

from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from deeptutor.learning.assessment import (
    AssessmentOutcome,
    AssessmentRecord,
    record_assessment,
)

# A short answer earning this share of its points counts as correct, the same
# line the classroom grader uses to mark it correct.
CORRECT_SHARE = 0.8
_QUESTION_TYPES = {"single": "single_choice", "multiple": "multi_choice", "short_answer": "short_answer"}


class ClassroomAnswer(BaseModel):
    """One graded classroom question, as the classroom reported it."""

    model_config = ConfigDict(extra="ignore")

    classroom_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    scene_id: str = Field(min_length=1, max_length=100)
    attempt_id: str = Field(min_length=1, max_length=200)
    question_id: str = Field(min_length=1, max_length=100)
    question_type: Literal["single", "multiple", "short_answer"]
    question: str = Field(min_length=1, max_length=12000)
    options: dict[str, str] = Field(default_factory=dict)
    correct_answer: str = Field(default="", max_length=2000)
    analysis: str = Field(default="", max_length=12000)
    user_answer: str = Field(default="", max_length=30000)
    earned: float = Field(ge=0)
    points: float = Field(gt=0)
    comment: str = Field(default="", max_length=4000)
    answered_at: float | None = None
    lesson_title: str = Field(default="", max_length=200)
    scene_title: str = Field(default="", max_length=200)
    final_check: bool = False
    mastery_path_id: str = Field(default="", max_length=200)
    objective_id: str = Field(default="", max_length=200)

    @field_validator("options", mode="before")
    @classmethod
    def _options(cls, value: object) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {str(key)[:20]: str(body)[:2000] for key, body in list(value.items())[:12]}


def grade(answer: ClassroomAnswer) -> tuple[str, float]:
    """(result, quality) for one graded answer."""
    share = max(0.0, min(1.0, answer.earned / answer.points))
    if answer.question_type != "short_answer":
        return ("correct", 1.0) if share >= 1.0 else ("incorrect", 0.0)
    if share >= CORRECT_SHARE:
        return "correct", share
    if share > 0:
        return "partial", share
    return "incorrect", 0.0


def to_record(answer: ClassroomAnswer, now: float | None = None) -> AssessmentRecord:
    result, quality = grade(answer)
    moment = answer.answered_at or (time.time() if now is None else now)
    explanation = answer.analysis
    if answer.comment:
        explanation = f"{explanation}\n\n{answer.comment}".strip()
    return AssessmentRecord(
        origin_type="external_import",
        origin_ref=f"classroom:{answer.classroom_id}",
        turn_id=answer.scene_id,
        question_id=answer.question_id,
        question=answer.question,
        question_type=_QUESTION_TYPES[answer.question_type],
        options=answer.options,
        user_answer=answer.user_answer,
        correct_answer=answer.correct_answer,
        explanation=explanation,
        result=result,
        quality=quality,
        source="classroom",
        assessment_type="focus_check" if answer.final_check else "quiz",
        material_id=answer.classroom_id,
        material_title=answer.lesson_title,
        section_id=answer.scene_id,
        section_title=answer.scene_title,
        mastery_path_id=answer.mastery_path_id,
        knowledge_point_id=answer.objective_id,
        attempt_id=f"classroom:{answer.attempt_id}:{answer.question_id}",
        created_at=moment,
        updated_at=moment,
    )


async def record_classroom_answers(answers: list[ClassroomAnswer]) -> list[AssessmentOutcome]:
    """Record each answer once. A repeated report returns the saved outcome."""
    return [await record_assessment(to_record(answer)) for answer in answers]


__all__ = ["CORRECT_SHARE", "ClassroomAnswer", "grade", "record_classroom_answers", "to_record"]
