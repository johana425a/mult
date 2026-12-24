"""Recover what a card said from persisted assistant rows.

Card replies resume the same backend turn, so they are stored in the assistant
message's event trace rather than as standalone user messages. Rehydrate them
into future model context or later turns would forget the answers and could ask
the same questions again.

A question that its turn never got an answer to is kept as well (ADR 0049):
the learner's next message may be that answer, which says nothing without the
question.

A lesson is told on cards as well. The text of such a message is often empty,
so without its cards a later turn would know neither what was taught nor what
was asked (ADR 0072). The same goes for a quiz: "why is it A in question 2?"
says nothing to a model that has not seen the quiz (ADR 0089).
"""

from __future__ import annotations

import json
from typing import Any

from deeptutor.tools.host_permission import is_reserved_question_id

#: Raw-text probe run before parsing a stored trace. An assistant row can hold
#: a thousand streamed content deltas, and only the rare row that paused on
#: a card is worth the JSON parse.
_LESSON_CARD_KEYS = ("mastery_question", "mastery_explain", "mastery_grade")
#: Every question of a quiz comes in an event of its own, with this in it.
_QUIZ_KEY = "qa_pair"
#: Enough to know what "I don't get the explanation" is about.
_EXPLANATION_CHARS = 300
_CARD_MARKERS = ('"ask_user', *(f'"{key}"' for key in (*_LESSON_CARD_KEYS, _QUIZ_KEY)))
#: The same for a trace in ``turn_events``, as a condition on its metadata.
CARD_EVENT_SQL = " OR ".join(
    f"json_extract(metadata_json, '$.{path}') IS NOT NULL"
    for path in (
        "ask_user",
        "ask_user_resolved",
        "tool_metadata.ask_user",
        *(f"tool_metadata.{key}" for key in _LESSON_CARD_KEYS),
        _QUIZ_KEY,
    )
)


def _ask_user_payload(metadata: dict[str, Any]) -> dict[str, Any] | None:
    tool_metadata = metadata.get("tool_metadata")
    payload = (
        tool_metadata.get("ask_user") if isinstance(tool_metadata, dict) else None
    ) or metadata.get("ask_user")
    return payload if isinstance(payload, dict) else None


def _lesson_card(event: dict[str, Any], key: str) -> dict[str, Any] | None:
    metadata = event.get("metadata")
    tool_metadata = metadata.get("tool_metadata") if isinstance(metadata, dict) else None
    card = tool_metadata.get(key) if isinstance(tool_metadata, dict) else None
    return card if isinstance(card, dict) and event.get("type") == "tool_result" else None


def _is_card_event(event: dict[str, Any]) -> bool:
    metadata = event.get("metadata")
    if not isinstance(metadata, dict):
        return False
    if metadata.get("ask_user_resolved") or isinstance(metadata.get(_QUIZ_KEY), dict):
        return True
    if any(_lesson_card(event, key) for key in _LESSON_CARD_KEYS):
        return True
    return event.get("type") == "tool_result" and _ask_user_payload(metadata) is not None


def filter_card_events(events: Any) -> list[dict[str, Any]]:
    """Keep only the cards and their answers of an already-parsed event trace.

    Context building never needs the streamed deltas, so the caller keeps only
    these events instead of holding a full trace per message in memory.
    """
    if not isinstance(events, list):
        return []
    return [event for event in events if isinstance(event, dict) and _is_card_event(event)]


def select_card_events(raw_events: str | None) -> list[dict[str, Any]]:
    """Filter a stored ``events_json`` blob down to its cards."""
    if not raw_events or not any(marker in raw_events for marker in _CARD_MARKERS):
        return []
    try:
        return filter_card_events(json.loads(raw_events))
    except (TypeError, ValueError):
        return []


def extract_ask_user_clarification_blocks(
    message: dict[str, Any],
) -> list[tuple[int, str]]:
    """Return resolved clarifications with their assistant-content boundary.

    ``ask_user`` replies arrive inside one persisted assistant row.  New rows
    record how many user-facing assistant characters existed at each reply so
    later context can preserve ``assistant -> user -> assistant`` chronology.
    Older rows have no boundary and safely fall back to zero: their persisted
    content is normally the post-reply final answer.
    """
    pending_questions: dict[str, str] = {}
    blocks: list[tuple[int, str]] = []
    for event in message.get("events") or []:
        if not isinstance(event, dict):
            continue
        metadata = event.get("metadata") or {}
        if not isinstance(metadata, dict):
            continue
        if event.get("type") == "tool_result":
            ask_user = _ask_user_payload(metadata)
            if ask_user is None:
                continue
            pending_questions = {
                str(question.get("id") or ""): str(question.get("prompt") or "").strip()
                for question in ask_user.get("questions") or []
                if isinstance(question, dict) and str(question.get("prompt") or "").strip()
            }
            continue
        if not metadata.get("ask_user_resolved"):
            continue
        answers = metadata.get("answers") or []
        exchanges: list[tuple[str, str]] = []
        resolved = False
        for answer in answers:
            if not isinstance(answer, dict):
                continue
            question_id = str(answer.get("questionId") or answer.get("question_id") or "")
            answer_text = str(answer.get("text") or "").strip()
            question_text = pending_questions.get(question_id, question_id).strip()
            if question_text and answer_text:
                exchanges.append((question_text, answer_text))
                resolved = True
        if not resolved:
            preview = str(metadata.get("reply_preview") or "").strip()
            if preview:
                question_text = next(iter(pending_questions.values()), "User clarification")
                exchanges.append((question_text, preview))
        if exchanges:
            try:
                content_offset = max(0, int(metadata.get("assistant_content_offset") or 0))
            except (TypeError, ValueError):
                content_offset = 0
            lines = [
                "[Earlier ask_user clarification — treat these answers as user-provided context]"
            ]
            for question, answer in exchanges:
                lines.extend((f"- Question: {question}", f"  User answer: {answer}"))
            blocks.append((content_offset, "\n".join(lines)))
        pending_questions = {}

    return blocks


def open_question(events: Any) -> dict[str, Any] | None:
    """The card that is still waiting at the end of ``events``, if there is one.

    An approval of a command is no such question: it may only be answered while
    the command itself waits (ADR 0017).
    """
    waiting: dict[str, Any] | None = None
    for event in events or []:
        metadata = event.get("metadata") if isinstance(event, dict) else None
        if not isinstance(metadata, dict):
            continue
        if metadata.get("ask_user_resolved"):
            waiting = None
        elif event.get("type") == "tool_result":
            waiting = _ask_user_payload(metadata) or waiting
    questions = [
        question
        for question in (waiting or {}).get("questions") or []
        if isinstance(question, dict) and str(question.get("prompt") or "").strip()
    ]
    if not questions or any(is_reserved_question_id(str(q.get("id") or "")) for q in questions):
        return None
    return waiting


def extract_unanswered_question(message: dict[str, Any]) -> str:
    """Render the question that an assistant message ended with, unanswered."""
    waiting = open_question(message.get("events"))
    if waiting is None:
        return ""
    lines = ["[Asked the learner on a question card, which was closed without an answer]"]
    for question in waiting["questions"]:
        prompt = str(question.get("prompt") or "").strip()
        options = [
            str(option.get("label") or "").strip()
            for option in question.get("options") or []
            if isinstance(option, dict) and str(option.get("label") or "").strip()
        ]
        if prompt:
            lines.append(f"- {prompt}" + (f" ({' / '.join(options)})" if options else ""))
    return "\n".join(lines)


def _said(value: Any) -> str:
    return str(value or "").strip()


def _grade_line(card: dict[str, Any]) -> str:
    # The card is the whole answer of the grading tool; what the learner sees
    # of it is what ``build_grade_result`` made.
    shown = card.get("result")
    grade = shown if isinstance(shown, dict) else card
    verdict = "right" if grade.get("is_correct") else _said(grade.get("result")) or "wrong"
    answer = " ".join(filter(None, map(_said, (grade.get("correct_label"), grade.get("correct_body")))))
    return "\n".join(filter(None, (
        f"[The learner's answer was graded: {verdict}]",
        f"Reference answer: {answer}" if answer else "",
        _said(grade.get("explanation")),
    )))


def _card_lines(card: dict[str, Any]) -> list[str]:
    feedback = card.get("feedback")
    lines = [
        _said(feedback.get("summary")) if isinstance(feedback, dict) else "",
        _said(card.get("teaching_text")),
        _said(card.get("prompt")),
    ]
    for option in card.get("options") or []:
        if isinstance(option, dict):
            lines.append(". ".join(filter(None, map(_said, (option.get("label"), option.get("body"))))))
        else:
            lines.append(_said(option))
    return [line for line in lines if line]


def extract_lesson_cards(message: dict[str, Any]) -> str:
    """The grade, lesson and question that a message showed on its cards.

    Text that the message says itself is not repeated, and neither is a card
    that was posted twice.
    """
    content = str(message.get("content") or "")
    parts: list[str] = []
    for event in message.get("events") or []:
        if not isinstance(event, dict):
            continue
        for key in _LESSON_CARD_KEYS:
            card = _lesson_card(event, key)
            if card is None:
                continue
            if key == "mastery_grade":
                text = _grade_line(card)
            else:
                lines = [line for line in _card_lines(card) if line not in content]
                text = "\n".join(["[Shown to the learner on a card]", *lines]) if lines else ""
            if text and text not in parts:
                parts.append(text)
    return "\n\n".join(parts)


def quiz_questions(events: Any) -> list[dict[str, Any]]:
    """The questions of a quiz in the order of their cards, each as the pipeline wrote it."""
    pairs = (
        event["metadata"].get(_QUIZ_KEY)
        for event in events or []
        if isinstance(event, dict) and isinstance(event.get("metadata"), dict)
    )
    return [pair for pair in pairs if isinstance(pair, dict) and _said(pair.get("question"))]


def extract_quiz(message: dict[str, Any]) -> str:
    """The quiz that a message showed, numbered like its cards."""
    rows = []
    for number, pair in enumerate(quiz_questions(message.get("events")), 1):
        rows.append(f"{number}. {_said(pair['question'])}")
        options = pair.get("options")
        if isinstance(options, dict):
            rows += [f"   {key}. {_said(text)}" for key, text in options.items() if _said(text)]
        if answer := _said(pair.get("correct_answer")):
            rows.append(f"   Reference answer: {answer}")
        if why := " ".join(_said(pair.get("explanation")).split()):
            clipped = f"{why[:_EXPLANATION_CHARS]}…" if len(why) > _EXPLANATION_CHARS else why
            rows.append(f"   Explanation: {clipped}")
    if not rows:
        return ""
    head = "[Quiz shown to the learner on cards, each answer hidden until they have answered]"
    return "\n".join([head, *rows])


__all__ = [
    "CARD_EVENT_SQL",
    "extract_ask_user_clarification_blocks",
    "extract_lesson_cards",
    "extract_quiz",
    "extract_unanswered_question",
    "filter_card_events",
    "open_question",
    "quiz_questions",
    "select_card_events",
]
