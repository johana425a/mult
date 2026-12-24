"""How a mastery question is put in front of the learner.

A mastery question is not a clarifying question. It is a graded artefact: it
has an objective it is testing, a stable id the gate is keyed on, an expected
answer held server-side, a difficulty, and a place in a run of attempts on the
same objective. ``ask_user`` — the generic "I am blocked, decide this for me"
card — carries none of that, so posing a mastery question through it meant
translating the question into a shape that could not hold it, and asking the
model to keep the two in sync by hand.

The tutor now poses the question in one call and this module owns the shape it
travels in, which is the point: the card the learner sees is derived from the
persisted question rather than re-stated alongside it, so the two cannot drift.

That shape is this course's own, on its own event key
(:data:`QUESTION_CARD_KEY`). It used to *also* satisfy the ``ask_user``
structural contract, because the pause/resume machinery and the answer
substitution were written against it — but a posed question no longer pauses
its turn (the answer arrives as the next message, on ``mastery_answer``), so
nothing on the answer path reads that contract any more. What was left was a
card riding a channel meant for something else, marked with a ``kind`` every
reader had to branch on — and the one reader that forgot to branch left every
composer convinced the learner owed a same-turn reply. Cards posed before this
change still carry the old shape, so the surfaces that read them keep a path
for it.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from deeptutor.learning.models import LearningProgress, PendingQuestion
from deeptutor.learning.pending import public_pending_question, resolve_choice_submission

_GLOBAL_OCR_CONFUSIONS = {
    "鞣能同多糖": "糖胺聚糖",
    "糖胺同多糖": "糖胺聚糖",
    "糖鞍聚糖": "糖胺聚糖",
}


def _edit_distance_one(a: str, b: str) -> bool:
    if a == b:
        return False
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long = (a, b) if len(a) < len(b) else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def glossary_warnings(workspace_root: str | Path, texts: list[str]) -> tuple[list[dict[str, str]], str]:
    """Return suspected OCR terms for the learner to confirm."""
    root = Path(workspace_root)
    scope = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    terms: list[dict[str, Any]] = []
    paths = [root / ".deeptutor" / "glossary.json"]
    try:
        from deeptutor.services.path_service import get_path_service
        paths.append(get_path_service().user_data_dir / "glossary" / f"{scope}.json")
    except Exception:
        pass
    for path in paths:
        try:
            if path.is_file():
                value = json.loads(path.read_text("utf-8"))
                terms.extend(value.get("terms") or [] if isinstance(value, dict) else [])
        except (OSError, ValueError, TypeError):
            continue
    warnings: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in texts:
        text = str(raw or "")
        for wrong, right in _GLOBAL_OCR_CONFUSIONS.items():
            if wrong in text and wrong not in seen:
                seen.add(wrong)
                warnings.append({"term": wrong, "canonical": right, "reason": "known OCR confusion"})
        for entry in terms:
            if not isinstance(entry, dict):
                continue
            canonical = str(entry.get("canonical") or "").strip()
            if not canonical:
                continue
            variants = [str(v) for v in (entry.get("variants") or []) if str(v).strip()]
            ignored = {str(v) for v in (entry.get("ignored") or [])}
            for variant in variants:
                if variant in text and variant not in seen and variant not in ignored:
                    seen.add(variant)
                    warnings.append({"term": variant, "canonical": canonical, "reason": "accepted variant"})
            if canonical in text or len(canonical) < 3:
                continue
            for needle in {part for part in re.findall(r"[\u4e00-\u9fff]{3,}", text) if part != canonical}:
                if needle in seen or needle in ignored:
                    continue
                if _edit_distance_one(needle, canonical):
                    seen.add(needle)
                    warnings.append({"term": needle, "canonical": canonical, "reason": "near canonical term"})
    return warnings, scope


#: Tool-metadata key the posed card travels under. Also the discriminator on
#: the older ``ask_user``-shaped payload, for cards posed before the card got
#: its own channel.
QUESTION_CARD_KEY = "mastery_question"

#: Metadata key the graded result travels under, so the card that asked the
#: question can show the verdict instead of leaving it to prose scrollback.
GRADE_META_KEY = "mastery_grade"


def attempt_number(progress: LearningProgress, knowledge_point_id: str) -> int:
    """Which attempt on this objective the next answer will be (1-based).

    Counted from the durable attempt log rather than tracked separately: a
    question posed twice because a turn was interrupted must not inflate it.
    """
    kp_id = str(knowledge_point_id or "")
    if not kp_id:
        return 1
    return sum(1 for attempt in progress.quiz_attempts if attempt.knowledge_point_id == kp_id) + 1


def build_question_card(
    pending: PendingQuestion,
    *,
    objective_name: str = "",
    attempt: int = 1,
    lead_in: str = "",
    teaching_text: str = "",
    source_footer: str = "",
    glossary_warnings: list[dict[str, str]] | None = None,
    glossary_scope: str = "",
) -> dict[str, Any]:
    """The pause payload for one posed mastery question.

    Never carries ``expected_answer`` or ``explanation``: both are withheld
    until the answer is committed, and this payload is rendered to the learner.
    """
    public = public_pending_question(pending)
    from deeptutor.learning.visual_practice import public_visual

    payload = {
        "question_id": public.question_id,
        "prompt": public.prompt,
        "question_type": public.question_type,
        "objective": {
            "id": pending.knowledge_point_id,
            "name": str(objective_name or ""),
        },
        "difficulty": str(pending.difficulty or ""),
        "attempt": max(1, int(attempt)),
        "lead_in": str(lead_in or ""),
        "lead_in_version": 1,
        "teaching_text": str(teaching_text or ""),
        "teaching_after": bool(teaching_text and pending.teaching_after),
        "source_footer": str(source_footer or ""),
        "glossary_warnings": list(glossary_warnings or []),
        "glossary_scope": str(glossary_scope or ""),
        "options": [{"label": option.label, "body": option.body} for option in public.options],
        # Every mastery question takes a typed answer: a learner who can only
        # tap a letter cannot say "I don't know" or show their work.
        "allow_free_text": True,
    }
    if pending.visual_context:
        payload["visual"] = public_visual(pending.visual_context)
    return payload


def graded_question_card(question: PendingQuestion) -> dict[str, Any]:
    """Public question for a verdict that may be shown in a different chat."""
    return build_question_card(
        question,
        lead_in=question.lead_in,
        teaching_text=question.teaching_text,
        source_footer=question.source_footer,
    )


def build_grade_result(
    *,
    question_id: str,
    is_correct: bool,
    learner_answer: str,
    correct_label: str,
    choice_options: dict[str, str],
    explanation: str,
    result: str = "",
    note: str = "",
    independent: bool | None = None,
) -> dict[str, Any]:
    """What the answered card shows once the gate has ruled on it.

    Safe to send now and only now: the expected answer and the explanation are
    the answer key, withheld while the question is open and released the moment
    it is graded — which is exactly when they are worth reading.
    """
    label = str(correct_label or "").strip()
    said = str(learner_answer or "")
    payload = {
        "question_id": str(question_id or ""),
        "is_correct": bool(is_correct),
        # The card marks the pick by its label; "我选A" would mark none.
        "learner_answer": resolve_choice_submission(said, choice_options) or said,
        "correct_label": label,
        "correct_body": str(choice_options.get(label) or "") if label else "",
        "explanation": str(explanation or ""),
    }
    if result:
        payload["result"] = result
    if note:
        payload["note"] = note
    if independent is not None:
        payload["independent"] = independent
    return payload


__all__ = [
    "GRADE_META_KEY",
    "QUESTION_CARD_KEY",
    "attempt_number",
    "build_grade_result",
    "build_question_card",
]
