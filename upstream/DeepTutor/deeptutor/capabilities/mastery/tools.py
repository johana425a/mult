"""Mastery Path tools — the seam between the chat-loop tutor and the pure
mastery engine (:mod:`deeptutor.learning`).

These tools are auto-mounted only when a mastery path is active on the
turn (via the chat loop mastery capability). The chat agent loop IS the tutor;
these tools let it read the gate and record outcomes, while the pedagogy —
what to teach, how to question, when to explain — stays the model's job. The
arithmetic (mastery, gate, spaced repetition) stays in the engine.

The active path id is injected server-side by the pipeline as
``_mastery_path_id``; the model never supplies it. Each call constructs a
fresh store + service (matching the REST router) so concurrent turns can't
race on a shared object.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import hashlib
import json
import logging
import random
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any
import uuid

from deeptutor.capabilities.mastery.cards import CARD_TOOL_NAMES
from deeptutor.capabilities.mastery.choices import (
    canonical_labels,
    has_option_bodies,
    labelled_options,
    option_label_intent,
    parse_options,
    read_option_objects,
    recover_options_from_turn,
    resolve_answer,
    resolve_choice_submission,
    strip_echoed_options,
)
from deeptutor.capabilities.mastery.guidance import next_action
from deeptutor.capabilities.mastery.mode import (
    MODE_BUTTONS,
    MODES,
    REVIEW,
    admission_error,
    enforced_mode,
    normalize_mode,
    tool_is_allowed,
    wrong_mode_message,
)
from deeptutor.capabilities.mastery.outline_notes import OutlineCall, notes_for
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

# ``learning.models`` and ``learning.policy`` only depend on pydantic — safe to
# import at module load. ``learning.service`` / ``storage`` / ``scheduler``
# reach the path service (and so the runtime + tool registry), so importing
# them here would close an import cycle through the built-in registry. They
# are imported lazily inside the call paths instead (same pattern as the other
# builtin tools).
from deeptutor.learning.classroom_evidence import CORRECT_SHARE
from deeptutor.learning.grading import copies_lesson, gives_up, is_explanation, said_by_learner
from deeptutor.learning.mastery import REQUIRED_STREAK, correct_streak
from deeptutor.learning.models import (
    InteractionStatus,
    KnowledgePoint,
    KnowledgeType,
    LearningModule,
    PendingQuestion,
    SourcePlace,
    TopicSourceKind,
)
from deeptutor.learning.objective_relations import (
    ObjectiveRelationError,
    RelationRefs,
    normalize_refs,
)
from deeptutor.learning.pending import (
    answer_key_is_elsewhere,
    is_typed_choice,
    option_key,
    positional_label,
    public_pending_question,
)
from deeptutor.learning.control_plane import (
    _trace as trace_control,
    apply_quiz_result as apply_control_quiz_result,
    apply_transition as apply_control_transition,
    asked_in_diagnostic,
    build_state as build_control_state,
    lesson_owed,
    next_step,
    pin_explanation,
)
from deeptutor.learning.policy import (
    QUALITATIVE_TYPES,
    display_mastery,
    find_knowledge_point,
    gate_kind,
    gate_threshold,
    is_back_in_learning,
    is_mastered,
    learning_stage,
    map_summary,
    path_display_name,
    visual_achievements,
)
from deeptutor.learning.question_card import (
    QUESTION_CARD_KEY,
    attempt_number,
    build_grade_result,
    build_question_card,
)

if TYPE_CHECKING:
    from deeptutor.learning.assessment import AssessmentRecord
    from deeptutor.learning.models import LearningProgress
    from deeptutor.learning.service import LearningService

# Tool names the pipeline mounts together when a mastery path is active. Kept
# here so the mount policy and the registration list can't disagree.
MASTERY_TOOL_NAMES: tuple[str, ...] = (
    "mastery_status",
    "mastery_quiz",
    "mastery_explain",
    "mastery_practice",
    "mastery_micro_drill",
    "mastery_micro_drill_result",
    "mastery_reteach",
    "mastery_note_explained",
    "mastery_grade",
    "mastery_skip_question",
    "mastery_repair_question",
    "mastery_defer_objective",
    "mastery_assess",
    "mastery_materials",
    "mastery_build",
    "mastery_mode",
    "mastery_profile",
    "mastery_revise",
    "mastery_paths",
    "mastery_switch",
    "mastery_leave",
)

#: Turns the pages that a model names into places of the learner's materials.
PlacesOf = Callable[[object], list[SourcePlace]]

_QUESTION_TYPES = ("choice", "short", "open")
_ALLOWED_KP_TYPES = {t.value for t in KnowledgeType}
_BUILD_SHAPE_ERROR = (
    "mastery_build could not read any objective. Send modules as "
    '\'modules\': [{"name": "<module>", "knowledge_points": '
    '[{"name": "<objective>", "type": "memory|procedure|concept|design"}]}] '
    "— every knowledge point needs a name of at least two characters."
)
logger = logging.getLogger(__name__)


def _new_service() -> LearningService:
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    return LearningService(LearningStore())


def _resolve_path_id(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("_mastery_path_id") or "").strip()


def _resolve_session_id(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("_session_id") or "").strip()


def _resolve_turn_id(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("_turn_id") or "").strip()


_DIFFICULTIES = ("easy", "medium", "hard")


def _normalize_difficulty(raw: Any) -> str:
    """Map the model's difficulty onto the bank's badge values, or drop it.

    An unrecognised value is discarded rather than rejected: a mislabelled
    difficulty must never cost the learner a question.
    """
    value = str(raw or "").strip().lower()
    return value if value in _DIFFICULTIES else ""


def _question_bank_type(question_type: str) -> str:
    qtype = str(question_type or "").strip().lower()
    if qtype == "choice":
        return "choice"
    if qtype == "open":
        return "written"
    return "short_answer"


def _duplicate_option_body(options: dict[str, str]) -> str:
    """The first option body that appears twice (see ``pending.option_key``).

    A model does occasionally emit the same answer under two labels, and a
    choice card with identical options is unanswerable: the learner picks the
    one they believe is right and is graded wrong for picking the twin. Better
    to reject the registration and let the model write a real distractor.
    """
    seen: set[str] = set()
    for body in options.values():
        key = option_key(body)
        if not key:
            continue
        if key in seen:
            return body
        seen.add(key)
    return ""


def _options_from_text(raw_options: Any) -> Any:
    """Options sent as one string, read as the list they are; others unchanged.

    ``mastery_micro_drill`` takes one option per line, and some models write any
    list as JSON text.
    """
    if not isinstance(raw_options, str):
        return raw_options
    try:
        read = json.loads(raw_options)
    except ValueError:
        read = None
    if isinstance(read, (list, dict)):
        return read
    lines = [line.strip() for line in raw_options.splitlines() if line.strip()]
    return lines if len(lines) > 1 else raw_options


def _read_choice_options(raw_options: Any) -> list[dict[str, str]]:
    """The options as sent, read into ``[{label, body}]`` order.

    Two ways in. Objects — the shape this contract asks for — are read per
    option, each carrying its own label; ``ask_user``'s key names for the same
    two fields are read too, since a model working one turn sees both tools.
    A list of plain strings is the older, flatter shape: labels are inferred
    for the group by :func:`parse_options`, which is deliberately cautious
    about what counts as a label (``"x - 1 = 0"`` is not option ``X``).
    """
    if raw_options is None:
        return []

    raw_options = _options_from_text(raw_options)
    read = read_option_objects(raw_options)
    if read is not None:
        options, unreadable = read
        if unreadable:
            # Naming the entry matters: a model that cannot see which one was
            # unusable rewrites the whole payload the same way and fails again.
            raise ValueError(
                "mastery_quiz.options entries must each be an option — "
                "{'label': 'A', 'body': 'first answer'} or the string "
                f"'A: first answer'; got {unreadable[0]!r}."
            )
        return labelled_options(options)

    if not isinstance(raw_options, (list, tuple)):
        raise ValueError("mastery_quiz.options must be an array of non-empty strings.")
    if any(not option.strip() for option in raw_options):
        raise ValueError("mastery_quiz.options must contain only non-empty strings.")
    texts = [option.strip() for option in raw_options]
    intended_labels = option_label_intent(texts)
    if intended_labels is not None and set(intended_labels) != canonical_labels(
        len(intended_labels)
    ):
        raise ValueError(
            f"Choice option labels must run A, B, C… with one option each; got "
            f"{intended_labels}. Retry mastery_quiz with one full body per label."
        )
    return [{"label": label, "body": body} for label, body in parse_options(texts).items()]


def _normalize_lead_in(raw_value: Any) -> tuple[str, str | None]:
    """Validate the one learner-facing sentence that introduces a quiz card."""
    text = str(raw_value or "").strip()
    if not text:
        return "", None
    if len(text) > 500:
        return "", "mastery_quiz.lead_in must be at most 500 characters."
    if "\n" in text or "\r" in text:
        return "", "mastery_quiz.lead_in must be a single inline sentence, without line breaks."
    if text.startswith(("#", "-", "*", "+", ">", "```")):
        return "", "mastery_quiz.lead_in must be inline prose: no headings, lists, quotes or code blocks."
    if re.match(r"^\d+[.)]\s", text):
        return "", "mastery_quiz.lead_in must be inline prose, not a numbered list."
    return text, None


def review_card_contract_error(
    question_type: str, expected: str, mode: str
) -> str | None:
    """Review cards must be real choices with a real key."""
    if answer_key_is_elsewhere(expected):
        return (
            "mastery_quiz expected_answer is a placeholder. Supply the actual "
            "correct option label and its body; do not reuse an old question "
            "without its options."
        )
    if normalize_mode(mode) == "review" and question_type != "choice":
        return (
            "A review quiz must be a choice question with options. Pose it with "
            "question_type='choice', at least two options, and expected_answer "
            "set to one option label."
        )
    if (
        normalize_mode(mode) == "review"
        and question_type == "choice"
        and not re.fullmatch(r"[A-D]", str(expected).strip().upper())
    ):
        return (
            "A review choice needs expected_answer to be one label, A/B/C/D only; "
            "do not include the option body in the key."
        )
    return None


def split_rubric_points(points: str) -> tuple[list[str], list[str]]:
    """Read ``point | correct/partial/wrong | correction`` lines."""
    covered: list[str] = []
    missing: list[str] = []
    for raw in str(points or "").splitlines():
        parts = [part.strip() for part in raw.split("|")]
        if len(parts) < 2 or not parts[0]:
            continue
        status = parts[1].lower()
        correction = parts[2] if len(parts) > 2 else ""
        if status == "correct":
            covered.append(parts[0])
        elif status in {"partial", "wrong", "missing"}:
            missing.append(parts[0] + (f"：{correction}" if correction else ""))
    return covered, missing


#: What each rubric point is worth. An explanation passes at the share the
#: classroom uses to mark a short answer correct.
_RUBRIC_CREDIT = {"correct": 1.0, "partial": 0.5, "wrong": 0.0, "missing": 0.0}


def _reads_as_true(value: Any) -> bool:
    """A model's boolean. ``bool("false")`` is true, which once passed a fail."""
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    return value is True or (isinstance(value, (int, float)) and value == 1)


def _pass_withheld_reason(points: str) -> str:
    """Why a pass contradicts the rubric it came with, or ``""`` when it stands."""
    grades = [
        _RUBRIC_CREDIT[status]
        for line in points.splitlines()
        if len(cells := [cell.strip() for cell in line.split("|")]) >= 2
        and (status := cells[1].lower()) in _RUBRIC_CREDIT
    ]
    if grades and (0.0 in grades or sum(grades) / len(grades) < CORRECT_SHARE):
        return "The rubric in this same call still has points that are wrong, missing or only partly right."
    return ""


def _nothing_to_assess(learner_message: str | None, passed: bool) -> bool:
    """Whether the learner said nothing this turn that could be judged.

    A request to go on, a question or a bare "I understand" is no evidence
    either way: a pass would be unearned and a fail would take away progress
    over something the learner never tried. Admitting "I don't know" is a real
    fail. ``None`` means the message cannot be read here (an attachment, or a
    caller with no conversation), so the tutor's judgement stands.
    """
    if learner_message is None or is_explanation(learner_message):
        return False
    return passed or not gives_up(learner_message)


_PLANNING_NOTE_RE = re.compile(
    r"\bdue_reviews\b|^\s*Next:\s*m|^\s*Ask:\s|^\s*Good item:|^\s*Pose\."
    r"|\bCorrect\s+[A-D]\b|Mastery\b.*\bneed\b",
    re.IGNORECASE | re.MULTILINE,
)


def _normalize_teaching_text(
    raw_value: Any, field: str = "mastery_quiz.teaching_text"
) -> tuple[str, str | None]:
    text = str(raw_value or "").strip()
    if not text:
        return "", None
    if len(text) > 20000:
        return "", f"{field} must be at most 20,000 characters."
    if _PLANNING_NOTE_RE.search(text):
        return "", f"{field} contains planning notes; put planning in reasoning."
    return text, None


def _lesson_on_the_card(progress: LearningProgress, kp_id: str) -> str:
    """The lesson above the explanation being answered, ``""`` when there is none."""
    lesson = (getattr(progress, "teaching_cache", None) or {}).get(kp_id)
    on_card = isinstance(lesson, dict) and lesson.get("on_explain_card")
    return str(lesson.get("text") or "") if on_card else ""


async def _remember_lesson(
    service: LearningService,
    path_id: str,
    kp_id: str,
    source_key: str,
    text: str,
    *,
    on_explain_card: bool = False,
) -> None:
    """Keep the lesson for later cards, and whether the open card shows it."""

    def remember(tx):
        cache = getattr(tx.progress, "teaching_cache", None)
        if not isinstance(cache, dict):
            cache = tx.progress.teaching_cache = {}
        if text:
            cache[kp_id] = {"source_key": source_key, "text": text}
        if kp_id in cache:
            cache[kp_id]["on_explain_card"] = on_explain_card
            tx.touch()

    try:
        await asyncio.to_thread(service.store.mutate, path_id, remember)
    except Exception:
        logger.debug("teaching cache write failed", exc_info=True)


def _source_note(kwargs: dict[str, Any], lesson: str) -> str:
    """Where a lesson comes from, written by the program (ADR 0006)."""
    note = kwargs.get("_lesson_source_note")
    return note(lesson) if lesson and callable(note) else ""


def _lesson_left_out(kwargs: dict[str, Any], teaching_text: str, tool: str) -> ToolResult | None:
    """Ask once for the lesson when the learner wants one and the card has none.

    The desktop app shows the card alone, so a lesson written around the call
    never reaches them.
    """
    state = kwargs.get("_mastery_loop_state")
    if (
        teaching_text
        or not kwargs.get("_mastery_wants_teaching")
        or kwargs.get("_mastery_fallback")
        or not isinstance(state, dict)
        or state.get("lesson_asked_for")
    ):
        return None
    state["lesson_asked_for"] = True
    _keep_sent_back(kwargs, tool, code="lesson-missing")
    return ToolResult(
        content=(
            "The learner is to be taught this first, and the card has no lesson. Text outside the "
            f"card is not shown to them: call {tool} again with the lesson in teaching_text."
        ),
        success=False,
    )


_REJECTED_QUIZ_KEYS = (
    "knowledge_point_id",
    "question",
    "expected_answer",
    "question_type",
    "options",
    "explanation",
    "lead_in",
    "teaching_text",
    "difficulty",
)
_REJECTED_EXPLAIN_KEYS = ("knowledge_point_id", "prompt", "focus", "teaching_text")

#: Where the fallback cards look for what the model wrote on a refused card.
_REJECTED_PAYLOADS = {
    "mastery_quiz": ("quiz_rejected_payloads", _REJECTED_QUIZ_KEYS),
    "mastery_explain": ("explain_rejected_payloads", _REJECTED_EXPLAIN_KEYS),
    "mastery_micro_drill": (
        "drill_rejected_payloads",
        ("point_id", "question", "options", "expected_answer"),
    ),
}


def _keep_sent_back(kwargs: dict[str, Any], tool: str, *, code: str = "") -> None:
    """Note a card the model has to call again, with what was written on it.

    Until a card is posted the learner has nothing to answer, whatever the
    reply says. ``finish_instruction`` reads this.
    """
    state = kwargs.get("_mastery_loop_state")
    if not isinstance(state, dict):
        return
    state["card_sent_back"] = tool
    if tool in _REJECTED_PAYLOADS:
        slot, keys = _REJECTED_PAYLOADS[tool]
        payloads = state.setdefault(slot, [])
        payloads.append({**{key: kwargs.get(key) for key in keys}, "code": code})
        del payloads[:-4]


def _normalize_explain_prompt(raw_value: Any) -> tuple[str, str | None]:
    """Validate the question an explanation card puts in front of the learner.

    The card shows this text inline, so the prompt carries the ask alone. A
    line break, or a planning note the tutor meant for its own reasoning, would
    be published as part of the question — the same leak ``teaching_text``
    refuses one tool over.
    """
    text = str(raw_value or "").strip()
    if not text:
        return "", "mastery_explain needs a prompt."
    if len(text) > 2000:
        return "", "mastery_explain.prompt must be at most 2,000 characters."
    if "\n" in text or "\r" in text:
        return "", "mastery_explain.prompt must be one paragraph, without line breaks."
    forbidden = (
        r"\bdue_reviews\b",
        r"\bNext:\s",
        r"\bAsk:\s",
        r"\bPose\.",
        r"\bCorrect\s+[A-D]\b",
    )
    for pattern in forbidden:
        if re.search(pattern, text, re.IGNORECASE):
            return "", "mastery_explain.prompt contains planning notes; put planning in reasoning."
    return text, None


def _normalize_explain_focus(raw_value: Any) -> tuple[list[str], str | None]:
    """Validate the points a complete answer should cover.

    Optional, and bounded: at most eight points of at most 300 characters. A
    bare string is read as one point rather than refused — the card is better
    with the tutor's own emphasis than without it.
    """
    if raw_value is None:
        return [], None
    if isinstance(raw_value, str):
        raw_value = raw_value.splitlines()
    if not isinstance(raw_value, (list, tuple)):
        return [], "mastery_explain.focus must be an array of strings."
    if len(raw_value) > 8:
        return [], "mastery_explain.focus accepts at most 8 points."
    focus: list[str] = []
    for item in raw_value:
        if not isinstance(item, str):
            return [], "mastery_explain.focus must contain only strings."
        point = item.strip()
        if not point:
            continue
        if len(point) > 300:
            return [], "mastery_explain.focus points must be at most 300 characters each."
        focus.append(point)
    return focus, None


def choice_shape_error(
    options: list[dict[str, str]], expected_label: str
) -> str | None:
    """A choice needs real options and a key that names one of them.

    Runs after ``_normalize_quiz_contract``; that normalizer owns label
    cleanup such as turning "D. body" into "D". This check owns existence:
    the normalized key must still name a real option.
    """
    if len(options) < 2:
        return "A choice question needs at least two options."
    labels = {str(option.get("label") or "") for option in options}
    if expected_label not in labels:
        available = ",".join(sorted(labels))
        return (
            f"mastery_quiz answer key ({expected_label}) is not one of the "
            f"option labels (available: {available}); fix the key before "
            "posing the question."
        )
    return None


# --- Card recovery --------------------------------------------------------
#
# A learner must never be left with a reply and no card, and must never be told
# that a card "could not be generated". The quiz contract still rejects a bad
# payload — with a machine-correctable reason — and the model gets one bounded
# extra attempt. When that attempt fails too, the server builds the card itself
# from data it already holds: first the rejected payloads, repaired where the
# intended question is unambiguous; then an earlier question on the same
# objective from the interaction history. The recovery is logged for the audit
# scripts, never shown. MasteryQuizTool stays the only writer of quiz state:
# every recovered card is posed through its own ``execute``.

#: Contract attempts the model gets per turn before the server recovers.
QUIZ_CONTRACT_ATTEMPTS = 2
#: Quality-contract codes that judge the wording rather than the structure.
#: A recovered card may carry them; a model-authored card may not.
_SOFT_CONTRACT_CODES = frozenset({"no-entity", "unnamed-object"})
_FALLBACK_HISTORY_PER_OBJECTIVE = 3

# "(A)", "A)", "a.", "Option A", "选项A：", "**A**." — a label and its decoration.
_LABEL_TOKEN = r"[\(\[\uff08\u3010]?\s*(?:option|choice|\u9009\u9879)?\s*([A-Ha-h])\s*"
_DECORATED_LABEL_RE = re.compile(
    rf"^\s*(?:\*\*)?{_LABEL_TOKEN}[\)\]\uff09\u3011.\u3002:\uff1a\u3001\-]?\s*(?:\*\*)?\s*$",
    re.IGNORECASE,
)
_DECORATED_OPTION_RE = re.compile(
    rf"^\s*(?:[-*+\u2022]\s*)?(?:\*\*)?{_LABEL_TOKEN}"
    r"(?:[\)\]\uff09\u3011]\s*[.:\uff1a\u3001]?|[.\u3002:\uff1a\u3001])\s*(?:\*\*)?\s*(\S.*)$",
    re.IGNORECASE | re.DOTALL,
)
_ANSWER_LEAD_RE = re.compile(
    r"^\s*(?:\u6b63\u786e\u7b54\u6848|\u7b54\u6848|correct answer|answer|correct|key)\s*"
    r"(?:\u662f|\u4e3a|is|[:\uff1a])?\s*",
    re.IGNORECASE,
)
_PLACEHOLDER_BODY_RE = re.compile(
    r"^(?:\.{2,}|\u2026+|[-_]+|\u7565|\u65e0|\u5f85\u5b9a|\u5f85\u8865\u5145|tbd|n/?a|"
    r"placeholder|(?:option|choice|\u9009\u9879)\s*[A-Ha-h]?|\u540c\u4e0a|"
    r"\u6cbf\u7528\u539f\u9898.*|\u89c1\u539f\u9898.*)$",
    re.IGNORECASE,
)


def _squeeze(value: Any) -> str:
    return "".join(str(value or "").split()).casefold()


def _decorated_label(text: Any) -> str:
    """``"(b)"`` / ``"Option B"`` / ``"答案：B"`` → ``"B"``; otherwise ``""``."""
    candidate = _ANSWER_LEAD_RE.sub("", str(text or "").strip(), count=1)
    match = _DECORATED_LABEL_RE.match(candidate)
    return match.group(1).upper() if match else ""


def _raw_option_entries(raw_options: Any) -> list[tuple[str, str]]:
    """``(label_hint, text)`` per option, read as leniently as possible."""
    raw_options = _options_from_text(raw_options)
    if isinstance(raw_options, dict):
        return [
            (_decorated_label(key) or str(key or "").strip(), str(value or "").strip())
            for key, value in raw_options.items()
        ]
    if not isinstance(raw_options, (list, tuple)):
        return []
    entries: list[tuple[str, str]] = []
    for entry in raw_options:
        if isinstance(entry, dict):
            label = next(
                (str(entry.get(key) or "").strip() for key in ("label", "key", "letter", "id") if str(entry.get(key) or "").strip()),
                "",
            )
            body = next(
                (
                    str(entry.get(key) or "").strip()
                    for key in ("body", "description", "text", "content", "answer", "value", "option")
                    if str(entry.get(key) or "").strip()
                ),
                "",
            )
            hint = _decorated_label(label)
            if not hint and label and not body:
                split = _DECORATED_OPTION_RE.match(label)
                if split:
                    hint, body = split.group(1).upper(), split.group(2).strip()
                else:
                    body = label
            entries.append((hint, body))
        elif isinstance(entry, (str, int, float)) and not isinstance(entry, bool):
            entries.append(("", str(entry).strip()))
    return entries


def repair_choice_card(
    question_type: Any, raw_options: Any, expected_answer: Any
) -> dict[str, Any] | None:
    """Rebuild a nearly-valid choice card, or ``None`` when its intent is unclear.

    Deterministic and pure. Repairs only what leaves no doubt about the
    question the model meant to pose:

    * option labels written as ``a)``, ``(A)``, ``Option A``, ``选项A：``;
    * a key given as a decorated label, as ``"A. body"``, or as option text;
    * empty, placeholder (``…``, ``略``, ``Option C``), "all of the above",
      and duplicate options are dropped;
    * more than four options are cut to the key plus the first three others,
      so the review contract's A–D key always holds;
    * options are relabelled A, B, C… and the question type becomes choice.

    ``question_type`` is accepted for symmetry with the tool call; a card with
    readable options is always repaired as a choice. Returns
    ``{"question_type", "options", "expected_answer", "repairs"}``.
    """
    from deeptutor.learning.question_contract import is_vague_option

    del question_type  # options decide the type; see docstring
    entries = _raw_option_entries(raw_options)
    if len(entries) < 2:
        return None
    repairs: list[str] = []

    # Labels: trust per-entry hints, else a prefix carried by every option in
    # A, B, C… order (so "x - 1 = 0" is never read as option X).
    prefixed = [_DECORATED_OPTION_RE.match(text) for _, text in entries]
    sequential = all(
        match is not None and match.group(1).upper() == positional_label(index)
        for index, match in enumerate(prefixed)
    )
    labelled: list[tuple[str, str]] = []
    for index, ((hint, text), match) in enumerate(zip(entries, prefixed)):
        body = text
        label = hint
        if sequential and match is not None:
            label = label or match.group(1).upper()
            body = match.group(2).strip()
            if body != text:
                repairs.append("option-label-prefix")
        labelled.append((label or positional_label(index), body))
    if [label for label, _ in labelled] != [positional_label(i) for i in range(len(labelled))]:
        repairs.append("option-labels-renumbered")

    # The key, resolved against the options as sent.
    expected = str(expected_answer or "").strip()
    key_body = ""
    if expected:
        by_label: dict[str, str] = {}
        for label, body in labelled:
            by_label.setdefault(label.upper(), body)
        label = _decorated_label(expected)
        if label and label in by_label:
            key_body = by_label[label]
            if expected.upper() != label:
                repairs.append("expected-label-decoration")
        else:
            match = _DECORATED_OPTION_RE.match(expected)
            if match and match.group(1).upper() in by_label:
                key_body = by_label[match.group(1).upper()]
                repairs.append("expected-labelled-body")
            else:
                needle = _squeeze(_ANSWER_LEAD_RE.sub("", expected, count=1))
                exact = [body for _, body in labelled if body.strip() == expected] or [
                    body for _, body in labelled if needle and _squeeze(body) == needle
                ]
                contained = [
                    body
                    for _, body in labelled
                    if len(needle) >= 2 and (needle in _squeeze(body) or _squeeze(body) in needle)
                    and _squeeze(body)
                ]
                if len({option_key(body) for body in exact}) == 1:
                    key_body = exact[0]
                elif not exact and len({option_key(body) for body in contained}) == 1:
                    key_body = contained[0]
                if key_body:
                    repairs.append("expected-option-text")
    if not key_body or not _squeeze(key_body):
        return None
    if _PLACEHOLDER_BODY_RE.match(key_body.strip()) or is_vague_option(key_body):
        return None

    # Bodies: drop non-answers and twins, keeping the first of each.
    kept: list[str] = []
    seen: set[str] = set()
    for label, body in labelled:
        squeezed = option_key(body)
        if (
            not squeezed
            or squeezed.casefold() == label.casefold()
            or _PLACEHOLDER_BODY_RE.match(body.strip())
            or is_vague_option(body)
        ):
            repairs.append("option-dropped-placeholder")
            continue
        if squeezed in seen:
            repairs.append("option-dropped-duplicate")
            continue
        seen.add(squeezed)
        kept.append(body)
    key_squeezed = option_key(key_body)
    if key_squeezed not in seen:
        return None
    if len(kept) > 4:
        key_index = next(i for i, body in enumerate(kept) if option_key(body) == key_squeezed)
        others = [body for i, body in enumerate(kept) if i != key_index][:3]
        trimmed = others[:]
        trimmed.insert(min(key_index, len(trimmed)), kept[key_index])
        kept = trimmed
        repairs.append("options-trimmed-to-four")
    if len(kept) < 2:
        return None
    options = [{"label": positional_label(i), "body": body} for i, body in enumerate(kept)]
    key_label = next(o["label"] for o in options if option_key(o["body"]) == key_squeezed)
    return {
        "question_type": "choice",
        "options": options,
        "expected_answer": key_label,
        "repairs": list(dict.fromkeys(repairs)),
    }


def _contract_error_code(message: str) -> tuple[str, str]:
    """A stable ``(error_code, field)`` for a quiz contract message."""
    text = str(message or "")
    lowered = text.casefold()
    if "placeholder" in lowered:
        return "expected-placeholder", "expected_answer"
    if "lead_in" in lowered:
        return "lead-in-format", "lead_in"
    if "teaching_text" in lowered:
        return "teaching-text-format", "teaching_text"
    if "review quiz must be a choice" in lowered or "options cannot be used" in lowered or "question_type must" in lowered:
        return "question-type", "question_type"
    if "contradicts its explanation" in lowered:
        return "key-contradicts-explanation", "expected_answer"
    if "lesson brief" in lowered:
        return "key-unsupported-by-brief", "expected_answer"
    if "expected_answer" in lowered or "answer key" in lowered:
        return "expected-answer", "expected_answer"
    if "labels" in lowered:
        return "option-labels", "options"
    if "same answer" in lowered or "unique" in lowered or "distinct" in lowered:
        return "option-duplicate", "options"
    if "bodies" in lowered or "body" in lowered:
        return "option-bodies", "options"
    if "at least two options" in lowered or "options" in lowered:
        return "option-count", "options"
    if "needs knowledge_point_id" in lowered:
        return "missing-fields", "question"
    return "contract", ""


_VALID_QUIZ_SHAPE = {
    "question_type": "choice",
    "options": [
        {"label": "A", "body": "<first answer>"},
        {"label": "B", "body": "<second answer>"},
        {"label": "C", "body": "<third answer>"},
        {"label": "D", "body": "<fourth answer>"},
    ],
    "expected_answer": "B",
}


def _machine_rejection(message: str, code: str, field: str, attempt: int, left: int) -> str:
    """The prose reason plus a machine-correctable block the model can act on."""
    block = {
        "error_code": code,
        "field": field,
        "attempt": attempt,
        "attempts_left": left,
        "fix": (
            "Call mastery_quiz again with the same knowledge_point_id and a "
            "self-contained question; options as {label, body} objects labelled "
            "A, B, C, D in order with distinct, non-placeholder bodies; "
            "expected_answer exactly one of those labels (A-D)."
        ),
        "valid_shape": _VALID_QUIZ_SHAPE,
        "learner_visible": False,
    }
    return (
        f"{message}\n[mastery_quiz contract] "
        + json.dumps(block, ensure_ascii=False)
        + "\nDo not mention this rejection to the learner."
    )


_FALLBACK_NOTICE = (
    "The engine posted a valid question card for this objective on the "
    "learner's answer card (built from your question, repaired, or from an "
    "earlier question on the same objective). This turn ends here. Do not "
    "mention any rejection, repair or failure to the learner, and do not write "
    "the question out again."
)
_NO_CARD_NOTICE = (
    "No question card can be posed this turn. Do not call mastery_quiz again, "
    "and do not tell the learner that anything failed, was rejected, or could "
    "not be generated. Continue teaching the objective in your own words and "
    "end the turn normally; the next turn will pose the question."
)
_NO_EXPLAIN_CARD_NOTICE = (
    "No explanation card can be posed this turn. Do not call mastery_explain "
    "again, and do not tell the learner that anything failed, was rejected, or "
    "could not be generated. Continue teaching the objective in your own words "
    "and end the turn normally."
)
_NO_DRILL_CARD_NOTICE = (
    "No drill card can be posed this turn. Do not call mastery_micro_drill "
    "again, and do not tell the learner that anything failed, was rejected, or "
    "could not be generated. Go over the queued point in your own words and end "
    "the turn normally; the next turn poses the drill."
)


def _remember_quiz_rejection(kwargs: dict[str, Any]) -> tuple[int, int] | None:
    """Count one model contract failure this turn; ``(attempt, attempts_left)``.

    ``None`` when the turn keeps no loop state (CLI/SDK calls), which cannot
    be counted across calls and so always gets the plain rejection.
    """
    state = kwargs.get("_mastery_loop_state")
    if not isinstance(state, dict):
        return None
    attempt = int(state.get("quiz_contract_failures", 0) or 0) + 1
    state["quiz_contract_failures"] = attempt
    _keep_sent_back(kwargs, "mastery_quiz")
    return attempt, max(0, QUIZ_CONTRACT_ATTEMPTS - attempt)


def _default_fallback_objective(kwargs: dict[str, Any]) -> str:
    """The objective a recovered card should target when the model named none."""
    explicit = str(kwargs.get("_mastery_next_kp_id") or "").strip()
    if explicit:
        return explicit
    policy = kwargs.get("_mastery_policy")
    objective = str(getattr(policy, "objective_id", "") or "").strip()
    if objective:
        return objective
    path_id = _resolve_path_id(kwargs)
    if not path_id:
        return ""
    progress = _load_path(_new_service(), path_id)
    if progress is None:
        return ""
    mode = normalize_mode(kwargs.get("_mastery_session_mode"))
    try:
        control = build_control_state(progress, mode=mode)
        if control.objective_id:
            return str(control.objective_id)
    except Exception:
        logger.debug("fallback objective: control state unavailable", exc_info=True)
    focus = str(getattr(progress, "focus_objective_id", "") or "").strip()
    return focus or next_step(progress, mode=mode).knowledge_point_id


def _fallback_quiz_candidates(kwargs: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Cards the server can pose without the model, best first."""
    from deeptutor.learning.question_contract import validate_question

    candidates: list[tuple[str, dict[str, Any]]] = []
    # "某分子" may be impossible to answer, so an earlier question goes first.
    unnamed: list[tuple[str, dict[str, Any]]] = []
    state = kwargs.get("_mastery_loop_state")
    payloads = state.get("quiz_rejected_payloads") if isinstance(state, dict) else None
    default_kp = ""
    try:
        default_kp = _default_fallback_objective(kwargs)
    except Exception:
        logger.debug("fallback objective lookup failed", exc_info=True)
    objectives: list[str] = []
    for payload in reversed(payloads if isinstance(payloads, list) else []):
        if not isinstance(payload, dict):
            continue
        kp_id = str(payload.get("knowledge_point_id") or "").strip() or default_kp
        question = str(payload.get("question") or "").strip()
        if kp_id:
            objectives.append(kp_id)
        if not kp_id or not question:
            continue
        repaired = repair_choice_card(
            payload.get("question_type"), payload.get("options"), payload.get("expected_answer")
        )
        if repaired is None:
            continue
        overrides: dict[str, Any] = {
            "knowledge_point_id": kp_id,
            "question": question,
            "question_type": "choice",
            "options": repaired["options"],
            "expected_answer": repaired["expected_answer"],
            "explanation": str(payload.get("explanation") or ""),
            "difficulty": payload.get("difficulty"),
        }
        lead_in, lead_error = _normalize_lead_in(payload.get("lead_in"))
        if lead_in and not lead_error:
            overrides["lead_in"] = lead_in
        teaching, teaching_error = _normalize_teaching_text(payload.get("teaching_text"))
        if teaching and not teaching_error:
            overrides["teaching_text"] = teaching
        contract = validate_question(
            prompt=question,
            question_type="choice",
            options=repaired["options"],
            expected=repaired["expected_answer"],
        )
        doubtful = any(issue.code == "unnamed-object" for issue in contract.issues)
        (unnamed if doubtful else candidates).append(
            ("repaired:" + ",".join(repaired["repairs"] or ["none"]), overrides)
        )
    if default_kp:
        objectives.append(default_kp)
    objectives = list(dict.fromkeys(objectives))
    path_id = _resolve_path_id(kwargs)
    if not path_id or not objectives:
        return [*candidates, *unnamed]
    from deeptutor.learning.service import answered_this_sitting

    try:
        interactions = _new_service().store.list_interactions(path_id, limit=200)
    except Exception:
        logger.debug("fallback history unavailable", exc_info=True)
        return [*candidates, *unnamed]
    progress = _load_path(_new_service(), path_id)
    if progress is not None:
        # A question answered a moment ago proves nothing when repeated, so it
        # is only the last resort.
        interactions = sorted(
            interactions, key=lambda item: answered_this_sitting(progress, item.question)
        )
    seen_prompts: set[str] = set()
    for kp_id in objectives:
        found = 0
        for interaction in interactions:
            question = interaction.question
            if question.knowledge_point_id != kp_id or question.question_type != "choice":
                continue
            prompt = str(question.prompt or "").strip()
            if not prompt or _squeeze(prompt) in seen_prompts:
                continue
            options = [{"label": o.label, "body": o.body} for o in question.options]
            repaired = repair_choice_card("choice", options, question.expected_answer)
            if repaired is None:
                continue
            seen_prompts.add(_squeeze(prompt))
            candidates.append(
                (
                    "history",
                    {
                        "knowledge_point_id": kp_id,
                        "question": prompt,
                        "question_type": "choice",
                        "options": repaired["options"],
                        "expected_answer": repaired["expected_answer"],
                        "explanation": str(question.explanation or ""),
                        "difficulty": question.difficulty,
                    },
                )
            )
            found += 1
            if found >= _FALLBACK_HISTORY_PER_OBJECTIVE:
                break
    return [*candidates, *unnamed]


def _lessons_at_hand(kwargs: dict[str, Any]) -> dict[str, str]:
    """The lessons the model wrote this turn, by objective, for a card it did not get posted."""
    state = kwargs.get("_mastery_loop_state")
    payloads = state.get("quiz_rejected_payloads") if isinstance(state, dict) else None
    lessons: dict[str, str] = {}
    for written in (kwargs, *reversed(payloads or [])):
        lesson = lesson_in(written.get("teaching_text"))
        if lesson:
            kp_id = str(written.get("knowledge_point_id") or "").strip()
            lessons.setdefault(kp_id or _default_fallback_objective(kwargs), lesson)
    return lessons


async def post_fallback_quiz(
    kwargs: dict[str, Any], *, requirement: str = "quiz_contract"
) -> ToolResult | None:
    """Pose a server-built card through ``MasteryQuizTool``, or return ``None``.

    Never raises. Every candidate goes through the tool's own ``execute`` so
    the gates, the state machine, the shuffle and the end-of-turn marker are
    the same as for a model-authored card; only the soft quality heuristics in
    :data:`_SOFT_CONTRACT_CODES` are waived. The outcome is logged for the
    audit scripts and is never shown to the learner.
    """
    from deeptutor.learning.question_contract import record_card_recovery

    workspace = str(kwargs.get("_workspace_root") or "")
    if kwargs.get("_mastery_card_already"):
        # A card was already posed this turn; one card per turn (ADR 0010).
        return None
    # The turn-start policy and "next objective" may be stale by now (a grade
    # this turn can have mastered that very objective), so the recovered card
    # is checked against the path's current state instead.
    kwargs = {
        key: value
        for key, value in kwargs.items()
        if key not in {"_mastery_policy", "_mastery_next_kp_id"}
    }
    try:
        candidates = await asyncio.to_thread(_fallback_quiz_candidates, kwargs)
        lessons = await asyncio.to_thread(_lessons_at_hand, kwargs)
    except Exception:
        logger.warning("mastery fallback: candidate lookup failed", exc_info=True)
        candidates, lessons = [], {}
    base = {key: value for key, value in kwargs.items() if key.startswith("_")}
    tried: list[str] = []
    tool = MasteryQuizTool()
    for source, overrides in candidates:
        attempt_kwargs = {
            **base,
            "teaching_text": lessons.get(str(overrides["knowledge_point_id"]), ""),
            **overrides,
            "_mastery_fallback": True,
        }
        try:
            result = await tool.execute(**attempt_kwargs)
        except Exception:
            logger.warning("mastery fallback: candidate %s raised", source, exc_info=True)
            tried.append(f"{source}:raised")
            continue
        if result.success and QUESTION_CARD_KEY in (result.metadata or {}):
            logger.warning(
                "mastery fallback card posted (requirement=%s, source=%s)", requirement, source
            )
            record_card_recovery(
                workspace,
                outcome="fallback_posted",
                requirement=requirement,
                source=source,
                knowledge_point_id=str(overrides.get("knowledge_point_id") or ""),
                detail="; ".join(tried),
            )
            return ToolResult(content=_FALLBACK_NOTICE, success=True, metadata=result.metadata)
        tried.append(f"{source}:{str(result.content or '')[:80]}")
    logger.warning(
        "mastery fallback: no card could be posted (requirement=%s, tried=%d)",
        requirement,
        len(tried),
    )
    record_card_recovery(
        workspace,
        outcome="card_missing",
        requirement=requirement,
        detail="; ".join(tried) or "no candidate",
    )
    return None


async def _quiz_contract_rejection(
    kwargs: dict[str, Any],
    message: str,
    *,
    code: str = "",
    field: str = "",
    recorded: bool = False,
) -> ToolResult:
    """Reject a quiz payload precisely, or recover once the budget is spent."""
    if kwargs.get("_mastery_fallback"):
        return ToolResult(content=message, success=False)
    if not code:
        code, field = _contract_error_code(message)
    workspace = str(kwargs.get("_workspace_root") or "")
    if workspace and not recorded:
        from deeptutor.learning.question_contract import record_rejection

        record_rejection(workspace, question_type="choice", code=code, message=message)
    counted = _remember_quiz_rejection(kwargs)
    if counted is None:
        return ToolResult(content=_machine_rejection(message, code, field, 1, 1), success=False)
    attempt, left = counted
    if left > 0:
        return ToolResult(
            content=_machine_rejection(message, code, field, attempt, left),
            success=False,
        )
    recovered = await post_fallback_quiz(kwargs, requirement=f"quiz_contract:{code}")
    if recovered is not None:
        return recovered
    state = kwargs.get("_mastery_loop_state")
    if isinstance(state, dict):
        state["quiz_blocked"] = True
    return ToolResult(content=_NO_CARD_NOTICE, success=False)


def _own_words_ask(progress: LearningProgress, kp_id: str, kind: str) -> str:
    """The question an explanation card asks when the model wrote none that fits.

    A concept is checked by the learner's own explanation of it, so its name is
    all the question needs.
    """
    kp, module_id, _ = find_knowledge_point(progress, kp_id)
    name = " ".join(str(getattr(kp, "name", "") or "").split()).rstrip("\u3002.;\uff1b")
    if not name:
        return ""
    module = next((row for row in progress.modules if row.id == module_id), None)
    around = f"{name}{getattr(module, 'name', '')}{getattr(module, 'objective', '')}"
    if not re.search(r"[\u4e00-\u9fff]", around):
        if name.endswith("?"):
            return f"Answer in your own words: {name}"
        if kind == "restate":
            return f"Without looking back, restate the key points of: {name}"
        return f"Explain in your own words: {name}"
    if name.endswith(("?", "\uff1f")):
        return f"请用自己的话回答：{name}"
    if kind == "restate":
        return f"请不看资料，用自己的话复述「{name}」的要点。"
    return f"请用自己的话解释「{name}」。"


#: "好的，我们继续。" is a reply, not a lesson to put on a card.
_SHORTEST_LESSON = 40


def _without_planning_notes(raw_value: Any) -> str:
    """A lesson with the lines that are notes to the tutor taken out."""
    lines = str(raw_value or "").splitlines()
    return "\n".join(line for line in lines if not _PLANNING_NOTE_RE.search(line)).strip()[:20000]


def lesson_in(raw_value: Any) -> str:
    """The lesson a reply holds, ``""`` when it says too little to be one."""
    lesson = _without_planning_notes(raw_value)
    return lesson if len(lesson) >= _SHORTEST_LESSON else ""


def _fallback_explain_candidates(kwargs: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Explanation cards the server can pose on the current step, best first."""
    from deeptutor.learning.question_contract import infer_question_type, validate_question

    path_id = _resolve_path_id(kwargs)
    progress = _load_path(_new_service(), path_id) if path_id else None
    if progress is None:
        return []
    control = build_control_state(progress, mode=_mode_of(kwargs))
    kp_id = str(control.objective_id or "")
    kp, _module_id, _ = find_knowledge_point(progress, kp_id)
    if kp is None or kp.type not in QUALITATIVE_TYPES:
        return []
    kind = "restate" if control.state_id == "study_restate" else "explain"
    state = kwargs.get("_mastery_loop_state")
    rejected = state.get("explain_rejected_payloads") if isinstance(state, dict) else None
    candidates: list[tuple[str, dict[str, Any]]] = []
    lesson = lesson_in(kwargs.get("teaching_text"))
    focus: list[str] = []
    for payload in reversed(rejected if isinstance(rejected, list) else []):
        if str(payload.get("knowledge_point_id") or "").strip() not in {"", kp_id}:
            continue
        lesson = lesson or _without_planning_notes(payload.get("teaching_text"))
        if not focus:
            raw = payload.get("focus")
            points = raw.splitlines() if isinstance(raw, str) else raw
            if isinstance(points, (list, tuple)):
                focus = [str(point).strip()[:300] for point in points if str(point).strip()][:8]
        prompt, error = _normalize_explain_prompt(" ".join(str(payload.get("prompt") or "").split()))
        if (
            not error
            and payload.get("code") != "semantic-insufficient"
            and not _restate_needs_context(prompt)
            and validate_question(prompt=prompt, question_type=infer_question_type(prompt)).ok
        ):
            candidates.append(("repaired", {"prompt": prompt}))
    ask = _own_words_ask(progress, kp_id, kind)
    if ask:
        candidates.append(("objective", {"prompt": ask}))
    common = {"knowledge_point_id": kp_id, "kind": kind, "focus": focus, "teaching_text": lesson}
    return [(source, {**common, **overrides}) for source, overrides in candidates]


async def post_fallback_explain(
    kwargs: dict[str, Any], *, requirement: str = "explain_contract"
) -> ToolResult | None:
    """Pose a server-built explanation card, or return ``None``. Never raises.

    The twin of :func:`post_fallback_quiz` for the objectives a learner shows
    by explaining: a turn that owes this card must not end without it because
    of how the model worded the question.
    """
    from deeptutor.learning.question_contract import record_card_recovery

    if kwargs.get("_mastery_card_already"):
        return None
    workspace = str(kwargs.get("_workspace_root") or "")
    base = {
        key: value
        for key, value in kwargs.items()
        if key.startswith("_") and key not in {"_mastery_policy", "_mastery_next_kp_id"}
    }
    try:
        candidates = await asyncio.to_thread(
            _fallback_explain_candidates, {**base, "teaching_text": kwargs.get("teaching_text")}
        )
    except Exception:
        logger.warning("mastery fallback: no explanation candidates", exc_info=True)
        candidates = []
    tried: list[str] = []
    for source, overrides in candidates:
        try:
            result = await MasteryExplainTool().execute(
                **{**base, **overrides, "_mastery_fallback": True}
            )
        except Exception:
            logger.warning("mastery fallback: candidate %s raised", source, exc_info=True)
            tried.append(f"{source}:raised")
            continue
        if result.success and (result.metadata or {}).get("mastery_explain"):
            logger.warning(
                "mastery fallback explanation posted (requirement=%s, source=%s)",
                requirement,
                source,
            )
            record_card_recovery(
                workspace,
                outcome="fallback_posted",
                requirement=requirement,
                source=source,
                knowledge_point_id=str(overrides["knowledge_point_id"]),
                detail="; ".join(tried),
            )
            return result
        tried.append(f"{source}:{str(result.content or '')[:80]}")
    record_card_recovery(
        workspace,
        outcome="card_missing",
        requirement=requirement,
        detail="; ".join(tried) or "no candidate",
    )
    return None


def _correction_at_hand(progress: LearningProgress, kp_id: str, kwargs: dict[str, Any]) -> list[tuple[str, str]]:
    """What can stand on a correction card without the model, best first."""
    known = [("reply", lesson_in(kwargs.get("teaching_text")))]
    lesson = (getattr(progress, "teaching_cache", None) or {}).get(kp_id)
    if isinstance(lesson, dict):
        known.append(("lesson", _without_planning_notes(lesson.get("text"))))
    for interaction in _new_service().store.list_interactions(_resolve_path_id(kwargs), limit=50):
        question = interaction.question
        if question.knowledge_point_id == kp_id and str(question.explanation or "").strip():
            known.append(("explanation", _without_planning_notes(question.explanation)))
            break
    return [(source, text) for source, text in known if text]


async def post_fallback_reteach(
    kwargs: dict[str, Any], *, requirement: str = "reteach_owed"
) -> ToolResult | None:
    """Show the correction a mistake is owed, or return ``None``. Never raises.

    No other card is allowed until this one was shown, so a model that corrects
    in prose, or not at all, would hold the learner here for good.
    """
    from deeptutor.learning.question_contract import record_card_recovery

    workspace = str(kwargs.get("_workspace_root") or "")
    path_id = _resolve_path_id(kwargs)
    try:
        progress = await asyncio.to_thread(_load_path, _new_service(), path_id) if path_id else None
        control = build_control_state(progress, mode=_mode_of(kwargs)) if progress else None
        if control is None or control.pending_action != "reteach":
            return None
        kp_id = str(control.objective_id or "") or _default_fallback_objective(kwargs)
        known = await asyncio.to_thread(_correction_at_hand, progress, kp_id, kwargs)
        base = {key: value for key, value in kwargs.items() if key.startswith("_")}
        base.pop("_mastery_policy", None)
        for source, text in known:
            result = await MasteryReteachTool().execute(
                **base, knowledge_point_id=kp_id, remediation_text=text
            )
            if result.success and (result.metadata or {}).get("mastery_explain"):
                record_card_recovery(
                    workspace,
                    outcome="fallback_posted",
                    requirement=requirement,
                    source=source,
                    knowledge_point_id=kp_id,
                )
                return result
    except Exception:
        logger.warning("mastery fallback: no correction card", exc_info=True)
    record_card_recovery(workspace, outcome="card_missing", requirement=requirement)
    return None


async def post_fallback_drill(
    kwargs: dict[str, Any], *, requirement: str = "micro_drill_owed"
) -> ToolResult | None:
    """Pose the drill a mistake is owed, or return ``None``. Never raises.

    ``MasteryMicroDrillTool`` repairs what the model wrote, else it takes the
    question the mistake was made on. It only has to be told not to ask again.
    """
    state = kwargs.get("_mastery_loop_state")
    if not isinstance(state, dict):
        return None
    written = (state.get("drill_rejected_payloads") or [{}])[-1]
    state["question_contract_retry_used"] = True
    try:
        base = {key: value for key, value in kwargs.items() if key.startswith("_")}
        base.pop("_mastery_policy", None)
        result = await MasteryMicroDrillTool().execute(
            **base, **{key: value for key, value in written.items() if key != "code" and value}
        )
    except Exception:
        logger.warning("mastery fallback: no drill card (%s)", requirement, exc_info=True)
        return None
    return result if result.success and (result.metadata or {}).get("mastery_explain") else None


def _first_rejection(kwargs: dict[str, Any]) -> bool:
    """Whether the model still has its one rewrite of an unregistered card.

    A call without loop state (CLI/SDK) cannot be counted across calls, so it
    always has one.
    """
    state = kwargs.get("_mastery_loop_state")
    if not isinstance(state, dict):
        return True
    first = not state.get("question_contract_retry_used")
    state["question_contract_retry_used"] = True
    return first


def _no_card(kwargs: dict[str, Any], notice: str) -> ToolResult:
    state = kwargs.get("_mastery_loop_state")
    if isinstance(state, dict):
        state["quiz_blocked"] = True
    return ToolResult(content=notice, success=False)


async def _explain_rejection(kwargs: dict[str, Any], message: str, *, code: str) -> ToolResult:
    """Send an explanation card back once; after that the server poses it."""
    if kwargs.get("_mastery_fallback"):
        return ToolResult(content=message, success=False)
    _keep_sent_back(kwargs, "mastery_explain", code=code)
    if _first_rejection(kwargs):
        return ToolResult(content=message, success=False)
    posted = await post_fallback_explain(kwargs, requirement=f"explain_contract:{code}")
    return posted or _no_card(kwargs, _NO_EXPLAIN_CARD_NOTICE)


def _key_consistency_error(expected_label: str, options: list[dict[str, str]], explanation: str) -> str | None:
    """Reject a choice answer key that contradicts its own explanation.

    The explanation must name the same inhibition/kinetic type as the option
    the key marks correct. This catches the observed case where the key said
    non-competitive while the explanation concluded competitive.
    """
    if not expected_label or not options or not explanation:
        return None
    labels = {str(option.get("label") or "") for option in options}
    if expected_label not in labels:
        return None
    body = next((str(option.get("body") or "") for option in options if option.get("label") == expected_label), "")
    kinds = ("竞争性抑制", "非竞争性抑制", "反竞争性抑制")
    named = [kind for kind in kinds if kind in explanation]
    if not named:
        return None
    if any(kind in body for kind in named):
        return None
    body_kinds = [kind for kind in kinds if kind in body]
    if body_kinds:
        return (
            f"mastery_quiz answer key ({expected_label}) contradicts its explanation: "
            f"explanation names {named[0]}, option names {body_kinds[0]}. "
            "Fix the key or the explanation before posing the question."
        )
    return None


def _normalize_quiz_contract(
    raw_question_type: Any,
    raw_options: Any,
    expected_answer: str,
) -> tuple[str, list[dict[str, str]], str]:
    """Validate and canonicalise the persisted quiz shape.

    A missing question type is inferred from the actual payload: options mean
    ``choice`` and no options mean ``short``. Once a caller explicitly chooses
    ``short`` or ``open``, options are rejected instead of being silently
    discarded. Choice answers are stored as labels so the interactive card and
    deterministic grader always compare the same representation.
    """
    options = _read_choice_options(raw_options)

    supplied_type = str(raw_question_type or "").strip().lower()
    supplied_type = {
        "single_choice": "choice",
        "single-choice": "choice",
        "multiple_choice": "choice",
        "multiple-choice": "choice",
        "fill_blank": "short",
        "fill-in-the-blank": "short",
        "essay": "open",
    }.get(supplied_type, supplied_type)
    if supplied_type and supplied_type not in _QUESTION_TYPES:
        allowed = ", ".join(_QUESTION_TYPES)
        raise ValueError(f"mastery_quiz.question_type must be one of: {allowed}.")

    question_type = supplied_type or ("choice" if options else "short")
    if question_type != "choice":
        if options:
            raise ValueError(
                f"mastery_quiz.options cannot be used with question_type={question_type!r}; "
                "omit options or use question_type='choice'."
            )
        return question_type, [], expected_answer

    labels = [option["label"] for option in options]
    if len(set(labels)) != len(labels) or set(labels) != canonical_labels(len(labels)):
        raise ValueError(
            f"Choice option labels must run A, B, C… with one option each; got "
            f"{labels}. Retry mastery_quiz with one full body per label."
        )

    choice_options = {option["label"]: option["body"] for option in options}
    duplicate = _duplicate_option_body(choice_options)
    if duplicate:
        raise ValueError(
            f"Two or more choice options have the same answer ({duplicate!r}), so the "
            "learner would be shown identical choices. Retry mastery_quiz with one "
            "distinct body per option."
        )
    if not has_option_bodies(choice_options):
        raise ValueError(
            "Choice questions need full option bodies in mastery_quiz.options "
            "(for example {'label': 'A', 'body': 'first answer'}), not only "
            "the labels A/B/C/D — the card renders the label itself, so a bare "
            "label leaves the learner with nothing to read."
        )
    resolved_expected = resolve_answer(expected_answer, choice_options)
    if not resolved_expected:
        raise ValueError(
            "Choice expected_answer must be an option label such as A/B/C/D, "
            "or uniquely match one full option body. Retry mastery_quiz with "
            "the correct label."
        )
    return question_type, options, resolved_expected


def _remap_option_label_mentions(text: str, mapping: dict[str, str]) -> str:
    """Rewrite "answer A"/"选项 A" references after options are reordered."""
    if not text or not mapping:
        return text
    pattern = re.compile(
        r"(答案|选项|选|answer|option)(\s*(?:是|为)?\s*[:：]?\s*)([A-D])(?=[\s.、,，)）]|$)",
        re.IGNORECASE,
    )

    def replace(match: re.Match[str]) -> str:
        return f"{match.group(1)}{match.group(2)}{mapping.get(match.group(3).upper(), match.group(3))}"

    return pattern.sub(replace, text)


def _shuffle_choice_options(
    options: list[dict[str, str]], expected: str, rng: random.Random
) -> tuple[list[dict[str, str]], str]:
    """Reorder choice options so the correct answer is not pinned to one label.

    Models put the correct option first the overwhelming majority of the time,
    and the registration order is exactly what the card renders — so an unmixed
    session reads A = correct on quiz after quiz (HKUDS/DeepTutor#1691). The
    shuffle runs after validation and echo stripping, so every contract
    invariant still holds on the payload that gets persisted: bodies stay
    unique, labels are re-issued positionally, and ``expected`` follows its
    body to the new label — the interactive card and the deterministic grader
    keep comparing the same representation.
    """
    if len(options) < 2:
        return options, expected
    expected_body = next(option["body"] for option in options if option["label"] == expected)
    shuffled = list(options)
    rng.shuffle(shuffled)
    remapped = [
        {"label": positional_label(index), "body": option["body"]}
        for index, option in enumerate(shuffled)
    ]
    new_expected = next(option["label"] for option in remapped if option["body"] == expected_body)
    return remapped, new_expected


async def _resolve_pending_choice(
    pending: PendingQuestion, turn_id: str
) -> tuple[dict[str, str], str]:
    """Resolve a pending choice question's ``({label: body}, expected_label)``.

    The persisted options are authoritative. For legacy paths that stored only
    ``["A", "B", ...]`` it recovers the real bodies from the turn's
    ``ask_user`` event. The expected answer is normalised to a stable label
    when it resolves, else left as registered.
    """
    options = pending.choice_map
    if not has_option_bodies(options):
        try:
            from deeptutor.services.session import get_sqlite_session_store

            options = await recover_options_from_turn(
                get_sqlite_session_store(), turn_id, pending.prompt
            )
        except Exception:
            logger.warning("Failed to recover legacy mastery choice options", exc_info=True)
            options = {}
    return options, resolve_answer(pending.expected_answer, options) or pending.expected_answer


#: So long the tutor waits for the question bank. The answer is saved in any case.
_QUESTION_BANK_SECONDS = 5.0
_question_bank_saves: set[asyncio.Task[None]] = set()


async def _save_to_question_bank(record: AssessmentRecord) -> None:
    """Save an answered question without keeping the tutor waiting for long."""
    from deeptutor.learning.assessment import record_assessment

    async def save() -> None:
        try:
            await record_assessment(record)
        except Exception:
            logger.warning(
                "Failed to sync mastery question %s to question bank for session %s",
                record.question_id,
                record.session_id,
                exc_info=True,
            )

    saving = asyncio.create_task(save())
    _question_bank_saves.add(saving)  # asyncio itself keeps no task alive.
    saving.add_done_callback(_question_bank_saves.discard)
    await asyncio.wait({saving}, timeout=_QUESTION_BANK_SECONDS)


async def _sync_mastery_attempt_to_question_bank(
    *,
    path_id: str,
    session_id: str,
    turn_id: str,
    pending: PendingQuestion,
    user_answer: str,
    is_correct: bool,
    choice_options: dict[str, str] | None = None,
    correct_answer: str | None = None,
    material_title: str = "",
    section_title: str = "",
    attempt_count: int = 1,
    hints_used: int = 0,
    confidence: float | None = None,
    response_time: float | None = None,
    quality: float | None = None,
    result: str = "",
) -> None:
    if not session_id:
        return
    from deeptutor.learning.assessment import AssessmentRecord, is_correct_to_result

    record = AssessmentRecord(
        session_id=session_id,
        turn_id=turn_id,
        question_id=pending.question_id,
        question=pending.prompt,
        question_type=_question_bank_type(pending.question_type),
        options=choice_options or pending.choice_map,
        correct_answer=correct_answer or pending.expected_answer,
        explanation=pending.explanation,
        difficulty=pending.difficulty,
        user_answer=user_answer,
        is_correct=is_correct,
        result=result or is_correct_to_result(is_correct),
        source="mastery_path",
        assessment_type="quiz",
        material_id=path_id,
        material_title=material_title,
        section_id=pending.knowledge_point_id,
        section_title=section_title,
        mastery_path_id=path_id,
        knowledge_point_id=pending.knowledge_point_id,
        attempt_count=attempt_count,
        hints_used=hints_used,
        confidence=confidence,
        response_time=response_time,
        quality=quality,
        visual_context=pending.visual_context,
    )
    await _save_to_question_bank(record)


async def _sync_qualitative_to_question_bank(
    *,
    path_id: str,
    session_id: str,
    turn_id: str,
    knowledge_point_id: str,
    knowledge_point_name: str,
    passed: bool,
    question: str,
    answer: str,
    answer_images: list[dict[str, str]] | None = None,
    reference: str = "",
    comment: str = "",
    material_title: str = "",
    quality: float | None = None,
) -> None:
    """Save an explanation the way the learner will meet it again in a review.

    That is the question they were asked, what they answered, and the tutor's
    reference and comment next to it.
    """
    if not session_id:
        return
    from deeptutor.learning.assessment import AssessmentRecord
    from deeptutor.services.practice.answers import explanation_question

    record = AssessmentRecord(
        session_id=session_id,
        turn_id=turn_id,
        question_id=f"qual:{knowledge_point_id}",
        question=question or explanation_question(knowledge_point_name),
        question_type="written",
        user_answer=answer,
        user_answer_images=answer_images or [],
        correct_answer=reference,
        explanation=comment,
        is_correct=passed,
        result="correct" if passed else "partial",
        source="mastery_path",
        assessment_type="qualitative",
        material_id=path_id,
        material_title=material_title,
        section_id=knowledge_point_id,
        section_title=knowledge_point_name,
        mastery_path_id=path_id,
        knowledge_point_id=knowledge_point_id,
        quality=1.0 if passed else 0.2 if quality is None else quality,
    )
    await _save_to_question_bank(record)


def _unreadable_choice_result(answer: str, options: dict[str, str]) -> ToolResult:
    """Ask for a definite choice rather than recording a guess as wrong."""
    shown = "; ".join(f"{label} = {body}" for label, body in options.items())
    blank = not str(answer or "").strip()
    return ToolResult(
        content=(
            (
                "The learner has not answered this question yet, so there is nothing to grade. "
                if blank
                else f"Could not tell which option {answer!r} picks, so it was NOT graded. "
            )
            + f"The options are: {shown}. Do NOT call mastery_grade again in this turn: "
            "mastery_grade always reads the learner's own message, not your answer argument. "
            "Ask the learner which one they choose (or call mastery_quiz to put the question "
            "back in front of them), or if they asked to skip or void the question, call "
            "mastery_skip_question or mastery_repair_question. Do not treat this as a wrong answer."
        ),
        success=False,
    )


MASTERY_CARD_TOOL_NAMES = CARD_TOOL_NAMES


async def _semantic_review(
    workspace_root: str,
    *,
    prompt: str,
    question_type: str,
    selection: object = None,
) -> str:
    """One small-model check for a locally suspicious stem. Returns missing info."""
    if not workspace_root or not prompt:
        return ""
    try:
        from deeptutor.services.llm import complete
        from deeptutor.services.llm.reasoning_params import SHORT_REPLY
        from deeptutor.services.llm.config import (
            get_scoped_llm_config,
            reset_scoped_llm_config,
            set_scoped_llm_config,
        )
        from deeptutor.services.model_selection.runtime import resolve_model_selection

        config = get_scoped_llm_config() or resolve_model_selection(selection)[0]
        token = set_scoped_llm_config(config)
        try:
            response = await complete(
                prompt=(
                    "题干：\n"
                    f"{prompt[:1500]}\n\n"
                    f"题型：{question_type}\n"
                    "只判断这个题干是否足以独立作答。"
                    '返回一行 JSON：{"sufficient":true/false,"missing":"缺少什么"}'
                ),
                system_prompt=(
                    "你是题目质量检查器。只输出 JSON，不解释，不生成题目。"
                ),
                **SHORT_REPLY,
            )
        finally:
            reset_scoped_llm_config(token)
        text = str(response or "").strip()
        start = text.find("{")
        end = text.rfind("}")
        data = json.loads(text[start : end + 1]) if start >= 0 and end > start else {}
        missing = str(data.get("missing") or "").strip()
        sufficient = bool(data.get("sufficient", True))
        entry = {
            "at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
            "question_type": question_type,
            "sufficient": sufficient,
            "missing": missing[:300],
        }
        root = Path(workspace_root) / ".deeptutor" / "data" / "reports"
        root.mkdir(parents=True, exist_ok=True)
        log_path = root / "question_semantic_reviews.json"
        try:
            entries = json.loads(log_path.read_text("utf-8"))
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        entries.append(entry)
        log_path.write_text(
            json.dumps(entries[-20:], ensure_ascii=False, indent=2), "utf-8"
        )
        return "" if sufficient else (missing or "题干信息不足")
    except Exception as error:
        logger.debug("semantic question review unavailable", exc_info=True)
        try:
            root = Path(workspace_root) / ".deeptutor" / "data" / "reports"
            root.mkdir(parents=True, exist_ok=True)
            log_path = root / "question_semantic_reviews.json"
            try:
                entries = json.loads(log_path.read_text("utf-8"))
                if not isinstance(entries, list):
                    entries = []
            except Exception:
                entries = []
            entries.append(
                {
                    "at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                    "question_type": question_type,
                    "status": "unavailable",
                    "error": str(error)[:200],
                }
            )
            log_path.write_text(
                json.dumps(entries[-20:], ensure_ascii=False, indent=2), "utf-8"
            )
        except Exception:
            pass
        return ""


def _answer_misses_the_excerpts(
    kwargs: dict[str, Any],
    progress: LearningProgress | None,
    kp_id: str,
    options: list[dict[str, str]],
    expected: str,
) -> bool:
    """Whether to send a choice question back once for ignoring the textbook.

    Once per turn and never for the server's own card: comparing words cannot
    tell a wrong key from a correct one the excerpts phrase differently, so it
    may ask for a second look but must not leave the learner without a card. A
    procedure's answer is worked out, not quoted, and is not compared at all.
    """
    excerpts = str(kwargs.get("_mastery_lesson_excerpts") or "")
    state = kwargs.get("_mastery_loop_state")
    if (
        not excerpts
        or kwargs.get("_mastery_fallback")
        or not isinstance(state, dict)
        or state.get("excerpt_check_used")
    ):
        return False
    kp = find_knowledge_point(progress, kp_id)[0] if progress is not None else None
    if kp is not None and kp.type == KnowledgeType.PROCEDURE:
        return False
    from deeptutor.learning.lesson_brief import answer_is_worded, answer_supported_by_brief

    body = next((str(o.get("body") or "") for o in options if o.get("label") == expected), "")
    if not answer_is_worded(body, excerpts) or answer_supported_by_brief(body, excerpts):
        return False
    state["excerpt_check_used"] = True
    return True


def _follow_path(kwargs: dict[str, Any], progress: LearningProgress) -> tuple[Any, str]:
    """Point the rest of the turn at the step *progress* is on now.

    For every tool that moves the path. Returns the next step and what to tell
    the tutor to do about it.
    """
    refresh = kwargs.get("_refresh_turn_policy")
    if callable(refresh):
        control = refresh(progress)
    else:
        from deeptutor.learning.mastery_policy import resolve_mastery_policy

        control = resolve_mastery_policy(progress, mode=_mode_of(kwargs))
    step = next_step(progress, mode=control.mode)
    return step, next_action(
        control,
        objective_id=step.knowledge_point_id,
        objective_name=step.knowledge_point_name,
    )


def _not_this_step(what: str, control: Any) -> ToolResult:
    """Refuse a card the current step does not ask for, naming the one it does."""
    return ToolResult(
        content=f"{what} is not the current step ({control.state_id}). {next_action(control)}",
        success=False,
    )


def _next_kp_refusal(kwargs: dict[str, Any], tool: str) -> ToolResult | None:
    if str(kwargs.get("_mastery_session_mode") or "").strip().lower() == "review":
        return None
    required = str(kwargs.get("_mastery_next_kp_id") or "")
    loop_state = kwargs.get("_mastery_loop_state")
    if isinstance(loop_state, dict) and loop_state.get("next_kp_required"):
        required = str(loop_state.get("next_kp_required") or required)
    kp_id = str(kwargs.get("knowledge_point_id") or "").strip()
    if not required or not kp_id or kp_id == required:
        return None
    if isinstance(loop_state, dict):
        # The step still wants its card; what is written on this one is no use to it.
        loop_state["card_sent_back"] = tool
    return ToolResult(
        content=(
            f"{tool} targets {kp_id!r}, but mastery_status says the only next "
            f"objective is {required!r}. Call mastery_status and work that "
            "objective; do not switch knowledge points."
        ),
        success=False,
    )


def _record_contract_rejection(
    kwargs: dict[str, Any],
    contract: Any,
    *,
    question_type: str,
) -> str:
    """Log a refused question for the audit scripts; what to tell the model."""
    from deeptutor.learning.question_contract import (
        record_rejection,
        record_validation,
    )

    workspace = str(kwargs.get("_workspace_root") or "")
    issue = contract.issues[0]
    record_rejection(
        workspace,
        question_type=question_type,
        code=issue.code,
        message=issue.message,
    )
    record_validation(
        workspace,
        question_type=question_type,
        ok=False,
        code=issue.code,
    )
    return f"Question rejected by the quality contract: {contract.reason()} Rewrite it once."


def _replayed_explanation_result(kwargs: dict[str, Any]) -> ToolResult:
    loop_state = kwargs.get("_mastery_loop_state")
    existing = (
        loop_state.get("mastery_explain_payload")
        if isinstance(loop_state, dict)
        else None
    )
    if isinstance(existing, dict) and existing.get("prompt"):
        return ToolResult(
            content=(
                "The explanation card is already on screen; this call did not "
                "pose a second one. Do not tell the learner the card failed to send."
            ),
            metadata={"mastery_explain": existing},
        )
    return ToolResult(
        content="An explanation card was already posed this turn; do not call mastery_explain again.",
        success=False,
    )


def _card_already_result(kwargs: dict[str, Any]) -> ToolResult | None:
    if not kwargs.get("_mastery_card_already"):
        return None
    return ToolResult(
        content=(
            "A mastery card is already open for this turn; no second card was "
            "created. Wait for the learner's answer instead of posing again."
        ),
        success=True,
    )


def _json_result(payload: dict[str, Any], *, meta_key: str, success: bool = True) -> ToolResult:
    return ToolResult(
        content=json.dumps(payload, ensure_ascii=False),
        success=success,
        metadata={meta_key: payload},
    )


def _no_path_result() -> ToolResult:
    return ToolResult(
        content="No mastery path is active on this turn; mastery tools are unavailable.",
        success=False,
    )


def _load_path(service: LearningService, path_id: str) -> LearningProgress | None:
    """Read a path, or ``None`` when it does not exist yet.

    Reading must not create. ``get_or_create`` is the right entry point for
    building, but as a read it manufactures an empty path — and the id it
    manufactures under is usually the conversation's own scratch id, which is
    how a chat that merely *asked* about its progress left an empty path behind
    each time (#909).
    """
    return service.store.load(path_id)


def _source_revision(service: Any, path_id: str, progress: LearningProgress, kp_id: str) -> str:
    """Hash the topic sources that ground this objective."""
    try:
        topic = service.store.get_topic(path_id, progress=progress)
        kp, _, _ = find_knowledge_point(progress, kp_id)
        source_ids = set(getattr(kp, "topic_source_ids", []) or []) if kp else set()
        rows = [
            {
                "id": source.id,
                "label": source.label,
                "excerpt": source.excerpt,
            }
            for source in getattr(topic, "sources", [])
            if not source_ids or source.id in source_ids
        ]
        raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    except Exception:
        logger.debug("source revision unavailable", exc_info=True)
        return ""


def _teaching_cache_key(
    progress: LearningProgress, kp_id: str, source_revision: str = ""
) -> str:
    """Stable cache key: objective definition, not mutable progress state."""
    kp, module_id, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        return ""
    payload = {
        "module": module_id,
        "id": kp.id,
        "name": kp.name,
        "type": getattr(getattr(kp, "type", None), "value", getattr(kp, "type", "")),
        "prerequisites": list(getattr(kp, "prerequisite_ids", []) or []),
        "sources": list(getattr(kp, "topic_source_ids", []) or []),
        "source_revision": source_revision,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _compact_status_map(map_payload: dict[str, Any], focus_kp_id: str) -> dict[str, Any]:
    """Module totals plus only the current module's objectives."""
    modules = []
    for module in map_payload.get("modules", []):
        points = []
        for point in module.get("knowledge_points", []):
            row = {
                "id": point.get("id", ""),
                "name": point.get("name", ""),
                "type": point.get("type", ""),
                "status": point.get("status", ""),
                "mastery": point.get("mastery", 0),
            }
            prerequisites = point.get("prerequisite_ids") or []
            if prerequisites:
                row["prerequisite_ids"] = prerequisites
            if point.get("deferred"):
                row["deferred"] = True
            points.append(row)
        summary = {
            "id": module.get("id", ""),
            "name": module.get("name", ""),
            "mastered": module.get("mastered", 0),
            "total": module.get("total", 0),
        }
        if any(
            point["id"] == focus_kp_id or point["id"].endswith(f"_{focus_kp_id}")
            for point in points
        ):
            summary["knowledge_points"] = points
        modules.append(summary)
    return {
        "counts": map_payload.get("counts", {}),
        "due_reviews": map_payload.get("due_reviews", 0),
        "complete": map_payload.get("complete", False),
        "modules": modules,
    }


def _compact_status_extras(
    progress: LearningProgress, focus_kp_id: str
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """Keep only non-default stages and non-empty visuals for one module."""
    stages = {
        kp.id: learning_stage(progress, kp.id)
        for module in progress.modules
        for kp in module.knowledge_points
    }
    focus_full = next(
        (
            key
            for key in stages
            if key == focus_kp_id or key.endswith(f"_{focus_kp_id}")
        ),
        focus_kp_id,
    )
    module_prefix = focus_full.rsplit("_kp", 1)[0] if "_kp" in focus_full else ""
    stages = {
        key: value
        for key, value in stages.items()
        if value not in ("", "not_started", "new", "not_yet_covered")
        and (not module_prefix or key.startswith(f"{module_prefix}_kp"))
    }
    visuals = {}
    for module in progress.modules:
        for kp in module.knowledge_points:
            if module_prefix and not kp.id.startswith(f"{module_prefix}_kp"):
                continue
            required = kp.required_visual_tasks
            demonstrated = visual_achievements(progress, kp.id)
            if required or demonstrated:
                visuals[kp.id] = {"required": required, "demonstrated": demonstrated}
    return stages, visuals


def _profile_status(progress: LearningProgress | None) -> dict[str, Any]:
    """The learner profile, and whether intake still has to happen.

    Returned by ``mastery_status`` on every round rather than injected once at
    build time. A profile that only reached the outline generator would be
    forgotten by the thirtieth knowledge point — which is exactly the failure
    intake exists to prevent.
    """
    profile = getattr(progress, "learner_profile", None) if progress is not None else None
    if profile is None or profile.is_empty():
        return {
            "learner_profile": None,
            "intake_needed": True,
            "intake_instruction": (
                "This learner has not been asked about themselves yet. Before "
                "designing the outline, ask what they can already do, what "
                "'done' looks like for them, how much time they have, and how "
                "they want it taught — then record the answers with "
                "mastery_profile. Ask only what neither the materials nor "
                "the learner's own goal tells you. A goal that says they never "
                "learned this, or what they want to be able to do, has already "
                "answered that question: record it and do not ask it again. "
                "Give every question two to four short options to click."
            ),
        }
    return {
        "learner_profile": {
            "prior_knowledge": profile.prior_knowledge,
            "target_level": profile.target_level,
            "time_budget": profile.time_budget,
            "preferences": profile.preferences,
            "teaching_strategy": profile.teaching_strategy,
            "notes": profile.notes,
        },
        "intake_needed": False,
    }


def _mode_instructions(mode: str) -> str:
    """The prompt block for *mode*, to be handed back inside a tool result.

    The system prompt above the loop was assembled before the turn's first
    round and still frames the mode the turn opened in, so a mid-turn switch
    has to carry its own framing down. Empty on any lookup failure: a mode
    change that lost its wording is still a mode change, and the tools have
    already stopped refusing.
    """
    try:
        from deeptutor.services.prompt import get_prompt_manager
        from deeptutor.services.settings.interface_settings import get_response_language

        pack = (
            get_prompt_manager().load_prompts(
                module_name="mastery",
                agent_name="mastery_loop",
                language=get_response_language(default="en"),
            )
            or {}
        )
    except Exception:
        logger.debug("mastery_mode: prompt pack unreadable", exc_info=True)
        return ""
    section = pack.get("session")
    if not isinstance(section, dict):
        return ""
    return str(section.get(mode) or "").strip()


def _mode_of(kwargs: dict[str, Any]) -> str:
    """The mode this turn is in, as the loop capability injected it."""
    return normalize_mode(kwargs.get("_mastery_session_mode"))


def _wrong_mode_result(tool_name: str, kwargs: dict[str, Any]) -> ToolResult | None:
    """Refuse a tool that does not belong to this conversation's mode.

    Checked here rather than by withholding the tool at mount time, because a
    mode can change inside a turn and a turn's tool schemas cannot — see
    :mod:`deeptutor.capabilities.mastery.mode`. The learner-facing guarantee is
    the same either way: the engine refuses, so an outline sitting cannot
    examine them and a lesson cannot replace their course.
    """
    # The RAW value, never ``_mode_of``: normalising first would turn "this
    # conversation never recorded a mode" into "study", and every pre-modes
    # conversation would lose ``mastery_build`` it has always been able to call.
    raw = kwargs.get("_mastery_session_mode")
    if tool_is_allowed(tool_name, raw):
        return None
    return ToolResult(content=wrong_mode_message(tool_name, raw), success=False)


def _no_built_path_result(tool: str) -> ToolResult:
    return ToolResult(
        content=(
            f"This goal has no outline yet, so {tool} has nothing to act on. Design "
            "the outline with the learner and create it with mastery_build. To "
            f"continue a different goal, {OPEN_OTHER_GOAL}."
        ),
        success=False,
    )


#: How the learner reaches another goal. No tool moves a running conversation
#: onto one: its materials and its history belong to the goal it was opened for.
OPEN_OTHER_GOAL = (
    "the learner opens it from the Learning goals page (学习目标 in the Chinese interface)"
)


async def _unbuilt_status_message(
    service: LearningService,
    active_path_id: str,
    topic: Any | None = None,
    name: str = "",
) -> str:
    """What to tell the model when the active path has no objectives.

    Two situations look identical from the map and are opposites in fact.

    A conversation may have resolved to its own **scratch** id while the
    learner's courses live elsewhere. Telling it to build unconditionally is
    what made the tutor answer "no mastery path has been built yet, let me
    create one" to a learner who had several (#909), so those are mentioned
    first — and *which* of them is the learner's to say, because guessing files
    their conversation under a course they never opened.

    Or the conversation may be on a **goal the learner just created**, which
    has a name, a stated goal and chosen materials, and deliberately has no
    outline because designing it is what this conversation is for. Reading that
    as "not on a path" is what made the tutor ignore the goal it was standing
    in and ask the learner to pick from the five they had built before. A
    created goal states a ``goal``; a scratch path never does.
    """
    goal_text = str(getattr(getattr(topic, "metadata", None), "goal", "") or "").strip()
    if goal_text:
        return (
            f"This conversation is on the mastery goal {name or active_path_id!r}, which the learner "
            "created and which has no outline yet. Designing that outline is what "
            "this conversation is for — it is a first draft, not an edit of "
            f"something they already agreed to. In their own words they want: "
            f"{goal_text!r}. The materials they chose for it are listed under "
            "[Topic Materials]; all of them are in play. Do NOT offer to switch to "
            "another goal and do NOT ask which course they mean — they are already "
            "in this one. Ask what no material can tell you, get the notes on all "
            "of the materials with mastery_materials, then call mastery_build."
        )
    overviews = await asyncio.to_thread(service.list_path_overviews)
    elsewhere = [
        overview
        for overview in overviews
        if overview["objectives"] > 0 and overview["path_id"] != active_path_id
    ]
    if not elsewhere:
        return (
            "No mastery path has been built yet. Design one from the notes on the "
            "learner's materials (mastery_materials) and call mastery_build."
        )
    if len(elsewhere) == 1:
        return (
            "This conversation is not on a built path, but the learner has one "
            f"built elsewhere. mastery_paths names it. To continue it, {OPEN_OTHER_GOAL}. "
            "Only call mastery_build if they want a new path here."
        )
    return (
        f"This conversation is not on a built path, but the learner already has "
        f"{len(elsewhere)} built elsewhere. mastery_paths names them. Ask which one "
        f"they mean — do not pick for them. To continue one, {OPEN_OTHER_GOAL}. Only "
        "call mastery_build if they want a new path here."
    )


class MasteryStatusTool(BaseTool):
    """Read current state, or refresh a current-turn runtime snapshot."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_status",
            description=(
                "Read the learner's mastery path: the next objective to work on "
                "(decided by a hard mastery gate), any question awaiting an "
                "answer, due reviews, and a map of every objective's status "
                "(new / learning / mastered). Use the current-turn runtime snapshot "
                "when supplied; otherwise call this FIRST. Refresh after changing "
                "the path, mode, outline, or progress when updated state is needed. "
                "Never guess the next objective or reuse an earlier turn's snapshot."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        service = _new_service()
        progress = _load_path(service, path_id)
        # Which goal this is, in the learner's own words. The tutor had no way
        # to see it before: the map carries a name, and the sentence the
        # learner actually wrote when they created the goal lived only in the
        # dashboard — so a conversation standing inside a brand-new goal read
        # as a conversation standing nowhere.
        topic = (
            await asyncio.to_thread(service.store.get_topic, path_id, progress=progress)
            if progress is not None
            else None
        )
        identity = {
            "path_id": path_id,
            "path_name": path_display_name(progress) if progress is not None else "",
            "goal": str(getattr(getattr(topic, "metadata", None), "goal", "") or ""),
            "sources": [
                {
                    "id": source.id,
                    "kind": source.kind.value,
                    "label": source.label,
                    "available": source.available,
                }
                for source in getattr(topic, "sources", [])
                if source.kind != TopicSourceKind.GOAL
            ],
        }
        if progress is None or not any(module.knowledge_points for module in progress.modules):
            return _json_result(
                {
                    "status": "empty",
                    "path_revision": progress.version if progress is not None else 0,
                    **identity,
                    "message": await _unbuilt_status_message(
                        service, path_id, topic, identity["path_name"]
                    ),
                    **_profile_status(progress),
                },
                meta_key="mastery_status",
            )
        from deeptutor.learning.token_ab import cohort_for, record_status

        cohort = cohort_for(str(kwargs.get("_session_id") or path_id))
        next_item = next_step(progress, mode=_mode_of(kwargs))
        next_kp_id = str(getattr(next_item, "knowledge_point_id", "") or "")
        if next_kp_id:
            loop_state = kwargs.get("_mastery_loop_state")
            if isinstance(loop_state, dict):
                loop_state["next_kp_required"] = next_kp_id
            session_id = _resolve_session_id(kwargs)
            if session_id:
                from deeptutor.capabilities.mastery.binding import remember_next_kp

                await remember_next_kp(session_id, next_kp_id)
        control = kwargs.get("_mastery_policy") or build_control_state(
            progress,
            mode=normalize_mode(kwargs.get("_mastery_session_mode")),
            summary_ack=bool(kwargs.get("_mastery_summary_ack")),
        )
        if control.state_id == "assess":
            # Only once an explanation card is out. A concept that is merely
            # under way has nothing to assess yet.
            loop_state = kwargs.get("_mastery_loop_state")
            if isinstance(loop_state, dict):
                loop_state["status_assess_required"] = control.objective_id or next_kp_id
            session_id = _resolve_session_id(kwargs)
            if session_id:
                from deeptutor.capabilities.mastery.binding import remember_pending_assess

                await remember_pending_assess(session_id, "status")
        map_payload = map_summary(progress)
        payload = {
            "status": "active",
            "path_revision": progress.version,
            **identity,
            "control": control.to_dict(),
            "mode": normalize_mode(kwargs.get("_mastery_session_mode")),
            "next": next_item.to_dict(),
            "do_next": next_action(
                control,
                objective_id=next_kp_id,
                objective_name=next_item.knowledge_point_name,
            ),
            "map": _compact_status_map(
                map_payload, next_item.knowledge_point_id
            ),
            **_profile_status(progress),
            "optimization_cohort": cohort,
        }
        if cohort == "control":
            payload["learning_stages"] = {
                kp.id: learning_stage(progress, kp.id)
                for module in progress.modules
                for kp in module.knowledge_points
            }
            payload["visual_requirements"] = {
                kp.id: {
                    "required": kp.required_visual_tasks,
                    "demonstrated": visual_achievements(progress, kp.id),
                }
                for module in progress.modules
                for kp in module.knowledge_points
            }
        else:
            compact_stages, compact_visuals = _compact_status_extras(
                progress, next_item.knowledge_point_id
            )
            if compact_stages:
                payload["learning_stages"] = compact_stages
            if compact_visuals:
                payload["visual_requirements"] = compact_visuals
        interaction = service.store.get_active_interaction(path_id)
        if interaction is not None:
            pending_interaction = {
                "question_id": interaction.interaction_id,
                "status": interaction.status.value,
            }
            if interaction.status == InteractionStatus.ANSWERED:
                # The answer is learner-authored state, not the hidden answer
                # key. Returning it lets a restart grade rather than ask twice.
                pending_interaction["learner_answer"] = interaction.user_answer
            else:
                # The card is not the only way in. A learner often answers the
                # question in the composer — that reply never reaches the
                # interaction, so without this the tutor re-posed the same
                # question forever and the path stalled on answer_pending.
                pending_interaction["instruction"] = (
                    "A question is already open. If the learner has answered it "
                    "anywhere in this conversation — on the card or in an ordinary "
                    "message — call mastery_grade with their answer and this "
                    "question_id. If they asked you something instead, answer that "
                    "first and leave the question open: it stays on their card. "
                    "Call mastery_quiz only when they want a different question; that "
                    "drops this one ungraded and poses the one you pass."
                )
            payload["pending_interaction"] = pending_interaction
        result = _json_result(payload, meta_key="mastery_status")
        record_status(cohort, result.content)
        return result


class MasteryNoteExplainedTool(BaseTool):
    """Record teaching without pretending that explanation is an assessment."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_note_explained",
            description="After explaining an objective at the requested level, record what was taught. This does not assess, grant mastery or schedule a review. Respect explanation-only requests; a quiz is optional until the learner wants practice.",
            parameters=[
                ToolParameter(
                    name="knowledge_point_id",
                    type="string",
                    description="Exact objective ID from mastery_status.",
                ),
                ToolParameter(
                    name="summary",
                    type="string",
                    description="What was actually explained, including prerequisites and source limitations.",
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_note_explained", kwargs)
        if refusal is not None:
            return refusal
        loop_state = kwargs.get("_mastery_loop_state")
        handoff = bool(kwargs.get("_mastery_review_handoff")) or (
            isinstance(loop_state, dict) and loop_state.get("review_handoff_pending")
        )
        if handoff:
            return ToolResult(
                content=(
                    "Review just handed the learner to study. Use mastery_explain "
                    "for this first teaching card so the explanation is visible; "
                    "mastery_note_explained only records prose."
                ),
                success=False,
            )
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        kp_id = str(kwargs.get("knowledge_point_id") or "")
        summary = str(kwargs.get("summary") or "").strip()[:2000]
        if not summary:
            return ToolResult(content="A teaching summary is required.", success=False)
        service = _new_service()
        if _load_path(service, path_id) is None:
            return _no_built_path_result("mastery_note_explained")

        def note(tx):
            import time

            if find_knowledge_point(tx.progress, kp_id)[0] is None:
                raise ValueError("Unknown objective; refresh mastery_status.")
            tx.progress.explained_objectives[kp_id] = {
                "summary": summary,
                "timestamp": time.time(),
                "session_id": _resolve_session_id(kwargs),
                "turn_id": _resolve_turn_id(kwargs),
            }
            tx.emit("objective.explained", {"knowledge_point_id": kp_id, "summary": summary})

        try:
            await asyncio.to_thread(service.store.mutate, path_id, note)
        except (ValueError, FileNotFoundError) as exc:
            return ToolResult(content=str(exc), success=False)
        session_id = _resolve_session_id(kwargs)
        if session_id:
            from deeptutor.capabilities.mastery.binding import remember_review_handoff

            await remember_review_handoff(session_id, False)
        loop_state = kwargs.get("_mastery_loop_state")
        if isinstance(loop_state, dict):
            loop_state["review_handoff_explained"] = True
        return _json_result(
            {"knowledge_point_id": kp_id, "stage": "explained", "mastery_credit": False},
            meta_key="mastery_note_explained",
        )


class MasteryQuizTool(BaseTool):
    """Register an objective-type question; the engine holds the answer."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_quiz",
            description=(
                "Pose a question for a MEMORY or PROCEDURE objective. This one "
                "call registers the expected answer with the engine (so grading "
                "is deterministic and you never re-state the answer later) AND "
                "puts the question in front of the learner on its own answer "
                "card — do not call ask_user for it. THE TURN ENDS HERE: unlike "
                "ask_user, this does not wait for a reply inside your turn, so "
                "call it last and plan nothing after it. Their answer arrives as "
                "the next message and you grade it on the next turn with "
                "mastery_grade. For CONCEPT / DESIGN objectives use "
                "mastery_assess instead. Visible assistant text must be "
                "learner-facing: keep objective selection, expected-answer "
                "judgment, and Pose/Next/Ask notes in reasoning, not in the answer."
            ),
            parameters=[
                ToolParameter(
                    name="visual",
                    type="object",
                    required=False,
                    sensitive=True,
                    description="Optional source-grounded task: {task: identification|relationship|table_graph|comparison, sources:[{kb_name, asset_id OR source_path/page, source_hash?, region?}], reference_quote, accepted_answers: verified equivalent terms (including other languages), key_status: verified|unverified, answer_cues: none|visible|unverified, hints_used}. Retrieve and inspect original pixels first. reference_quote and expected_answer must use the source-grounded canonical terminology; accepted_answers may add verified translations for learner replies. Uncertain or conflicting keys stay ungraded. Visible or unknown cues mean guided practice, not independent mastery. Do not invent masks or regions.",
                ),
                ToolParameter(
                    name="knowledge_point_id",
                    type="string",
                    description="Objective id from mastery_status (verbatim).",
                ),
                ToolParameter(
                    name="question",
                    type="string",
                    description=(
                        "The question stem shown to the learner — the ask only. "
                        "For a choice question do NOT list the options here: the "
                        "card renders 'options' as its own labelled, clickable "
                        "list, so a stem that repeats them shows every choice "
                        "twice. Naming one option to ask about it is fine."
                        " Ask for a case whose answer the learner has not just seen: "
                        "other numbers or another situation than in the lesson's "
                        "example, a drill or an earlier question."
                        " Make the stem self-contained for later practice: include "
                        "all required code, data, scenario details and diagrams "
                        "(Markdown or Mermaid). Do not refer only to a figure or "
                        "example in an earlier message."
                    ),
                ),
                ToolParameter(
                    name="lead_in",
                    type="string",
                    description=(
                        "The only learner-facing sentence that introduces this question. "
                        "At most 500 characters, inline prose only: no newlines, headings, "
                        "lists, quotes or code blocks. Put planning and answer-key notes in "
                        "reasoning, never here; do not add any other assistant prose in this turn."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="teaching_text",
                    type="string",
                    description=(
                        "Optional learner-facing teaching for this quiz turn. Markdown is allowed "
                        "(headings, lists, tables, formulas), up to 20,000 characters. Put the "
                        "actual lesson here; do not include planning notes such as due_reviews, "
                        "Next:, Ask:, Correct, or Pose. Do not write any free assistant prose. "
                        "If this objective was already taught at the same revision, omit this "
                        "field and the engine reuses the cached lesson. The lesson stands above "
                        "the question the first time, and that answer does not count towards the "
                        "gate; afterwards it is shown once the question is answered."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="expected_answer",
                    type="string",
                    description="The correct answer, used only server-side for grading. For choice questions, pass the exact full body text of the correct option, never its letter. For a question answered in writing, pass what a full answer has to say and nothing the question does not ask for: the reply is judged by its meaning against it.",
                    # The learner is looking at this question, and the trace
                    # that records the call is theirs to expand.
                    sensitive=True,
                ),
                ToolParameter(
                    name="question_type",
                    type="string",
                    description=(
                        "'choice' (one option is right), 'short' (a term, number or "
                        "phrase) or 'open' (the learner explains in sentences). When "
                        "omitted, options infer 'choice'; otherwise the default is 'short'."
                    ),
                    required=False,
                    default="short",
                    enum=list(_QUESTION_TYPES),
                ),
                ToolParameter(
                    name="options",
                    type="array",
                    description=(
                        "The choices in label order, as "
                        "{'label': 'A', 'body': 'the full answer text'} objects; "
                        "passing options infers question_type='choice' when the "
                        "type is omitted. Labels run A, B, C…, one option each. "
                        "Every option needs its own 'body': the card renders the "
                        "label itself, so a label with no answer text leaves the "
                        "learner nothing to read, and two options with the same "
                        "body are unanswerable. Never pass options for "
                        "'short'/'open'."
                    ),
                    required=False,
                    items={
                        "type": "object",
                        "properties": {
                            "label": {
                                "type": "string",
                                "description": "A, B, C… in order, one per option.",
                            },
                            "body": {
                                "type": "string",
                                "description": "The answer text this choice offers.",
                            },
                        },
                        "required": ["label", "body"],
                    },
                ),
                ToolParameter(
                    name="explanation",
                    type="string",
                    description=(
                        "Why the expected answer is right, in one or two sentences. "
                        "Held server-side like expected_answer — never shown on the "
                        "card the learner is answering — and saved with the attempt "
                        "so a wrong answer is reviewable later in their question "
                        "bank instead of being just a score."
                    ),
                    required=False,
                    # Withheld from the trace for the same reason as
                    # expected_answer: it names the right answer.
                    sensitive=True,
                ),
                ToolParameter(
                    name="difficulty",
                    type="string",
                    description=(
                        "How hard this question is for this learner right now. "
                        "Shown as a badge when they review the attempt later."
                    ),
                    required=False,
                    enum=list(_DIFFICULTIES),
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_quiz", kwargs)
        if refusal is not None:
            return refusal
        next_refusal = _next_kp_refusal(kwargs, "mastery_quiz")
        if next_refusal is not None:
            return next_refusal
        already = _card_already_result(kwargs)
        if already is not None:
            return already
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        kp_id = str(kwargs.get("knowledge_point_id") or "").strip()
        progress = _load_path(_new_service(), path_id)
        gate_error = _next_gate_error(
            progress,
            kp_id,
            str(kwargs.get("_mastery_session_mode") or "").strip().lower(),
        ) if progress is not None else None
        if gate_error:
            return ToolResult(content=gate_error, success=False)
        question = str(kwargs.get("question") or "").strip()
        expected = str(kwargs.get("expected_answer") or "").strip()
        if not kp_id or not question or not expected:
            return await _quiz_contract_rejection(
                kwargs,
                "mastery_quiz needs knowledge_point_id, question, and expected_answer.",
                code="missing-fields",
                field="question" if not question else ("expected_answer" if not expected else "knowledge_point_id"),
            )
        try:
            q_type, options, expected = _normalize_quiz_contract(
                kwargs.get("question_type"), kwargs.get("options"), expected
            )
        except ValueError as exc:
            return await _quiz_contract_rejection(kwargs, str(exc))
        if q_type == "choice":
            shape_error = choice_shape_error(options, expected)
            if shape_error:
                return await _quiz_contract_rejection(kwargs, shape_error)
        key_error = _key_consistency_error(expected, options, str(kwargs.get("explanation") or ""))
        if key_error:
            return await _quiz_contract_rejection(kwargs, key_error)
        contract_error = review_card_contract_error(
            q_type, expected, str(kwargs.get("_mastery_session_mode") or "")
        )
        if contract_error:
            return await _quiz_contract_rejection(kwargs, contract_error)
        if q_type == "choice":
            from deeptutor.learning.question_contract import (
                record_rejection,
                record_validation,
                validate_question,
            )

            contract = validate_question(
                prompt=question,
                question_type="choice",
                options=options,
                expected=expected,
            )
            soft_only = bool(contract.issues) and all(
                issue.code in _SOFT_CONTRACT_CODES for issue in contract.issues
            )
            if not contract.ok and not (kwargs.get("_mastery_fallback") and soft_only):
                issue = contract.issues[0]
                workspace = str(kwargs.get("_workspace_root") or "")
                record_rejection(
                    workspace,
                    question_type="choice",
                    code=issue.code,
                    message=issue.message,
                )
                record_validation(
                    workspace, question_type="choice", ok=False, code=issue.code
                )
                return await _quiz_contract_rejection(
                    kwargs,
                    f"Question rejected by the quality contract: {contract.reason()} "
                    "Rewrite it with the same objective.",
                    code=f"quality:{issue.code}",
                    field="question" if not issue.code.startswith("choice") else "options",
                    recorded=True,
                )
            if _answer_misses_the_excerpts(kwargs, progress, kp_id, options, expected):
                return await _quiz_contract_rejection(
                    kwargs,
                    "Nothing in the keyed answer appears in this turn's textbook "
                    "excerpts. If the excerpts cover this objective, pose a question "
                    "whose correct option comes from them. If they do not, call "
                    "mastery_quiz again and say in 'explanation' that the answer is "
                    "not from the textbook.",
                )
            record_validation(
                str(kwargs.get("_workspace_root") or ""),
                question_type="choice",
                ok=True,
            )
        lead_in, lead_in_error = _normalize_lead_in(kwargs.get("lead_in"))
        if lead_in_error:
            return await _quiz_contract_rejection(kwargs, lead_in_error)
        teaching_text, teaching_error = _normalize_teaching_text(kwargs.get("teaching_text"))
        if teaching_error:
            return await _quiz_contract_rejection(kwargs, teaching_error)
        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None:
            return _no_built_path_result("mastery_quiz")
        cache = getattr(progress, "teaching_cache", None) or {}
        cached = cache.get(kp_id) if isinstance(cache, dict) else None
        source_revision = _source_revision(service, path_id, progress, kp_id)
        source_key = _teaching_cache_key(progress, kp_id, source_revision)
        if (
            not teaching_text
            and isinstance(cached, dict)
            and source_key
            and str(cached.get("source_key") or "") == source_key
        ):
            teaching_text = str(cached.get("text") or "")
        if _mode_of(kwargs) != "review" and lesson_owed(progress, kp_id):
            kwargs["_mastery_wants_teaching"] = True
        left_out = _lesson_left_out(kwargs, teaching_text, "mastery_quiz")
        if left_out is not None:
            return left_out
        # The lesson usually states the answer. Once it has been shown, it waits
        # until the question is answered, unless the learner asks for it again.
        # The diagnosis asks what they know without it.
        shown_before = isinstance(cached, dict) and cached.get("source_key") == source_key
        diagnosing = asked_in_diagnostic(progress, kp_id)
        lesson_after = (shown_before or diagnosing) and not kwargs.get("_mastery_wants_teaching")
        if teaching_text:
            await _remember_lesson(service, path_id, kp_id, source_key, teaching_text)
            progress = _load_path(service, path_id)
            if progress is None:
                return _no_built_path_result("mastery_quiz")
        source_footer = _source_note(kwargs, teaching_text)
        workspace_root = str(kwargs.get("_workspace_root") or "").strip()
        glossary_warnings: list[dict[str, str]] = []
        glossary_scope = ""
        if workspace_root:
            from deeptutor.learning.question_card import glossary_warnings as find_glossary_warnings
            glossary_warnings, glossary_scope = find_glossary_warnings(
                workspace_root, [teaching_text, question, *[str(o.get("body") or "") for o in options]],
            )

        question, echoed_options = strip_echoed_options(
            question, {option["label"]: option["body"] for option in options}
        )

        if q_type == "choice":
            original_options = list(options)
            options, expected = _shuffle_choice_options(options, expected, random.Random())
            label_map = {
                old["label"]: next(
                    new["label"] for new in options if new["body"] == old["body"]
                )
                for old in original_options
            }
            question = _remap_option_label_mentions(question, label_map)
            explanation_text = _remap_option_label_mentions(
                str(kwargs.get("explanation") or ""), label_map
            )
        else:
            explanation_text = str(kwargs.get("explanation") or "")

        control = kwargs.get("_mastery_policy") or build_control_state(
            progress,
            mode=normalize_mode(kwargs.get("_mastery_session_mode")),
        )
        if control.pending_action != "quiz":
            return _not_this_step("A question card", control)
        open_interaction = service.store.get_active_interaction(path_id)
        if _holds_ungraded_answer(open_interaction):
            return ToolResult(
                content=(
                    "The learner already answered the open question and it has not been graded. "
                    f"Call mastery_grade with question_id={open_interaction.interaction_id!r} "
                    "first; posing another question now would throw their answer away."
                ),
                success=False,
            )
        previous = progress.pending_question or getattr(open_interaction, "question", None)
        if progress.pending_question is not None or open_interaction is not None:
            # A new quiz is a deliberate move to the next question. Drop the
            # stale card here instead of forcing the model to spend a round on
            # a failed quiz -> skip -> quiz sequence.
            service.abandon_active_question(path_id, replaced=True)
            progress = _load_path(service, path_id)
            if progress is None:
                return _no_built_path_result("mastery_quiz")
        focus_id = str(getattr(progress, "focus_objective_id", "") or "")
        focus_reason = str(getattr(progress, "focus_reason", "") or "")
        reviewing = normalize_mode(kwargs.get("_mastery_session_mode")) == "review"
        if (
            focus_id
            and focus_id != kp_id
            and (focus_reason == "wrong_answer" or focus_reason == "review_selected" and not reviewing)
        ):
            # The learner moved on to a different objective, or went back to the
            # lessons without answering the review they had clicked. Neither
            # may remain pinned: a pinned review refused every later question.
            service.clear_focus(path_id)
        elif focus_reason == "review_selected" and focus_id and kp_id != focus_id:
            focus_kp, _, _ = find_knowledge_point(progress, focus_id)
            focus_name = getattr(focus_kp, "name", "") if focus_kp is not None else focus_id
            return ToolResult(
                content=(
                    "This review is pinned to "
                    f"「{focus_name}」 ({focus_id}). The question you submitted targets "
                    f"{kp_id}, so it was not posed. Rewrite it for the pinned objective."
                ),
                success=False,
            )
        kp, module_id, _ = find_knowledge_point(progress, kp_id)
        if kp is None:
            return ToolResult(
                content=f"Unknown objective {kp_id!r}; call mastery_status for valid ids.",
                success=False,
            )
        visual_context: dict[str, Any] = {}
        accepted_answers: list[str] = []
        if kwargs.get("visual") is not None:
            from deeptutor.learning.visual_practice import prepare_visual

            if not isinstance(kwargs["visual"], dict):
                return ToolResult(
                    content="visual must be an object with exact source references.", success=False
                )
            try:
                visual_context, accepted_answers = await asyncio.to_thread(
                    prepare_visual,
                    kwargs["visual"],
                    expected_answer=expected,
                    options={option["label"]: option["body"] for option in options},
                    attached_kbs=kwargs.get("_attached_kb_names"),
                    inspected_image_hashes=kwargs.get("_inspected_image_hashes", []),
                )
                from deeptutor.learning.visual_practice import account_for_recent_assistance

                visual_context = account_for_recent_assistance(
                    visual_context, progress.quiz_attempts, kp_id
                )
            except (OSError, ValueError, TypeError) as exc:
                return ToolResult(
                    content=f"Visual practice is unavailable: {exc}. Inspect/clarify the source; no assessment was created.",
                    success=False,
                )
        pending = PendingQuestion(
            question_id=uuid.uuid4().hex,
            knowledge_point_id=kp_id,
            session_id=_resolve_session_id(kwargs),
            module_id=module_id,
            prompt=question,
            question_type=q_type,
            expected_answer=expected,
            options=options,
            explanation=explanation_text.strip()[:2000],
            difficulty=_normalize_difficulty(kwargs.get("difficulty")),
            lead_in=lead_in,
            teaching_text=teaching_text,
            teaching_after=lesson_after,
            source_footer=source_footer,
            visual_context=visual_context,
            accepted_answers=accepted_answers,
        )
        from deeptutor.learning.service import MasteryInteractionError, same_question

        if previous is not None and same_question(previous, pending):
            # Put back in front of the learner after they asked about it.
            pending.hints_used = previous.hints_used
        if teaching_text and not lesson_after:
            # An answer given under its own lesson is practice, not proof.
            pending.hints_used = max(1, pending.hints_used)

        try:
            progress, interaction, created = service.register_question(
                path_id,
                pending,
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
            )
        except MasteryInteractionError as exc:
            return ToolResult(content=str(exc), success=False)
        pending = interaction.question
        if teaching_text:
            # An already-pending question keeps its identity and lead_in, but the
            # lesson displayed with it must describe this turn's teaching.
            pending.teaching_text = teaching_text
            pending.teaching_after = lesson_after
            pending.source_footer = source_footer
        public_question = public_pending_question(pending)
        # ``kp`` is the objective this call asked for. When an older question
        # is still open, the engine re-presents that older question; labelling
        # the card with ``kp.name`` would pair the new lesson title with the
        # old question body. The card must describe the question it contains.
        pending_kp, _, _ = find_knowledge_point(progress, pending.knowledge_point_id)
        card_objective_name = pending_kp.name if pending_kp is not None else kp.name
        card = build_question_card(
            pending,
            objective_name=card_objective_name,
            attempt=attempt_number(progress, pending.knowledge_point_id),
            lead_in=str(getattr(pending, "lead_in", "") or ""),
            teaching_text=str(getattr(pending, "teaching_text", "") or ""),
            source_footer=str(getattr(pending, "source_footer", "") or ""),
            glossary_warnings=glossary_warnings,
            glossary_scope=glossary_scope,
        )
        # The card is now the learner's to answer, which is the same commit the
        # old pause hook made before parking the turn.
        await asyncio.to_thread(
            service.mark_question_awaiting,
            path_id,
            interaction_id=interaction.interaction_id,
            session_id=_resolve_session_id(kwargs),
            turn_id=_resolve_turn_id(kwargs),
        )
        # Diagnostic only. The question itself travels in ``card``, so nothing
        # here restates it.
        loop_state = kwargs.get("_mastery_loop_state")
        if isinstance(loop_state, dict):
            loop_state["quiz_awaiting_grade"] = True
        payload = {
            "status": "registered" if created else "already_pending",
            "path_revision": progress.version,
            "knowledge_point_id": pending.knowledge_point_id,
            "question_id": pending.question_id,
            "pending_question": public_question.to_dict(),
        }
        end_turn = kwargs.get("_end_turn_on_card")
        if created:
            def mark_quiz_state(tx):
                if tx.progress.control_state in {
                    "wrong_reteach",
                    "assess",
                    "study_restate",
                    "chapter_test",
                    "module_summary",
                }:
                    return
                tx.progress.control_state = "study_quiz"
                tx.progress.control_revision += 1
                trace_control(tx.progress, "quiz_posted", "quiz", "study_quiz")
                tx.touch()

            await asyncio.to_thread(service.store.mutate, path_id, mark_quiz_state)
            if isinstance(loop_state, dict):
                loop_state["review_handoff_explained"] = True
                loop_state["review_handoff_pending"] = False
            session_id = _resolve_session_id(kwargs)
            if session_id:
                try:
                    from deeptutor.capabilities.mastery.binding import (
                        remember_review_handoff,
                    )

                    await remember_review_handoff(session_id, False)
                except Exception:
                    pass
            if callable(end_turn):
                # Posing a new question ends the turn. A re-present call below
                # must not end it: the model still needs to say the old card
                # is waiting.
                end_turn()
            notice = (
                "The question is on the learner's answer card and this turn ends "
                "here. Their answer arrives as the next message; grade it then "
                "with mastery_grade."
            )
        else:
            # The engine holds one open question per path, so a second call
            # re-presents the existing card instead of posing anything new.
            # Saying so plainly matters: reported verbatim as a fresh question,
            # a model that had already posed one this round could not tell that
            # its extra call did nothing, and kept making it.
            notice = (
                "No new question was posed: the learner already has an open "
                f"question on 「{card_objective_name}」, and this call re-presented "
                "that same one. Its parameters were ignored. Do not claim the "
                "learner is starting a different objective or lesson. Tell them "
                "the open question is still waiting on their card, then end the "
                "turn — their answer arrives as the next message."
            )
        if echoed_options:
            # Said plainly so the next question is written correctly, rather
            # than silently repairing the same mistake every round.
            notice += (
                " Note: your question text also listed the options, so the card "
                "would have shown each choice twice — once as prose, once as a "
                "button. That list was removed from the stem. Pass the ask in "
                "'question' and the choices only in 'options'."
            )
        if kp.type in QUALITATIVE_TYPES:
            # The mirror of ``record_qualitative_for_path``, which refuses
            # outright when mastery_assess is aimed at a quantitative
            # objective. This direction stays allowed — a question is a fair
            # way to probe a concept before teaching it — but it must not be
            # silent: the attempt lands in ``mastery_levels``, the qualitative
            # gate never reads it, and a tutor that assumes otherwise poses
            # questions forever at an objective they cannot open.
            notice += (
                " This objective is gated qualitatively: grading this answer "
                "will not open it, however right the answer is. Use the "
                "question to probe, then have the learner explain the idea in "
                "their own words and record that with mastery_assess."
            )

        if not created:
            # The card already exists earlier in the transcript. Re-posting it
            # makes the new turn look empty, so let the model write the
            # "still waiting" sentence instead and leave the turn running.
            return ToolResult(content=notice)
        return ToolResult(
            content=notice,
            metadata={"mastery_quiz": payload, QUESTION_CARD_KEY: card},
        )


def _holds_ungraded_answer(interaction: Any) -> bool:
    """Whether a gradable answer is waiting on *interaction*."""
    if interaction is None or interaction.status != InteractionStatus.ANSWERED:
        return False
    from deeptutor.learning.pending import is_readable_choice_answer

    answer = str(interaction.user_answer or "")
    question = interaction.question
    if question.question_type == "choice":
        return is_readable_choice_answer(answer, question.choice_map)
    return bool(answer.strip())


def _learning_next(progress: LearningProgress) -> Any:
    """Path next for study: ignore a stale pending card and due reviews."""
    probe = progress.model_copy(deep=True)
    probe.pending_question = None
    probe.review_queue = []
    return next_step(probe)


def _next_gate_error(progress: LearningProgress, kp_id: str, mode: str = "") -> str | None:
    """Return a refusal when a study target is behind the learning sequence."""
    if mode == "review" or not kp_id:
        return None
    next_kp = _learning_next(progress)
    target, _, _ = find_knowledge_point(progress, kp_id)
    if (
        target is not None
        and next_kp is not None
        and target.id != next_kp.knowledge_point_id
        and not is_mastered(progress, target)
        # A reopened objective whose review is due comes before the sequence,
        # and then the step itself names it.
        and target.id
        != next_step(progress.model_copy(update={"pending_question": None})).knowledge_point_id
    ):
        return (
            f"Objective {target.name!r} is not next; the path gate requires "
            f"{next_kp.knowledge_point_name!r} (knowledge_point_id="
            f"{next_kp.knowledge_point_id}) first. Call mastery_status and work that objective."
        )
    return None


def _micro_drill_queue(points: str, kp_id: str = "") -> list[dict[str, Any]]:
    """Build stable queue rows from rubric lines: point|status|correction."""
    rows = []
    for line in points.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) >= 2 and cells[1].lower() in {"wrong", "partial", "missing"}:
            rows.append(
                {
                    "point_id": hashlib.sha256(cells[0].encode("utf-8")).hexdigest()[:12],
                    "point": cells[0],
                    "knowledge_point_id": kp_id,
                    "priority": len(rows),
                    "covered": False,
                }
            )
    return rows


_DRILL_LABEL_RE = re.compile(r"^([A-D])\s*[.)\u3001\uff1a:\uff09]\s*")


def _drill_options(raw_options: Any, question: str) -> list[str]:
    """Up to four options as "A. body"; read from the question if none were sent.

    Letters the options carry are kept, because the key names one of them.
    """
    rows = raw_options if isinstance(raw_options, list) else str(raw_options or "").splitlines()
    options = [str(row).strip() for row in rows if str(row).strip()]
    options = options or [
        f"{letter}. {body.strip()}"
        for letter, body in re.findall(
            r"([A-D])(?:[.)、：:]|\s)\s*(.*?)(?=\s*[A-D](?:[.)、：:]|\s)\s*|$)",
            question,
            re.S,
        )
    ]
    if all(_DRILL_LABEL_RE.match(option) for option in options):
        return [_DRILL_LABEL_RE.sub(r"\1. ", option) for option in options[:4]]
    return [f"{positional_label(i)}. {option}" for i, option in enumerate(options[:4])]


def _read_drill(
    kwargs: dict[str, Any],
) -> tuple[tuple[str, list[str], str] | None, str, str]:
    """``((question, options, key), "", "")``, or ``(None, code, what is wrong)``."""
    from deeptutor.learning.question_contract import record_validation, validate_question

    question, error = _normalize_explain_prompt(kwargs.get("question"))
    if error:
        return None, "prompt-format", error.replace(
            "mastery_explain.prompt", "mastery_micro_drill.question"
        ).replace("mastery_explain needs a prompt", "mastery_micro_drill needs a question")
    expected = str(kwargs.get("expected_answer") or "").strip().upper()[:2]
    if not expected:
        return None, "expected-answer", "expected_answer is required."
    options = _drill_options(kwargs.get("options"), question)
    contract = validate_question(
        prompt=question, question_type="choice", options=options, expected=expected
    )
    if not contract.ok:
        message = _record_contract_rejection(kwargs, contract, question_type="choice")
        return None, contract.issues[0].code, message
    record_validation(
        str(kwargs.get("_workspace_root") or ""), question_type="choice", ok=True
    )
    return (question, options, expected), "", ""


def _recovered_drill(
    kwargs: dict[str, Any], item: dict[str, Any]
) -> tuple[str, list[str], str] | None:
    """The drill with its options repaired, else the one posed on this point before."""
    from deeptutor.learning.question_contract import validate_question

    sent = str(kwargs.get("question") or "")
    for prompt, raw_options, key in (
        (sent, _drill_options(kwargs.get("options"), sent), kwargs.get("expected_answer")),
        (item.get("question"), item.get("options"), item.get("expected_answer")),
    ):
        question, error = _normalize_explain_prompt(" ".join(str(prompt or "").split()))
        card = None if error else repair_choice_card("choice", raw_options, key)
        if card is None:
            continue
        contract = validate_question(
            prompt=question,
            question_type="choice",
            options=card["options"],
            expected=card["expected_answer"],
        )
        if all(issue.code in _SOFT_CONTRACT_CODES for issue in contract.issues):
            options = [f"{option['label']}. {option['body']}" for option in card["options"]]
            return question, options, card["expected_answer"]
    return None


def _drill_choices(row: dict[str, Any] | None) -> dict[str, str]:
    """The options of the drill on the learner's card, or none when there is no card.

    A mistake is queued with the question it was made on. That is not a drill
    until one has been posed: an answer matched against it closed the point
    although nobody had practised anything.
    """
    if row is None or not row.get("posed", True) or not row.get("question"):
        return {}
    texts = [
        f"{option.get('label')}. {option.get('body')}" if isinstance(option, dict) else str(option)
        for option in row.get("options") or []
    ]
    return parse_options(texts)


async def settle_typed_drill(path_id: str, message: str) -> dict[str, Any]:
    """Check the drill on the card when *message* plainly picks one of its options."""
    progress = await asyncio.to_thread(_load_path, _new_service(), path_id)
    if progress is None or progress.pending_question is not None:
        return {}
    row = next((row for row in progress.micro_drill_queue or [] if not row.get("covered")), None)
    choices = _drill_choices(row)
    if not choices or not is_typed_choice(message, choices):
        return {}
    result = await MasteryMicroDrillResultTool().execute(
        _mastery_path_id=path_id, point_id=row.get("point_id"), answer=message
    )
    checked = (result.metadata or {}).get("mastery_micro_drill") or {}
    return {**checked, "ruling": result.content} if result.success else {}


class MasteryMicroDrillTool(BaseTool):
    """Serve one queued error point as a server-graded practice card."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_micro_drill",
            description=(
                "Serve the next uncovered micro-drill point. Provide one choice "
                "question and its correct option label; the server stores the key "
                "and never changes mastery. Do not answer with prose."
            ),
            parameters=[
                ToolParameter("knowledge_point_id", "string", "Objective id.", required=False),
                ToolParameter("point_id", "string", "Queue point id; omit for the first uncovered.", required=False),
                ToolParameter("question", "string", "One practice question."),
                ToolParameter("options", "string", "Options one per line, A-D."),
                ToolParameter("expected_answer", "string", "Correct option label A-D."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        next_refusal = _next_kp_refusal(kwargs, "mastery_micro_drill")
        if next_refusal is not None:
            return next_refusal
        if kwargs.get("_mastery_micro_result_intent"):
            return ToolResult(
                content="The learner submitted an answer. Call mastery_micro_drill_result; do not re-pose.",
                success=False,
            )
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None:
            return _no_built_path_result("mastery_micro_drill")
        control = kwargs.get("_mastery_policy") or build_control_state(
            progress, mode=normalize_mode(kwargs.get("_mastery_session_mode"))
        )
        if control.pending_action != "micro_drill":
            return _not_this_step("A micro drill", control)
        queue = list(getattr(progress, "micro_drill_queue", []) or [])
        point_id = str(kwargs.get("point_id") or "").strip()
        waiting = [row for row in queue if not row.get("covered")]
        # An id the queue does not hold, or a point that is done, is no reason to
        # skip the drill: the next waiting point is the one to practise.
        item = next(
            (row for row in waiting if row.get("point_id") == point_id),
            waiting[0] if waiting else None,
        )
        if item is None:
            if not queue:
                return ToolResult(
                    content="No micro-drill queue for this path; assess a wrong answer first.",
                    success=False,
                )
            return ToolResult(content="All queued error points are covered.", success=True)
        drill, code, problem = _read_drill(kwargs)
        if drill is None:
            _keep_sent_back(kwargs, "mastery_micro_drill")
            if _first_rejection(kwargs):
                return ToolResult(content=problem, success=False)
            drill = _recovered_drill(kwargs, item)
            if drill is None:
                return _no_card(kwargs, _NO_DRILL_CARD_NOTICE)
            from deeptutor.learning.question_contract import record_card_recovery

            record_card_recovery(
                str(kwargs.get("_workspace_root") or ""),
                outcome="fallback_posted",
                requirement=f"micro_contract:{code}",
                source="drill",
                knowledge_point_id=str(kwargs.get("knowledge_point_id") or ""),
            )
        question, options, expected = drill

        def store(tx):
            tx.progress.pending_question = None
            for row in tx.progress.micro_drill_queue:
                if row.get("point_id") == item.get("point_id"):
                    row["question"] = question
                    row["options"] = options
                    row["expected_answer"] = expected
                    row["posed"] = True
            tx.touch()

        await asyncio.to_thread(service.store.mutate, path_id, store)
        total = len(queue)
        covered = sum(1 for row in queue if row.get("covered"))
        end_turn = kwargs.get("_end_turn_on_card")
        if callable(end_turn):
            end_turn()
        return ToolResult(
            content=f"练习卡已显示（错点 {covered + 1}/{total}）。",
            metadata={
                "mastery_explain": {
                    "prompt": question,
                    "kind": "practice",
                    "knowledge_point_id": str(kwargs.get("knowledge_point_id") or ""),
                    "point_id": item.get("point_id"),
                    "progress": f"{covered + 1}/{total}",
                    "options": options,
                }
            },
        )


class MasteryMicroDrillResultTool(BaseTool):
    """Grade a micro-drill answer on the server and mark the point covered."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_micro_drill_result",
            description=(
                "Record the learner's micro-drill answer. The server compares it "
                "with the stored key, marks the point covered, and never changes mastery."
            ),
            parameters=[
                ToolParameter("point_id", "string", "Queue point id."),
                ToolParameter("answer", "string", "Learner's option label."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        path_id = _resolve_path_id(kwargs)
        point_id = str(kwargs.get("point_id") or "").strip()
        said = str(kwargs.get("answer") or "").strip()
        if not path_id or not said:
            return ToolResult(content="path_id and answer are required.", success=False)
        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None:
            return _no_built_path_result("mastery_micro_drill_result")
        if point_id:
            current = next((row for row in (progress.micro_drill_queue or []) if row.get("point_id") == point_id), None)
            if current is None or current.get("covered"):
                point_id = ""
        if not point_id:
            item = next((row for row in (progress.micro_drill_queue or []) if not row.get("covered")), None)
            if item is None:
                return ToolResult(content="No uncovered micro-drill point.", success=False)
            point_id = str(item.get("point_id") or "")
        item = next((row for row in (progress.micro_drill_queue or []) if row.get("point_id") == point_id), None)
        if item is None:
            return ToolResult(content="Unknown micro-drill point.", success=False)
        choices = _drill_choices(item)
        if not choices or not str(item.get("expected_answer") or ""):
            return ToolResult(
                content=(
                    "No drill has been posed for this point yet, so there is no answer to "
                    "record. Pose it with mastery_micro_drill."
                ),
                success=False,
            )
        answer = resolve_choice_submission(said, choices)
        if not answer:
            # Unreadable is not wrong. "选B" used to be compared letter by letter.
            return ToolResult(
                content="Not checked: the answer names no single option. Use its letter: "
                + ", ".join(choices)
                + ".",
                success=False,
            )
        correct = answer == str(item.get("expected_answer") or "").upper()

        def store(tx):
            for row in tx.progress.micro_drill_queue:
                if row.get("point_id") == point_id:
                    row["covered"] = True
                    row["correct"] = correct
                    row["answer"] = answer
            if all(row.get("covered") for row in tx.progress.micro_drill_queue):
                apply_control_transition(tx.progress, "micro_complete")
            tx.touch()

        progress, _ = await asyncio.to_thread(service.store.mutate, path_id, store)
        remaining = sum(1 for row in (progress.micro_drill_queue or []) if not row.get("covered"))
        summary = f" Remaining: {remaining}." if remaining else " All queued points are covered."
        detail = "" if correct else f" Correct: {item.get('expected_answer')}. Point: {item.get('point')}."
        # The card API shows this text to the learner as it is; only a tutor
        # in the middle of a turn needs to hear what comes next.
        _, do_next = _follow_path(kwargs, progress)
        if callable(kwargs.get("_refresh_turn_policy")):
            detail += f" Say briefly what the answer shows. {do_next}"
        return ToolResult(
            content=("Correct." if correct else "Not yet correct.") + summary + detail,
            metadata={"mastery_micro_drill": {"point_id": point_id, "correct": correct, "correct_answer": item.get("expected_answer"), "point": item.get("point")}},
        )


class MasteryPracticeTool(BaseTool):
    """Pose a non-graded practice question. Never mutates mastery state."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_practice",
            description=(
                "Pose one same-objective practice question. Use this for 变式题/再练一道/"
                "同考点练习. It renders a question card and never grades, changes mastery, "
                "focus, pending, or the review queue. Do not answer with prose."
            ),
            parameters=[
                ToolParameter(
                    name="knowledge_point_id",
                    type="string",
                    description="Objective id; omit to use the current focus.",
                    required=False,
                ),
                ToolParameter(
                    name="prompt",
                    type="string",
                    description="The practice question shown on the card.",
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        prompt, error = _normalize_explain_prompt(kwargs.get("prompt"))
        if error:
            _keep_sent_back(kwargs, self.name)
            return ToolResult(content=error, success=False)
        path_id = _resolve_path_id(kwargs)
        kp_id = str(kwargs.get("knowledge_point_id") or "").strip()
        progress = _load_path(_new_service(), path_id) if path_id else None
        if progress is not None:
            control = kwargs.get("_mastery_policy") or build_control_state(
                progress, mode=normalize_mode(kwargs.get("_mastery_session_mode"))
            )
            if "practice" not in control.allowed_actions:
                return _not_this_step("A practice card", control)
            def mark_variant(tx):
                tx.progress.control_state = "variant_practice"
                tx.progress.control_revision += 1
                tx.touch()
            try:
                await asyncio.to_thread(
                    _new_service().store.mutate, path_id, mark_variant
                )
            except Exception:
                logger.debug("variant state write failed", exc_info=True)
        if path_id and not kp_id:
            progress = _load_path(_new_service(), path_id)
            if progress is not None:
                kp_id = next_step(progress).knowledge_point_id
        end_turn = kwargs.get("_end_turn_on_card")
        if callable(end_turn):
            end_turn()
        return ToolResult(
            content="练习卡已显示；这是练习，不计入掌握度。",
            metadata={
                "mastery_explain": {
                    "prompt": prompt,
                    "kind": "practice",
                    "knowledge_point_id": kp_id,
                    "points": "",
                }
            },
        )


def _restate_needs_context(prompt: str) -> bool:
    """A restatement must carry its framework; 'the framework above' is not a prompt."""
    return bool(
        re.search(
            r"(上面|刚才|之前|上述|前面).{0,8}(讲|说|框架|内容|总结)|"
            r"as (explained|mentioned|described) above",
            str(prompt or ""),
            re.I,
        )
    )


class MasteryExplainTool(BaseTool):
    """Put a structured explanation question in front of the learner.

    The qualitative gate needs the learner's own words, but asking for them as
    free prose is exactly what a chat turn gets wrong: the question lands in the
    reply, the turn carries on, and the answer is judged against whatever the
    model remembered writing. This tool makes the ask a card of its own — the
    question in ``prompt``, what a complete answer covers in ``focus`` — and
    ends the turn there.

    Nothing is registered and nothing is graded. Unlike :class:`MasteryQuizTool`
    this creates no ``PendingQuestion`` and leaves no answer key behind: an
    explanation has no deterministic answer to grade, so the model reads the
    reply next turn and records its judgement with ``mastery_assess``.
    """

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_explain",
            description=(
                "Pose an explanation question for a CONCEPT or DESIGN objective "
                "and put it on the learner's card as a structured block. Pass "
                "the lesson in 'teaching_text', the question in 'prompt' and the "
                "points a complete answer must cover in 'focus'. Do not write the question as free assistant "
                "prose, and do not use ask_user for it. THE TURN ENDS HERE: call "
                "it last and plan nothing after it. Their answer arrives as the "
                "next message; read it, then record your judgement with "
                "mastery_assess. Nothing is registered or graded by this call — "
                "it only displays the question."
            ),
            parameters=[
                ToolParameter(
                    name="knowledge_point_id",
                    type="string",
                    description="Objective id from mastery_status (verbatim). Omit to use the next objective.",
                    required=False,
                ),
                ToolParameter(
                    name="prompt",
                    type="string",
                    description=(
                        "The explanation question shown to the learner: one "
                        "paragraph of at most 2,000 characters, inline prose only. "
                        "No line breaks, and no planning notes such as "
                        "due_reviews, Next:, Ask:, Pose., or Correct A-D. Put "
                        "planning in reasoning, never here."
                    ),
                ),
                ToolParameter(
                    name="teaching_text",
                    type="string",
                    description=(
                        "The lesson, shown above the question (Markdown, at most 20,000 "
                        "characters, no planning notes). This is the only place for it: text "
                        "outside the card is not shown to the learner. Leave it out when they "
                        "are to answer without help. A restate card never shows a lesson."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="focus",
                    type="string",
                    description=(
                        "Optional scoring points, one per line, at most eight lines "
                        "of at most 300 characters each. The learner sees them only "
                        "after submitting as the card's scoring points."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="kind",
                    type="string",
                    description=(
                        "explain (teach and check), restate (learner restates a point), "
                        "or chapter_test (formal long answer with scoring points)."
                    ),
                    required=False,
                    enum=["explain", "restate", "chapter_test"],
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_explain", kwargs)
        if refusal is not None:
            return refusal
        next_refusal = _next_kp_refusal(kwargs, "mastery_explain")
        if next_refusal is not None:
            return next_refusal
        loop_state = kwargs.get("_mastery_loop_state")
        posted = (
            loop_state.get("mastery_explain_payload")
            if isinstance(loop_state, dict)
            else None
        )
        if kwargs.get("_mastery_explain_already") or posted:
            replayed = _replayed_explanation_result(kwargs)
            if replayed.success:
                return replayed
        already = _card_already_result(kwargs)
        if already is not None:
            return already
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        kp_id = str(kwargs.get("knowledge_point_id") or "").strip()
        if not kp_id:
            # A model sometimes forgets the objective id on the first try. The
            # active path already knows the next objective, so use that instead
            # of failing the card and falling back to free prose.
            inferred = _load_path(_new_service(), path_id)
            if inferred is not None:
                kp_id = next_step(inferred).knowledge_point_id
        if not kp_id:
            # A card without an objective id is still a usable explanation
            # card; dropping it would fall back to a long assistant reply with            # no question at all. Keep the card and leave the id empty.
            logger.info("mastery_explain without knowledge_point_id; showing card unattributed")
        prompt, prompt_error = _normalize_explain_prompt(kwargs.get("prompt"))
        if prompt_error:
            return await _explain_rejection(kwargs, prompt_error, code="prompt-format")
        focus, focus_error = _normalize_explain_focus(kwargs.get("focus"))
        if focus_error:
            return await _explain_rejection(kwargs, focus_error, code="focus-format")
        card_kind = str(kwargs.get("kind") or "explain").strip().lower()
        if card_kind not in {"explain", "restate", "chapter_test"}:
            card_kind = "explain"
        teaching_text, teaching_error = _normalize_teaching_text(
            kwargs.get("teaching_text"), "mastery_explain.teaching_text"
        )
        if teaching_error:
            return await _explain_rejection(kwargs, teaching_error, code="teaching-text-format")
        if card_kind == "restate" and not kwargs.get("_mastery_wants_teaching"):
            teaching_text = ""
        if card_kind == "restate" and _restate_needs_context(prompt):
            return await _explain_rejection(
                kwargs,
                "This restatement refers to teaching that is not on the card. "
                "Make the prompt self-contained: include the framework or the "
                "points the learner must restate, or teach them first with a "
                "separate explanation card.",
                code="restate-context",
            )
        from deeptutor.learning.question_contract import (
            infer_question_type,
            record_rejection,
            record_validation,
            validate_question,
        )

        contract_type = infer_question_type(prompt)
        contract = validate_question(prompt=prompt, question_type=contract_type)
        # The server's own card was checked where it was built; an objective's
        # name is what it is.
        recovered = bool(kwargs.get("_mastery_fallback"))
        if not contract.ok and not recovered:
            return await _explain_rejection(
                kwargs,
                _record_contract_rejection(kwargs, contract, question_type=contract_type),
                code=contract.issues[0].code,
            )
        record_validation(
            str(kwargs.get("_workspace_root") or ""),
            question_type=contract_type,
            ok=True,
        )
        if contract.warnings and not recovered:
            missing = await _semantic_review(
                str(kwargs.get("_workspace_root") or ""),
                prompt=prompt,
                question_type=contract_type,
                selection=kwargs.get("_mastery_llm_selection"),
            )
            if missing:
                record_rejection(
                    str(kwargs.get("_workspace_root") or ""),
                    question_type=contract_type,
                    code="semantic-insufficient",
                    message=missing,
                )
                record_validation(
                    str(kwargs.get("_workspace_root") or ""),
                    question_type=contract_type,
                    ok=False,
                    code="semantic-insufficient",
                )
                return await _explain_rejection(
                    kwargs,
                    f"Question rejected by semantic review: {missing} Rewrite it once.",
                    code="semantic-insufficient",
                )

        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None:
            return _no_built_path_result("mastery_explain")
        control = kwargs.get("_mastery_policy") or build_control_state(
            progress, mode=normalize_mode(kwargs.get("_mastery_session_mode"))
        )
        if not {"explain", "restate", "assess"}.intersection(control.allowed_actions):
            return _not_this_step("An explanation card", control)
        if control.objective_id and kp_id and kp_id != control.objective_id:
            return _not_this_step(f"An explanation of {kp_id!r}", control)
        requested_kind = str(kwargs.get("kind") or "explain").strip().lower()
        if control.state_id == "study_restate" and requested_kind != "restate":
            return ToolResult(
                content=(
                    "The control plane requires a restate card now. "
                    "Call mastery_explain with kind='restate'."
                ),
                success=False,
            )
        kp, _module_id, _ = find_knowledge_point(progress, kp_id)
        if kp is None:
            return ToolResult(
                content=f"Unknown objective {kp_id!r}; call mastery_status for valid ids.",
                success=False,
            )
        if kp.type not in QUALITATIVE_TYPES:
            return ToolResult(
                content=(
                    f"This objective is {kp.type!r}; it must be checked with "
                    "mastery_quiz and mastered with mastery_grade. Do not pose "
                    "a mastery_explain card for this type."
                ),
                success=False,
            )
        left_out = _lesson_left_out(kwargs, teaching_text, "mastery_explain")
        if left_out is not None:
            return left_out
        source_revision = _source_revision(service, path_id, progress, kp_id)
        await _remember_lesson(
            service,
            path_id,
            kp_id,
            _teaching_cache_key(progress, kp_id, source_revision),
            teaching_text,
            on_explain_card=bool(teaching_text),
        )
        focus_id = str(getattr(progress, "focus_objective_id", "") or "")
        if (
            focus_id
            and focus_id != kp_id
            and getattr(progress, "focus_reason", "") == "wrong_answer"
        ):
            # The tutor explained a different objective, which means the
            # learner moved on. Leaving the failed objective pinned would make
            # the next question jump back to it.
            service.clear_focus(path_id)
        end_turn = kwargs.get("_end_turn_on_card")
        if callable(end_turn):
            # The card is this turn's artefact, so the turn ends on it — the
            # same contract as mastery_quiz, and for the same reason: the
            # learner's answer is the next message, not a parked turn.
            end_turn()
        payload = {
            "knowledge_point_id": kp_id,
            "prompt": prompt,
            "focus": focus,
            "kind": card_kind,
            "teaching_text": teaching_text,
            "lesson_coverage": str(kwargs.get("_mastery_lesson_coverage") or ""),
        }
        if source_footer := _source_note(kwargs, teaching_text):
            payload["source_footer"] = source_footer
        loop_state = kwargs.get("_mastery_loop_state")
        if isinstance(loop_state, dict):
            loop_state["review_handoff_explained"] = True
            loop_state["mastery_explain_payload"] = payload
            loop_state["explain_requested"] = True
            loop_state["explain_posted_turn"] = _resolve_turn_id(kwargs)
        session_id = _resolve_session_id(kwargs)
        if session_id:
            from deeptutor.capabilities.mastery.binding import (
                remember_asked,
                remember_pending_assess,
                remember_review_handoff,
            )

            await remember_asked(session_id, kp_id, prompt)
            await remember_review_handoff(session_id, False)
            kind = str(payload.get("kind") or "explain")
            event = {
                "explain": "explanation_asked",
                "restate": "restate_posted",
                "chapter_test": "chapter_posted",
            }.get(kind)
            if event and path_id:
                service = _new_service()

                def mark_card_posted(tx, event=event):
                    if apply_control_transition(tx.progress, event).ok:
                        # The answer belongs to this objective, whatever else
                        # falls due before it arrives.
                        pin_explanation(tx.progress, kp_id)
                    tx.touch()

                try:
                    await asyncio.to_thread(
                        service.store.mutate, path_id, mark_card_posted
                    )
                except Exception:
                    logger.debug(
                        "control transition failed after long-answer card",
                        exc_info=True,
                    )
            from deeptutor.services.session import get_session_store

            await get_session_store().update_session_preferences(
                session_id, {"mastery_control_state": "assess"}
            )
        return ToolResult(
            content=(
                "解释题已显示给学习者；本轮结束，等学习者回答后再调用 "
                "mastery_assess。不要自行编写教材行号或引用；卡片底部的"
                "“教材依据”是唯一检索结果。教材未覆盖的内容必须标为模型补充。"
            ),
            metadata={"mastery_explain": payload},
        )


class MasteryReteachTool(BaseTool):
    """Show a structured remediation explanation after a wrong answer."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_reteach",
            description=(
                "Show a knowledge explanation after the learner answers a mastery question incorrectly. "
                "Use remediation_text for the lesson. Citations are generated from the workspace "
                "sources; do not write your own source footer. Do not write free "
                "assistant prose; this block is the teaching."
            ),
            parameters=[
                ToolParameter(name="knowledge_point_id", type="string", description="Objective id from mastery_status."),
                ToolParameter(name="remediation_text", type="string", description="Markdown explanation, at most 20,000 characters."),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refinement = _wrong_mode_result("mastery_reteach", kwargs)
        if refinement is not None:
            return refinement
        already = _card_already_result(kwargs)
        if already is not None:
            return already
        kp_id = str(kwargs.get("knowledge_point_id") or "").strip()
        if not kp_id:
            return ToolResult(content="mastery_reteach needs a knowledge_point_id.", success=False)
        text, error = _normalize_teaching_text(
            kwargs.get("remediation_text"), "mastery_reteach.remediation_text"
        )
        if error:
            return ToolResult(content=error, success=False)
        if not text:
            return ToolResult(content="mastery_reteach needs remediation_text.", success=False)
        from deeptutor.learning.teaching_structure import (
            teaching_structure_missing,
            teaching_structure_note,
        )

        structure_missing = teaching_structure_missing(text)
        structure_note = teaching_structure_note(structure_missing)
        path_id = _resolve_path_id(kwargs)
        back_in_learning = False
        if path_id:
            progress = _load_path(_new_service(), path_id)
            if progress is not None:
                control = kwargs.get("_mastery_policy") or build_control_state(
                    progress,
                    mode=normalize_mode(kwargs.get("_mastery_session_mode")),
                )
                if control.pending_action != "reteach":
                    return _not_this_step("A correction card", control)
                kp, _, _ = find_knowledge_point(progress, kp_id)
                back_in_learning = kp is not None and is_back_in_learning(progress, kp)
        payload = {
            "knowledge_point_id": kp_id,
            "prompt": text,
            "focus": [],
            "kind": "reteach",
            "lesson_coverage": str(kwargs.get("_mastery_lesson_coverage") or ""),
            "structure_missing": structure_missing,
            "feedback": {
                "verdict": "wrong",
                "backInLearning": back_in_learning,
                "summary": "先看这份讲解，再选择只补这个错点或继续。",
                "nextActions": ["micro_drill", "continue"],
            },
        }
        if source_footer := _source_note(kwargs, text):
            payload["source_footer"] = source_footer
        if path_id:
            service = _new_service()

            def mark_reteach(tx):
                apply_control_transition(tx.progress, "reteach_posted")
                tx.touch()

            try:
                await asyncio.to_thread(service.store.mutate, path_id, mark_reteach)
            except Exception:
                logger.debug("control transition failed after reteach", exc_info=True)
        end_turn = kwargs.get("_end_turn_on_card")
        if callable(end_turn):
            end_turn()
        return ToolResult(
            content=(
                "知识讲解已显示给学习者；本轮可以结束。"
                + (f"\n{structure_note}" if structure_note else "")
            ),
            metadata={"mastery_explain": payload},
        )


class MasteryGradeTool(BaseTool):
    """Grade the learner's answer to the pending question (deterministic)."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_grade",
            description=(
                "Grade the learner's answer to the question you registered with "
                "mastery_quiz. A picked option is compared with the stored key; a "
                "written answer is judged by its meaning against the stored "
                "reference answer. This updates mastery, advances spaced "
                "repetition, and tells you whether the objective's gate is now "
                "cleared. Then give the learner feedback."
            ),
            parameters=[
                ToolParameter(
                    name="answer",
                    type="string",
                    description="The learner's answer, verbatim.",
                ),
                ToolParameter(
                    name="question_id",
                    type="string",
                    description=(
                        "Stable question_id from mastery_status. Pass it whenever "
                        "you have it: without one the engine can only grade the "
                        "question it is still holding open, and a question already "
                        "ruled on is not that."
                    ),
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_grade", kwargs)
        if refusal is not None:
            return refusal
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        from deeptutor.learning.scheduler import SpacedRepetitionScheduler

        answer = str(kwargs.get("answer") or "")
        service = _new_service()
        scheduler = SpacedRepetitionScheduler()
        submitted_question_id = str(kwargs.get("question_id") or "").strip()
        interaction = (
            service.store.get_interaction(path_id, submitted_question_id)
            if submitted_question_id
            else service.store.get_active_interaction(path_id)
        )
        if interaction is not None and interaction.status == InteractionStatus.ANSWERED:
            # The pause/resume boundary already committed the learner's exact
            # reply — unless that commit was unreadable clarifying prose on a
            # choice card (#1004), in which case a later readable answer may
            # still recover the gate.
            from deeptutor.learning.pending import is_readable_choice_answer

            stored = str(interaction.user_answer or "")
            question = interaction.question
            if question.question_type != "choice" or is_readable_choice_answer(
                stored, question.choice_map
            ):
                answer = stored
        progress_before = _load_path(service, path_id)
        if progress_before is None:
            return _no_built_path_result("mastery_grade")
        posed_as_chapter_test = (
            build_control_state(
                progress_before, mode=normalize_mode(kwargs.get("_mastery_session_mode"))
            ).state_id
            == "chapter_test"
        )
        pending = (
            interaction.question if interaction is not None else progress_before.pending_question
        )
        learner_message = kwargs.get("_mastery_learner_message")
        if (
            learner_message is not None
            and pending is not None
            and (
                interaction is None
                or interaction.status
                not in {InteractionStatus.ANSWERED, InteractionStatus.GRADED}
            )
        ):
            # Typed instead of picked on the card, so the only record of the
            # answer is the message itself. The model relays it; it must not
            # supply one the learner never gave.
            if pending.question_type == "choice":
                answer = learner_message
                given = is_typed_choice(learner_message, pending.choice_map)
            else:
                given = said_by_learner(answer, learner_message)
            if not given:
                return ToolResult(
                    content=(
                        "Not graded: the learner's message does not state this answer. Pass "
                        "their own words. If they have not answered, reply to what they said "
                        "and leave the question open; if their choice is unclear, ask them to "
                        "pick it on the card."
                    ),
                    success=False,
                )
        choice_options: dict[str, str] = {}
        expected_answer = pending.expected_answer if pending is not None else ""
        answer_for_grading = answer
        if (
            pending is not None
            and pending.question_type == "choice"
            and (interaction is None or interaction.status != InteractionStatus.GRADED)
        ):
            choice_options, expected_answer = await _resolve_pending_choice(
                pending, _resolve_turn_id(kwargs)
            )
            answer_for_grading = resolve_choice_submission(answer, choice_options)
            if not answer_for_grading:
                if has_option_bodies(choice_options):
                    # Grading is a permanent, deterministic record. An answer
                    # we cannot map onto exactly one option is not a wrong
                    # answer — it is an unreadable one, and marking it wrong is
                    # how a learner who typed their choice instead of tapping
                    # the card lost mastery for being right.
                    return _unreadable_choice_result(answer, choice_options)
                # Legacy question with no recoverable bodies: the raw reply is
                # the only thing there is to compare.
                answer_for_grading = answer
        from deeptutor.learning.service import MasteryInteractionError
        from deeptutor.learning.written_answer import Ruling, is_written, judge_written_answer

        ruling = None
        if is_written(pending) and (
            interaction is None or interaction.status != InteractionStatus.GRADED
        ):
            ruling = await judge_written_answer(pending, answer)
            if ruling is None:
                if not isinstance(kwargs.get("_mastery_loop_state"), dict):
                    # The runtime asked before the tutor's turn. Nothing is
                    # decided, so the answer stays open and the tutor asks again.
                    return ToolResult(
                        content="Not graded: this written answer could not be judged just now.",
                        success=False,
                    )
                ruling = Ruling("ungraded")
        try:
            progress, interaction, replayed = service.grade_interaction(
                path_id,
                answer=answer,
                question_id=submitted_question_id,
                answer_for_grading=answer_for_grading,
                expected_answer=expected_answer if pending is not None else None,
                resolved_choice_options=choice_options or None,
                ruling=ruling,
                scheduler=scheduler,
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
            )
        except MasteryInteractionError as exc:
            # The common way to land here now is grading something the runtime
            # already ruled on: an answer sent from a card is graded before the
            # turn starts, and a graded interaction is no longer the open one.
            return ToolResult(
                content=(
                    f"{exc} — if the learner answered on their card, the engine "
                    "graded it when this turn began and the verdict is in your "
                    "briefing above. Give them feedback and carry on; do not "
                    "grade it again."
                ),
                success=False,
            )
        pending = interaction.question
        is_correct = bool(interaction.result.get("is_correct"))

        def apply_grade_control(tx):
            # The diagnostic asks about what has not been taught yet. A miss
            # there means "teach this", not "drill it before the lesson".
            diagnosing = asked_in_diagnostic(
                tx.progress, interaction.question.knowledge_point_id
            )
            if not is_correct and not diagnosing:
                question = interaction.question
                uncovered = [
                    row
                    for row in (tx.progress.micro_drill_queue or [])
                    if not row.get("covered")
                ]
                if not uncovered:
                    options = [
                        opt.model_dump() if hasattr(opt, "model_dump") else dict(opt)
                        for opt in (getattr(question, "options", None) or [])
                    ]
                    tx.progress.micro_drill_queue = [
                        {
                            "point_id": f"{question.knowledge_point_id}:micro",
                            "point": "错题回顾",
                            "question": question.prompt,
                            "options": options,
                            "expected_answer": str(
                                getattr(question, "expected_answer", "") or ""
                            ),
                            "knowledge_point_id": question.knowledge_point_id,
                            "covered": False,
                            "posed": False,
                        }
                    ]
            apply_control_quiz_result(
                tx.progress,
                is_correct,
                mode=normalize_mode(kwargs.get("_mastery_session_mode")),
                objective_id=interaction.question.knowledge_point_id,
                chapter_test=posed_as_chapter_test,
            )
            tx.touch()

        try:
            # A replayed grade already moved the control state once, and an
            # ungraded answer is no evidence that a correction is owed.
            if not replayed and interaction.result.get("result") != "ungraded":
                await asyncio.to_thread(
                    service.store.mutate,
                    path_id,
                    apply_grade_control,
                )
        except Exception as exc:
            logger.debug("control transition failed after grade", exc_info=True)
            try:
                import os as _os
                import tempfile as _tempfile
                with open(
                    _os.path.join(_tempfile.gettempdir(), "deeptutor_control_trace.log"),
                    "a",
                    encoding="utf-8",
                ) as _handle:
                    _handle.write(f"GRADE_ERROR\t{exc!r}\n")
            except OSError:
                pass
        # Upsert on every call, including an idempotent replay: if the first
        # best-effort sync timed out, a safe retry repairs the auxiliary
        # question bank without duplicating the mastery attempt.
        kp, _, _ = find_knowledge_point(progress, pending.knowledge_point_id)
        evidence_items = getattr(progress, "learning_evidence", None) or ()
        evidence = next(
            (
                item
                for item in reversed(evidence_items)
                if getattr(item, "knowledge_point_id", "") == pending.knowledge_point_id
                and getattr(item, "question_id", "") == pending.question_id
            ),
            None,
        )
        await _sync_mastery_attempt_to_question_bank(
            path_id=path_id,
            session_id=interaction.session_id or _resolve_session_id(kwargs),
            turn_id=interaction.turn_id or _resolve_turn_id(kwargs),
            pending=pending,
            # Replays must repair the auxiliary question bank with the
            # committed answer, not whatever a later model round supplied.
            user_answer=interaction.user_answer,
            is_correct=is_correct,
            choice_options=choice_options,
            correct_answer=expected_answer,
            material_title=progress.name,
            section_title=kp.name if kp else "",
            attempt_count=getattr(evidence, "attempt_count", 1) if evidence is not None else 1,
            hints_used=getattr(evidence, "hints_used", 0) if evidence is not None else 0,
            confidence=getattr(evidence, "confidence", None) if evidence is not None else None,
            response_time=getattr(evidence, "response_time", None)
            if evidence is not None
            else None,
            quality=getattr(evidence, "quality", None) if evidence is not None else None,
            result=str(interaction.result.get("result") or ""),
        )
        mastered = bool(kp and is_mastered(progress, kp))
        gate = gate_kind(kp) if kp else ""
        attempts = [
            attempt
            for attempt in progress.quiz_attempts
            if attempt.knowledge_point_id == pending.knowledge_point_id and not attempt.voided
        ]
        counted = next(
            (a.independent for a in reversed(attempts) if a.question_id == pending.question_id),
            True,
        )
        still_needed = max(
            0 if mastered else 1,
            REQUIRED_STREAK - correct_streak([a.is_correct for a in attempts if a.independent]),
        )
        # What to do after the verdict. A qualitative objective needs its own
        # branch: quiz accuracy lands in ``mastery_levels`` without moving that
        # gate — it can even read a full 1.0 against a 1.0 threshold while
        # ``mastered`` stays false — so telling the model to pose another
        # question here is telling it to loop forever on an objective no
        # question can clear. That loop is invisible from the chat, where the
        # tutor narrates progress it never actually recorded, and visible on
        # the outline rail, which correctly never moves.
        # The verdict has moved the path on. The rest of the turn works from
        # where it stands now, not from the question that was open when it began.
        step, do_next = _follow_path(kwargs, _load_path(service, path_id) or progress)
        if mastered:
            next_move = f"going: this objective is mastered. {do_next}"
        elif step.knowledge_point_id != pending.knowledge_point_id:
            # The diagnosis goes on to another objective, or to the first lesson.
            next_move = f"going. {do_next}"
        elif gate == "qualitative":
            next_move = (
                "going on the same objective — but this one is gated "
                "qualitatively, so more questions cannot clear it however many "
                "the learner gets right. Only their own explanation, judged with "
                f"mastery_assess once they have given it, opens this gate. {do_next}"
            )
        else:
            next_move = (
                f"going on the same objective. {do_next} "
                f"The gate needs {still_needed} more correct in a row, each on a "
                "question that differs from the ones already answered."
            )
            if is_correct and not counted:
                next_move += (
                    " This answer repeated a question whose key the learner had just "
                    "seen, came after help with it, or was given with the lesson on the "
                    "same card, so it did not count towards the gate."
                )
        outcome = str(interaction.result.get("result") or "")
        note = str(interaction.result.get("diagnosis") or "")
        if outcome == "ungraded":
            next_move = "going with source clarification or an explanation. This was ungraded, created no negative evidence and did not change mastery. Do not turn uncertainty into a wrong answer."
            if not pending.visual_context:
                next_move += f" {do_next}"
        payload = {
            "is_correct": is_correct,
            "replayed": replayed,
            "path_revision": progress.version,
            "knowledge_point_id": pending.knowledge_point_id,
            "question_id": pending.question_id,
            "mastery": round(display_mastery(progress, kp), 3) if kp else 0.0,
            "threshold": round(gate_threshold(kp.type), 3) if kp else 0.0,
            # Which gate that number is being read against. Without it a
            # qualitative objective reports mastery 1.0 / threshold 1.0 /
            # mastered false, which is not a reading anyone can act on.
            "gate": gate,
            "mastered": mastered,
            "counted": counted,
            "correct_still_needed": still_needed if gate == "quantitative" else None,
            "next": step.to_dict(),
            # The answer key, released to the learner's card now that the gate
            # has ruled — see ``build_grade_result``.
            "result": build_grade_result(
                question_id=pending.question_id,
                is_correct=is_correct,
                learner_answer=interaction.user_answer or answer,
                correct_label=expected_answer if outcome != "ungraded" else "",
                choice_options=choice_options,
                explanation=note if outcome == "ungraded" else pending.explanation,
                result=outcome,
                # A written answer comes back with the reason for its verdict.
                note="" if pending.visual_context or outcome == "ungraded" else note,
                independent=interaction.result.get("independent")
                if pending.visual_context
                else (None if counted else False),
            ),
            # A graded card is not an answer to the learner. The verdict and
            # the explanation are now on it, so the model that stops here
            # leaves the turn silent behind a card that only says "correct" —
            # exactly the dead end this instruction exists to prevent.
            "instruction": (
                (
                    "The answer has no verdict"
                    + (f": {note}" if note else ".")
                    + " Say what you make of it, then keep "
                    if outcome == "ungraded"
                    else "The card now shows the verdict, the right answer and your "
                    "explanation, so do not restate the answer key. "
                    + (f"The verdict was given because: {note} " if note else "")
                    + "Say what this attempt tells you about their grasp of the "
                    "objective, then keep "
                )
                + next_move
                + " Never end the turn without saying anything."
            ),
        }
        loop_state = kwargs.get("_mastery_loop_state")
        if isinstance(loop_state, dict):
            loop_state["grade_mastered"] = bool(mastered)
        return _json_result(payload, meta_key="mastery_grade")


class MasteryAssessTool(BaseTool):
    """Record the qualitative (CONCEPT / DESIGN) gate from a Feynman check."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_assess",
            description=(
                "Record your judgement of a CONCEPT or DESIGN objective after the "
                "learner explains it in their own words (a Feynman-style check). "
                "Pass passed=true only when the explanation is correct and "
                "complete enough to count as mastery — this is the gate for these "
                "objective types. For MEMORY / PROCEDURE objectives use "
                "mastery_quiz + mastery_grade instead."
            ),
            parameters=[
                ToolParameter(
                    name="knowledge_point_id",
                    type="string",
                    description="Objective id from mastery_status (verbatim).",
                ),
                ToolParameter(
                    name="passed",
                    type="boolean",
                    description="True if the explanation demonstrates mastery.",
                ),
                ToolParameter(
                    name="feedback",
                    type="string",
                    description="Short note on what was strong or missing (stored as evidence).",
                    required=False,
                ),
                ToolParameter(
                    name="correct_answer",
                    type="string",
                    description="The reference answer the learner should have produced, after a wrong attempt.",
                    required=False,
                ),
                ToolParameter(
                    name="reasoning_steps",
                    type="string",
                    description="The correct reasoning chain, one step per line.",
                    required=False,
                ),
                ToolParameter(
                    name="points",
                    type="string",
                    description="Per-point rubric, one line per point: point | correct/partial/wrong | correction.",
                    required=False,
                ),
                ToolParameter(
                    name="error_pattern",
                    type="string",
                    description="The specific misconception or error pattern to avoid next time.",
                    required=False,
                ),
                ToolParameter(
                    name="variant_question",
                    type="string",
                    description="One same-objective transfer question to answer after reading the correction.",
                    required=False,
                ),
                ToolParameter(
                    name="drill_point",
                    type="string",
                    description="The single rubric point this micro-drill targets.",
                    required=False,
                ),
                ToolParameter(
                    name="drill_question",
                    type="string",
                    description="One short check on the wrong point (single choice, 10-20 seconds).",
                    required=False,
                ),
                ToolParameter(
                    name="drill_options",
                    type="string",
                    description="Four answer options for the micro-drill, one per line.",
                    required=False,
                ),
                ToolParameter(
                    name="drill_answer",
                    type="string",
                    description="Correct option label for the micro-drill (A/B/C/D).",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_assess", kwargs)
        if refusal is not None:
            return refusal
        already = _card_already_result(kwargs)
        if already is not None:
            return already
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        from deeptutor.learning.scheduler import SpacedRepetitionScheduler

        kp_id = str(kwargs.get("knowledge_point_id") or "").strip()
        if not kp_id:
            return ToolResult(content="mastery_assess needs a knowledge_point_id.", success=False)
        passed = _reads_as_true(kwargs.get("passed"))
        feedback = str(kwargs.get("feedback") or "").strip()
        correct_answer = str(kwargs.get("correct_answer") or "").strip()[:4000]
        reasoning_steps = str(kwargs.get("reasoning_steps") or "").strip()[:4000]
        points = str(kwargs.get("points") or "").strip()[:4000]
        covered_points, missing_points = split_rubric_points(points)
        withheld = _pass_withheld_reason(points) if passed else ""
        passed = passed and not withheld
        error_pattern = str(kwargs.get("error_pattern") or "").strip()[:1000]
        variant_question = str(kwargs.get("variant_question") or "").strip()[:2000]
        drill_point = str(kwargs.get("drill_point") or "").strip()[:300]
        drill_question = str(kwargs.get("drill_question") or "").strip()[:1000]
        drill_options = [line.strip() for line in str(kwargs.get("drill_options") or "").splitlines() if line.strip()][:6]
        drill_answer = str(kwargs.get("drill_answer") or "").strip()[:10]
        remediation = ""
        if feedback or correct_answer or reasoning_steps or points or error_pattern or variant_question:
            sections = []
            if feedback:
                sections.append("## 点评\n" + feedback)
            if correct_answer:
                sections.append("## 正确作答\n" + correct_answer)
            if reasoning_steps:
                sections.append("## 推理链\n" + reasoning_steps)
            if error_pattern:
                sections.append("## 易错点\n" + error_pattern)
            if variant_question:
                sections.append("## 变式题\n" + variant_question)
            remediation = "\n\n".join(sections)

        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None:
            return _no_built_path_result("mastery_assess")
        kp, _, _ = find_knowledge_point(progress, kp_id)
        if kp is None:
            return ToolResult(
                content=f"Unknown objective {kp_id!r}; call mastery_status for valid ids.",
                success=False,
            )
        if kp.type not in QUALITATIVE_TYPES:
            return ToolResult(
                content=(
                    f"Objective {kp.name!r} is a {kp.type.value} type — gate it with "
                    "mastery_quiz + mastery_grade, not mastery_assess."
                ),
                success=False,
            )
        asked_about = str(getattr(kwargs.get("_mastery_policy"), "objective_id", "") or "")
        if asked_about and asked_about != kp_id:
            return ToolResult(
                content=(
                    f"The learner was asked to explain {asked_about!r}, not {kp_id!r}. "
                    "Nothing was recorded; assess the objective they explained."
                ),
                success=False,
            )
        if _nothing_to_assess(kwargs.get("_mastery_learner_message"), passed):
            return ToolResult(
                content=(
                    "Nothing was recorded, neither a pass nor a fail: the learner's message "
                    "does not explain this objective. Answer what they said, then ask them to "
                    "explain the idea in their own words with mastery_explain. Do not call "
                    "mastery_assess again until they have."
                ),
                success=False,
            )
        said = kwargs.get("_mastery_learner_message")
        if passed and said and copies_lesson(said, _lesson_on_the_card(progress, kp_id)):
            return ToolResult(
                content=(
                    "Nothing was recorded: the learner's answer repeats the lesson word for "
                    "word, which does not show that they understand it. Say so kindly, then "
                    "call mastery_explain without teaching_text, so that they answer without "
                    "the lesson in front of them."
                ),
                success=False,
            )
        from deeptutor.learning.service import MasteryInteractionError

        try:
            progress = service.record_qualitative_for_path(
                path_id,
                kp_id,
                passed=passed,
                evidence=feedback,
                scheduler=SpacedRepetitionScheduler(),
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
            )
        except MasteryInteractionError as exc:
            return ToolResult(content=str(exc), success=False)
        kp, _, _ = find_knowledge_point(progress, kp_id)
        assert kp is not None
        from deeptutor.capabilities.mastery.binding import asked_prompt

        await _sync_qualitative_to_question_bank(
            path_id=path_id,
            session_id=_resolve_session_id(kwargs),
            turn_id=_resolve_turn_id(kwargs),
            knowledge_point_id=kp_id,
            knowledge_point_name=kp.name,
            passed=passed,
            question=await asked_prompt(_resolve_session_id(kwargs), kp_id),
            answer=str(kwargs.get("_mastery_answer_text") or said or ""),
            answer_images=kwargs.get("_mastery_answer_images"),
            reference=correct_answer,
            comment="\n\n".join(
                part
                for part in (
                    feedback,
                    reasoning_steps and "**推理链**\n\n" + reasoning_steps,
                    error_pattern and "**易错点**\n\n" + error_pattern,
                )
                if part
            ),
            material_title=progress.name,
        )
        payload = {
            "knowledge_point_id": kp_id,
            "path_revision": progress.version,
            "passed": passed,
            "mastered": is_mastered(progress, kp),
            "mastery": round(display_mastery(progress, kp), 3),
            "feedback": feedback,
            "correct_answer": correct_answer,
            "reasoning_steps": reasoning_steps,
            "points": points,
            "covered": covered_points,
            "missing": missing_points,
            "next_suggestion": (
                "只补最关键的 1 个错点" if missing_points else "我看懂了，继续"
            ),
            "error_pattern": error_pattern,
            "variant_question": variant_question,
        }
        if withheld:
            payload["pass_withheld"] = (
                f"{withheld} The objective was recorded as NOT mastered. Do not tell the "
                "learner it is mastered; teach what is missing, then ask them to explain it again."
            )
        metadata = {"mastery_assess": payload}
        if remediation:
            rubric_rows = []
            for line in points.splitlines():
                cells = [cell.strip() for cell in line.split("|")]
                if len(cells) >= 2:
                    rubric_rows.append({
                        "point": cells[0],
                        "status": cells[1],
                        "correction": cells[2] if len(cells) > 2 else "",
                    })
            queue = _micro_drill_queue(points, kp_id)
            if queue:
                def remember_queue(tx):
                    tx.progress.micro_drill_queue = queue
                    tx.touch()

                try:
                    await asyncio.to_thread(service.store.mutate, path_id, remember_queue)
                except Exception:
                    logger.debug("micro drill queue write failed", exc_info=True)
            metadata["mastery_explain"] = {
                "knowledge_point_id": kp_id,
                "prompt": remediation,
                "focus": [],
                "points": points,
                "kind": "reteach",
                "feedback": {
                    "verdict": "wrong" if not passed else "partial",
                    "backInLearning": is_back_in_learning(progress, kp),
                    "summary": feedback,
                    "correctAnswer": correct_answer,
                    "reasoningSteps": [line.strip() for line in reasoning_steps.splitlines() if line.strip()],
                    "rubric": rubric_rows,
                    "covered": covered_points,
                    "missing": missing_points,
                    "nextSuggestion": (
                        "只补最关键的 1 个错点"
                        if missing_points
                        else "我看懂了，继续"
                    ),
                    "errorPattern": error_pattern,
                    "variantQuestion": variant_question,
                    # Nothing to put right when every point was right.
                    "nextActions": [
                        *(["micro_drill"] if missing_points else []),
                        "variant",
                        "continue",
                    ],
                    "recommended": "micro_drill" if drill_question else "continue",
                    "drill": {
                        "point": drill_point,
                        "question": drill_question,
                        "options": drill_options,
                        "answer": drill_answer,
                    } if drill_question else None,
                },
            }
        control_event = "assess_pass" if payload.get("passed") else "assess_fail"
        def mark_assess(tx):
            apply_control_transition(tx.progress, control_event)
            tx.touch()

        try:
            progress, _ = await asyncio.to_thread(
                service.store.mutate,
                path_id,
                mark_assess,
            )
        except Exception:
            logger.debug("control transition failed after assess", exc_info=True)
        end_turn = kwargs.get("_end_turn_on_card")
        if remediation and callable(end_turn):
            # The feedback card is this turn's artefact. A bare verdict has no
            # card, so ending here would leave the learner with a blank turn.
            end_turn()
        session_id = _resolve_session_id(kwargs)
        if session_id:
            from deeptutor.capabilities.mastery.binding import (
                remember_next_kp,
                remember_pending_assess,
            )

            await remember_pending_assess(session_id, "")
            await remember_next_kp(session_id, "")
            from deeptutor.services.session import get_session_store

            await get_session_store().update_session_preferences(
                session_id, {"mastery_control_state": ""}
            )
        step, do_next = _follow_path(kwargs, progress)
        payload["next"] = step.to_dict()
        if not remediation:
            payload["do_next"] = f"Tell the learner the verdict and why. {do_next}"
        return ToolResult(content=json.dumps(payload, ensure_ascii=False), metadata=metadata)


class MasterySkipQuestionTool(BaseTool):
    """Abandon the open question without inventing a graded result."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_skip_question",
            description=(
                "Abandon the currently open mastery question without grading "
                "it. This keeps every attempt and mastery level already earned, "
                "but gives no credit for the abandoned question. Use it only "
                "when the learner explicitly asks to skip this question or the "
                "question is unrecoverably stuck; if mastery_status reports an "
                "answered interaction, retry mastery_grade first."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_skip_question", kwargs)
        if refusal is not None:
            return refusal
        if not kwargs.get("_mastery_card_skip"):
            return ToolResult(
                content=(
                    "Do not abandon the open question on your own. To move on, "
                    "call mastery_quiz with the next question; it clears the old "
                    "card internally. Only the learner's own Skip control may "
                    "drop a question without a replacement."
                ),
                success=False,
            )
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()

        service = _new_service()
        if _load_path(service, path_id) is None:
            return _no_built_path_result("mastery_skip_question")

        interaction = service.store.get_active_interaction(path_id)
        progress, skipped = service.abandon_active_question(path_id)
        payload = {
            "status": "skipped" if skipped else "no_pending_question",
            "skipped": skipped,
            "path_revision": progress.version,
            "question_id": interaction.interaction_id if interaction is not None else "",
            "next": next_step(progress, mode=_mode_of(kwargs)).to_dict(),
            "instruction": (
                "The question was abandoned without an attempt or mastery credit. "
                "Continue from mastery_status.do_next, with a different question."
                if skipped
                else "No question was open; follow mastery_status.next."
            ),
        }
        return _json_result(payload, meta_key="mastery_skip_question")


async def _judge_by_new_key(
    service: Any, progress: LearningProgress, path_id: str, kwargs: dict[str, Any]
) -> tuple[Any, bool]:
    """Judge a written answer again after its reference answer was corrected.

    Returns the ruling, and whether one was needed but could not be had. The
    same question is meant that :meth:`LearningService.repair_question` finds.
    """
    from deeptutor.learning.written_answer import is_written, judge_written_answer

    expected = str(kwargs.get("expected_answer") or "").strip()
    question_id = str(kwargs.get("question_id") or "").strip()
    interaction = (
        service.store.get_interaction(path_id, question_id)
        if question_id
        else service.store.get_active_interaction(path_id)
    )
    if interaction is None and not question_id:
        latest = next((a for a in reversed(progress.quiz_attempts) if not a.voided), None)
        if latest is not None:
            interaction = service.store.get_interaction(path_id, latest.question_id)
    if interaction is None or not expected or not is_written(interaction.question):
        return None, False
    answer = str(interaction.user_answer or "").strip()
    if interaction.status != InteractionStatus.GRADED or not answer:
        return None, False
    question = interaction.question.model_copy(update={"expected_answer": expected})
    ruling = await judge_written_answer(question, answer)
    return ruling, ruling is None


class MasteryRepairQuestionTool(BaseTool):
    """Void or re-key an invalid question so it cannot keep poisoning mastery."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_repair_question",
            description=(
                "Repair an invalid mastery question or an incorrect answer key. "
                "action='void' removes the attempt from mastery, errors, review, "
                "and the question bank's wrong-answer set. action='correct' "
                "writes the true expected answer and re-grades the stored reply. "
                "Use this when the learner reports a bad question; do not keep "
                "quizzing the same objective on a known-wrong key."
            ),
            parameters=[
                ToolParameter(
                    name="action",
                    type="string",
                    description="void | correct",
                    enum=["void", "correct"],
                ),
                ToolParameter(
                    name="reason",
                    type="string",
                    description="Why this question or answer key is being repaired.",
                ),
                ToolParameter(
                    name="question_id",
                    type="string",
                    description="Question to repair. Defaults to the active or latest question.",
                    required=False,
                ),
                ToolParameter(
                    name="expected_answer",
                    type="string",
                    description="The corrected answer key. Required when action is correct. For choice questions, pass the exact full body text of the correct option, never its letter.",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_repair_question", kwargs)
        if refusal is not None:
            return refusal
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        from deeptutor.learning.scheduler import SpacedRepetitionScheduler
        from deeptutor.learning.service import MasteryInteractionError

        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None:
            return _no_built_path_result("mastery_repair_question")
        action = str(kwargs.get("action") or "").strip().lower()
        ruling = None
        if action == "correct":
            ruling, unjudged = await _judge_by_new_key(service, progress, path_id, kwargs)
            if unjudged:
                return ToolResult(
                    content=(
                        "Not repaired: the written answer could not be judged against the new "
                        "key just now. Void the question instead, or try once more."
                    ),
                    success=False,
                )
        try:
            progress, details = service.repair_question(
                path_id,
                str(kwargs.get("question_id") or "").strip(),
                action=action,
                expected_answer=str(kwargs.get("expected_answer") or ""),
                reason=str(kwargs.get("reason") or ""),
                ruling=ruling,
                # The tutor proposes the new key while discussing this very
                # answer, so it may clear the mistake but not prove mastery.
                credit=False,
                scheduler=SpacedRepetitionScheduler(),
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
            )
        except MasteryInteractionError as exc:
            return ToolResult(content=str(exc), success=False)

        kp, _, section_title = find_knowledge_point(progress, details["knowledge_point_id"])
        if details["session_id"] and details["question_id"]:
            pending = PendingQuestion(
                question_id=details["question_id"],
                knowledge_point_id=details["knowledge_point_id"],
                module_id=details["module_id"],
                prompt=details["prompt"],
                question_type=details["question_type"] or "short",
                expected_answer=details["expected_answer"],
                explanation=(
                    f"Voided invalid question: {details['reason']}"
                    if details["action"] == "void"
                    else details["explanation"]
                ),
                difficulty=details["difficulty"],
            )
            await _sync_mastery_attempt_to_question_bank(
                path_id=path_id,
                session_id=details["session_id"],
                turn_id=details["turn_id"],
                pending=pending,
                user_answer=details["user_answer"],
                is_correct=False if details["action"] == "void" else bool(details["is_correct"]),
                result="voided" if details["action"] == "void" else "",
                choice_options=details["options"] or None,
                correct_answer=details["expected_answer"],
                section_title=section_title or (kp.name if kp is not None else ""),
            )
        step, do_next = _follow_path(kwargs, progress)
        payload = {
            "status": "repaired",
            "action": details["action"],
            "question_id": details["question_id"],
            "knowledge_point_id": details["knowledge_point_id"],
            "path_revision": progress.version,
            "is_correct": details["is_correct"],
            "mastery": round(display_mastery(progress, kp), 3) if kp is not None else 0.0,
            "mastered": is_mastered(progress, kp) if kp is not None else False,
            "next": step.to_dict(),
            "instruction": (
                "The invalid question no longer counts as learner error. "
                if details["action"] == "void"
                else "The answer key was corrected and the stored reply was re-graded. "
            )
            + do_next,
        }
        return _json_result(payload, meta_key="mastery_repair_question")


class MasteryDeferObjectiveTool(BaseTool):
    """Leave the current objective for later without claiming it is mastered."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_defer_objective",
            description=(
                "Temporarily defer the current (or named) objective and continue "
                "with the next eligible one. This does not mark the objective "
                "mastered and does not write a learner override. Use it only when "
                "the learner explicitly asks to move on for now. To drop only a "
                "question, pose a different one with mastery_quiz instead."
            ),
            parameters=[
                ToolParameter(
                    name="knowledge_point_id",
                    type="string",
                    description="Objective to defer. Defaults to the current next objective.",
                    required=False,
                ),
                ToolParameter(
                    name="reason",
                    type="string",
                    description="Optional note for why this objective is deferred.",
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_defer_objective", kwargs)
        if refusal is not None:
            return refusal
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        from deeptutor.learning.service import MasteryInteractionError

        service = _new_service()
        if _load_path(service, path_id) is None:
            return _no_built_path_result("mastery_defer_objective")
        try:
            progress, details = service.defer_objective(
                path_id,
                str(kwargs.get("knowledge_point_id") or "").strip(),
                note=str(kwargs.get("reason") or ""),
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
            )
        except MasteryInteractionError as exc:
            return ToolResult(content=str(exc), success=False)
        kp, _, _ = find_knowledge_point(progress, details["knowledge_point_id"])
        step, do_next = _follow_path(kwargs, progress)
        payload = {
            "status": "deferred",
            "knowledge_point_id": details["knowledge_point_id"],
            "path_revision": progress.version,
            "mastered": is_mastered(progress, kp) if kp is not None else False,
            "abandoned_question": details["abandoned_question"],
            "next": step.to_dict(),
            "map": map_summary(progress),
            "instruction": (
                "The objective is deferred, not mastered: do not treat this as "
                f"clearing the gate. {do_next}"
            ),
        }
        return _json_result(payload, meta_key="mastery_defer_objective")


_PAGES_PARAMETER = {
    "type": "array",
    "items": {"type": "string"},
    "description": (
        "The pages that teach it, as the notes from mastery_materials name them, such as "
        "['A12-14', 'B3']. Its lesson opens there."
    ),
}


class MasteryMaterialsTool(BaseTool):
    """The notes on every page of the learner's materials, to design the outline from."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_materials",
            description=(
                "Get notes on everything in the learner's materials for this goal, from the first "
                "page to the last. Call it before you design or extend the outline, once the "
                "learner has answered your first questions: they have been read behind these "
                "questions, and it waits for the rest. Each note names its pages, such as A12-14, "
                "and the knowledge points in mastery_build take these names."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_materials", kwargs)
        if refusal is not None:
            return refusal
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        return await notes_for(kwargs, path_id)


class MasteryBuildTool(BaseTool):
    """Create / extend the skill map from objectives the tutor designed."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_build",
            description=(
                "Create or extend the learner's mastery goal. Design modules and "
                "their knowledge points from the notes on the learner's materials "
                "(mastery_materials; rag for the rest of a knowledge base) and "
                "pass them here, with a short path_name the learner will "
                "recognise. Each "
                "module needs an 'objective': one sentence saying what the "
                "learner can do once it is cleared — it is shown beside the "
                "module and is the contract mastery_revise reshapes its "
                "knowledge points against. Each knowledge point needs a 'type': "
                "memory (facts), procedure (step-by-step skills), concept (ideas "
                "to understand), or design (open-ended judgement). Use "
                "mode='replace' to start a new outline — semantically new "
                "objectives get fresh IDs and do not inherit previous mastery — "
                "or 'append' to add to an existing path. An outline of more than "
                "about 40 knowledge points goes in several calls: the first with "
                "'replace', the next ones with 'append'."
            ),
            parameters=[
                ToolParameter(
                    name="modules",
                    type="array",
                    description=(
                        "Ordered modules: each {name, objective, knowledge_points: "
                        "[{name, type, pages}]}. objective is one sentence naming the "
                        "ability this module delivers. type is one of "
                        "memory/procedure/concept/design."
                    ),
                    items={
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "objective": {
                                "type": "string",
                                "description": (
                                    "What the learner can do once this module is "
                                    "cleared, as one sentence."
                                ),
                            },
                            "knowledge_points": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "type": {
                                            "type": "string",
                                            "enum": sorted(_ALLOWED_KP_TYPES),
                                        },
                                        "pages": _PAGES_PARAMETER,
                                        "client_ref": {
                                            "type": "string",
                                            "description": (
                                                "Request-local alias for this new knowledge "
                                                "point. Use it in prerequisite_refs."
                                            ),
                                        },
                                        "prerequisite_refs": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                            "description": (
                                                "Required objectives. In append mode use an "
                                                "existing map id or a client_ref from this call."
                                            ),
                                        },
                                        "topic_source_refs": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                            "description": (
                                                "Non-goal source ids reported by mastery_status."
                                            ),
                                        },
                                    },
                                    "required": ["name"],
                                },
                            },
                        },
                        "required": ["name", "objective", "knowledge_points"],
                    },
                ),
                ToolParameter(
                    name="path_name",
                    type="string",
                    description=(
                        "What to call this path — a short course title the "
                        "learner will recognise in their dashboard, such as "
                        "'Quadratic equations'. Used only when the path has no "
                        "name yet; rebuilding a named path keeps its name, and "
                        "renaming one is the learner's own call."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="mode",
                    type="string",
                    description="'replace' (default) starts a new outline with "
                    "fresh IDs for new objectives; 'append' adds modules.",
                    required=False,
                    default="replace",
                    enum=["replace", "append"],
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_build", kwargs)
        if refusal is not None:
            return refusal
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()
        mode = str(kwargs.get("mode") or "replace").strip().lower()
        if mode not in {"replace", "append"}:
            mode = "replace"

        outline = await OutlineCall.of(kwargs, path_id)
        if (notes := await outline.notes_first()) is not None:
            return notes
        service = _new_service()
        new_modules, relation_refs, error = _parse_modules_with_refs(
            kwargs.get("modules"),
            path_id,
            0,
            fallback_module_name=str(kwargs.get("path_name") or "").strip()[:200],
            places_of=outline.places,
        )
        if error:
            return ToolResult(content=error, success=False)

        try:
            progress = service.replace_modules_for_path(
                path_id,
                new_modules,
                append=mode == "append",
                name=str(kwargs.get("path_name") or ""),
                event_type="path.built",
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
                relation_refs=relation_refs,
                identity_mode="semantic" if mode != "append" else "explicit",
            )
        except ObjectiveRelationError as exc:
            return ToolResult(content=str(exc), success=False)
        kp_count = sum(len(m.knowledge_points) for m in new_modules)
        _, do_next = _follow_path(kwargs, progress)
        return _json_result(
            {
                "status": "built",
                "path_revision": progress.version,
                "mode": mode,
                # The name in effect, which is not necessarily the one passed:
                # an already-named path keeps the name the learner sees.
                "path_name": path_display_name(progress),
                "modules_added": len(new_modules),
                "knowledge_points_added": kp_count,
                "map": map_summary(progress),
                **await outline.stored(progress.modules),
                "do_next": do_next,
            },
            meta_key="mastery_build",
        )


class MasteryModeTool(BaseTool):
    """Move this conversation between designing, learning and reviewing.

    The mode is what the sitting is *doing*: it picks the tutor's framing and
    decides which tools will run. It is state on the conversation, not a
    property of it, so nobody has to open a new one to fix a knowledge point
    mid-lesson — and the learner sees the change, because the mode is shown
    above the transcript and they can press it themselves.

    The new mode's instructions come back in the result on purpose. The system
    prompt above was assembled before this turn's first round and still
    describes the mode the turn opened in; a tool result is the only thing that
    can correct that without waiting for the next turn.
    """

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_mode",
            description=(
                "Switch what this conversation is doing: 'outline' to design "
                "or change the outline, 'study' to work it forward, 'review' to "
                "re-test what is already mastered. Call it when the learner "
                "asks for something the current mode's tools cannot do — a "
                "refused tool names the mode it needs. Say what you are "
                "switching to and why: the learner sees the mode above the "
                "conversation and can change it themselves."
            ),
            parameters=[
                ToolParameter(
                    name="mode",
                    type="string",
                    description="outline | study | review",
                    enum=list(MODES),
                ),
                ToolParameter(
                    name="reason",
                    type="string",
                    description=(
                        "One short phrase for why, in the learner's language. "
                        "Shown with the mode change."
                    ),
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()

        requested = str(kwargs.get("mode") or "").strip().lower()
        if requested not in MODES:
            return ToolResult(
                content=(
                    f"{requested!r} is not a mode. Use one of: "
                    f"{', '.join(repr(mode) for mode in MODES)}."
                ),
                success=False,
            )

        current = _mode_of(kwargs)
        service = _new_service()
        loop_state = kwargs.get("_mastery_loop_state")
        progress = _load_path(service, path_id)
        has_outline = progress is not None and any(
            module.knowledge_points for module in progress.modules
        )
        refusal = admission_error(requested, has_outline=has_outline)
        if refusal:
            return ToolResult(content=refusal, success=False)

        bind = kwargs.get("_bind_active_mode")
        if callable(bind):
            bind(requested)
        from deeptutor.capabilities.mastery.binding import change_mode

        transition = await change_mode(
            _resolve_session_id(kwargs), path_id, requested, service.store
        )
        if requested == "study" and progress is not None:
            next_kp = _learning_next(progress)
            if next_kp is not None and next_kp.knowledge_point_id:
                from deeptutor.services.session import get_session_store

                await get_session_store().update_session_preferences(
                    _resolve_session_id(kwargs),
                    {
                        "mastery_objective_id": next_kp.knowledge_point_id,
                        "mastery_group_id": f"{path_id}:{next_kp.knowledge_point_id}",
                    },
                )
        if isinstance(loop_state, dict) and transition:
            # Review just handed the learner to study. The first study card
            # must teach; the durable flag lives in session preferences.
            loop_state["review_handoff_pending"] = True
            loop_state["review_handoff_explained"] = False
        next_payload = None
        if requested == "study" and progress is not None:
            next_kp = _learning_next(progress)
            if next_kp is not None:
                next_payload = {
                    "knowledge_point_id": next_kp.knowledge_point_id,
                    "knowledge_point_name": next_kp.knowledge_point_name,
                }
        return _json_result(
            {
                "status": "unchanged" if requested == current else "switched",
                "previous_mode": current,
                "mode": requested,
                # The framing for the mode just entered: the system prompt
                # still describes the one this turn opened in.
                "instructions": _mode_instructions(requested),
                "next_objective": next_payload,
                "reason": str(kwargs.get("reason") or "").strip()[:200],
            },
            meta_key="mastery_mode",
        )


class MasteryProfileTool(BaseTool):
    """Record what the learner said about themselves.

    Intake is not a form and not a moment. The first session asks; later
    sessions correct — "I've done linear algebra since", "I have less time now" — and
    both go through here, merging rather than replacing so one correction
    never silently wipes the other three answers.

    Deliberately *not* a read tool: ``mastery_status`` returns the profile
    every round, so a second way to read it could only disagree with the first.
    """

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_profile",
            description=(
                "Record what the learner told you about themselves for this "
                "mastery goal: what they can already do, what finishing means "
                "to them, how much time they have, and how they want it "
                "taught. Call it during intake — before designing the outline "
                "— and again whenever they correct one of these. Pass only the "
                "fields they actually spoke to; omitted fields keep what they "
                "said before. Never invent an answer they did not give."
            ),
            parameters=[
                ToolParameter(
                    name="prior_knowledge",
                    type="string",
                    description=(
                        "What they can already do in this subject, in their own "
                        "words. Where the outline starts."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="target_level",
                    type="string",
                    description=(
                        "What 'done' means to them — the ability they want, not "
                        "the topics they want covered."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="time_budget",
                    type="string",
                    description=(
                        "How much time they have, as they said it ('two weeks, one "
                        "hour each evening'). Sizes the outline."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="preferences",
                    type="string",
                    description=(
                        "How they want it taught: language, worked examples over "
                        "prose, intuition before formalism."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="teaching_strategy",
                    type="string",
                    description=(
                        "Use 'teach_first' only when the learner asks to be taught before being "
                        "quizzed, or says the subject is new to them; use 'probe_first' when "
                        "they want the question first."
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="notes",
                    type="string",
                    description=("Anything else worth carrying that the fields above do not hold."),
                    required=False,
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()

        fields = {
            key: kwargs[key]
            for key in (
                "prior_knowledge",
                "target_level",
                "time_budget",
                "preferences",
                "teaching_strategy",
                "notes",
            )
            if key in kwargs and kwargs[key] is not None
        }
        if not fields:
            return ToolResult(
                content=(
                    "mastery_profile needs at least one of prior_knowledge, "
                    "target_level, time_budget, preferences, teaching_strategy or notes — pass what "
                    "the learner actually told you."
                ),
                success=False,
            )
        if "teaching_strategy" in fields and fields["teaching_strategy"] not in {
            "probe_first",
            "teach_first",
        }:
            return ToolResult(
                content="teaching_strategy must be probe_first or teach_first.",
                success=False,
            )

        service = _new_service()
        progress, changed = service.record_learner_profile(
            path_id,
            fields=fields,
            session_id=_resolve_session_id(kwargs),
            turn_id=_resolve_turn_id(kwargs),
        )
        follow: dict[str, Any] = {}
        if "teaching_strategy" in changed and any(m.knowledge_points for m in progress.modules):
            # Taught first means no opening diagnosis, so the next step is another one.
            step, do_next = _follow_path(kwargs, progress)
            follow = {"next": step.to_dict(), "do_next": do_next}
        return _json_result(
            {
                "status": "recorded",
                "path_revision": progress.version,
                # What actually changed, not what was passed: re-sending an
                # unchanged answer must not read back as new information.
                "updated_fields": changed,
                **_profile_status(progress),
                **follow,
            },
            meta_key="mastery_profile",
        )


class MasteryReviseTool(BaseTool):
    """Reshape one module's knowledge points without moving its goalposts.

    ``mastery_build`` is the blunt instrument: it replaces the whole outline,
    which is right when the learner wants a different course and catastrophic
    when they only dislike one waypoint. This tool is the surgical one, and it
    is bounded by the module objective written when the outline was designed —
    the tutor may reword, retype, drop and add knowledge points, but the
    ability the module promises stays fixed. That is what keeps "I don't like
    this one" from quietly turning into a different module.

    Two invariants protect the gate:

    * A rewritten knowledge point gets a **fresh id**, so the evidence that
      cleared the old wording is not silently claimed for the new one. The
      engine drops that point's stale state itself (``replace_modules``); the
      result names what was reset so the tutor can tell the learner.
    * A **mastered** knowledge point is refused, for rewrite and removal
      alike. It is proven work, and erasing it to satisfy a passing dislike
      would delete the one thing the learner cannot re-earn for free.
    """

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_revise",
            description=(
                "Reshape the knowledge points inside ONE module of the current "
                "mastery goal, keeping the module's objective unchanged. Use it "
                "when the learner objects to specific knowledge points — too "
                "easy, too advanced, badly worded, not what they meant, or "
                "something missing. Every revision must still serve the "
                "module's stated objective (read it from mastery_status); when "
                "the learner wants something the objective does not cover, say "
                "so and offer mastery_build instead of quietly widening the "
                "module. Rewriting a knowledge point resets its progress; a "
                "knowledge point the learner has already mastered cannot be "
                "rewritten or removed."
            ),
            parameters=[
                ToolParameter(
                    name="module_id",
                    type="string",
                    description=(
                        "Which module to revise. Copy it verbatim from mastery_status's map."
                    ),
                ),
                ToolParameter(
                    name="rewrite",
                    type="array",
                    description=(
                        "Knowledge points to restate: each {knowledge_point_id, "
                        "name, type, pages}. type and pages are optional and keep "
                        "their current value when omitted."
                    ),
                    required=False,
                    items={
                        "type": "object",
                        "properties": {
                            "knowledge_point_id": {"type": "string"},
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": sorted(_ALLOWED_KP_TYPES)},
                            "pages": _PAGES_PARAMETER,
                            "prerequisite_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": (
                                    "Omit to inherit; [] explicitly clears required objectives."
                                ),
                            },
                            "topic_source_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Omit to inherit; [] explicitly clears sources.",
                            },
                        },
                        "required": ["knowledge_point_id", "name"],
                    },
                ),
                ToolParameter(
                    name="add",
                    type="array",
                    description=(
                        "Knowledge points to append to this module: each {name, type, pages}."
                    ),
                    required=False,
                    items={
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": sorted(_ALLOWED_KP_TYPES)},
                            "pages": _PAGES_PARAMETER,
                            "prerequisite_ids": {"type": "array", "items": {"type": "string"}},
                            "topic_source_ids": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["name"],
                    },
                ),
                ToolParameter(
                    name="remove",
                    type="array",
                    description="Knowledge point ids to drop from this module.",
                    required=False,
                    items={"type": "string"},
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        refusal = _wrong_mode_result("mastery_revise", kwargs)
        if refusal is not None:
            return refusal
        path_id = _resolve_path_id(kwargs)
        if not path_id:
            return _no_path_result()

        service = _new_service()
        progress = _load_path(service, path_id)
        if progress is None or not progress.modules:
            return _no_built_path_result("mastery_revise")

        module_id = str(kwargs.get("module_id") or "").strip()
        target = next((m for m in progress.modules if m.id == module_id), None)
        if target is None:
            known = ", ".join(f"{m.id!r} ({m.name})" for m in progress.modules)
            return ToolResult(
                content=(f"No module {module_id!r} in this mastery goal. Revise one of: {known}."),
                success=False,
            )

        removals = {
            str(raw or "").strip() for raw in (kwargs.get("remove") or []) if str(raw or "").strip()
        }
        blocked_by = [
            f"{point.name!r} ({point.id})"
            for module in progress.modules
            for point in module.knowledge_points
            if point.id not in removals and any(ref in removals for ref in point.prerequisite_ids)
        ]
        if blocked_by:
            return ToolResult(
                content=(
                    "Those knowledge points are still required by: "
                    + ", ".join(blocked_by)
                    + ". Remove or change those prerequisites first."
                ),
                success=False,
            )

        outline = await OutlineCall.of(kwargs, path_id)
        revised, error, reset_names, rewrite_ids = _revise_points(
            progress, target, kwargs, places_of=outline.places
        )
        if error:
            return ToolResult(content=error, success=False)

        applied = [
            module.model_copy(deep=True, update={"knowledge_points": revised})
            if module.id == target.id
            else module.model_copy(deep=True)
            for module in sorted(progress.modules, key=lambda m: m.order)
        ]
        for module in applied:
            for point in module.knowledge_points:
                point.prerequisite_ids = [
                    rewrite_ids.get(ref, ref) for ref in point.prerequisite_ids
                ]
        try:
            progress = service.replace_modules_for_path(
                path_id,
                applied,
                event_type="path.module_revised",
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
                identity_mode="explicit",
            )
        except ObjectiveRelationError as exc:
            return ToolResult(content=str(exc), success=False)
        _, do_next = _follow_path(kwargs, progress)
        return _json_result(
            {
                "status": "revised",
                "path_revision": progress.version,
                "module_id": target.id,
                "module_name": target.name,
                # Echoed so the tutor reports the revision against the promise
                # it was allowed to keep, not against its own recollection.
                "module_objective": target.objective,
                "knowledge_points": [
                    {
                        "id": kp.id,
                        "name": kp.name,
                        "type": kp.type.value,
                        "prerequisite_ids": kp.prerequisite_ids,
                        "topic_source_ids": kp.topic_source_ids,
                    }
                    for kp in revised
                ],
                "progress_reset": reset_names,
                "map": map_summary(progress),
                "do_next": do_next,
            },
            meta_key="mastery_revise",
        )


class MasteryPathsTool(BaseTool):
    """List every path the learner owns and which one this turn is on."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_paths",
            description=(
                "List every mastery path this learner has — name, how many "
                "objectives are mastered vs still being learned, reviews due, "
                "and which one this conversation is currently on. Use it when "
                "the learner asks what they are studying or what is finished."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        service = _new_service()
        active = _resolve_path_id(kwargs)
        overviews = await asyncio.to_thread(service.list_path_overviews)
        # A path with no objectives is one nobody has built yet; listing it
        # would offer the model an id that teaches nothing.
        paths = [
            {**overview, "active": overview["path_id"] == active}
            for overview in overviews
            if overview["objectives"] > 0
        ]
        return _json_result(
            {
                "active_path_id": active,
                "paths": paths,
                "instruction": f"This only lists them. To continue another one, {OPEN_OTHER_GOAL}.",
            },
            meta_key="mastery_paths",
        )


class MasterySwitchTool(BaseTool):
    """Point this conversation at a different mastery path."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_switch",
            description=(
                "Put this conversation on a path the learner has asked for — "
                "by name, or by clearly asking to start or return to it. The "
                "path keeps all of its own progress; the conversation follows "
                "it from now on, including on later turns, and stops being "
                "filed under the path it was on. Because of that, switch only "
                "on what the learner actually asked for: if their request "
                "could mean either of two paths, ask which before switching. "
                "Call mastery_paths first for valid ids, and mastery_status "
                "afterwards to see where the new path stands."
            ),
            parameters=[
                ToolParameter(
                    name="path_id",
                    type="string",
                    description="Path id from mastery_paths (verbatim).",
                )
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.capabilities.mastery.binding import (
            PathBindingError,
            rebind_active_path,
        )

        requested = str(kwargs.get("path_id") or "").strip()
        if not requested:
            return ToolResult(
                content="mastery_switch needs a path_id; call mastery_paths for the ids.",
                success=False,
            )
        previous = _resolve_path_id(kwargs)
        try:
            active = await rebind_active_path(
                path_id=requested,
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
                bind_turn=kwargs.get("_bind_active_path"),
            )
        except PathBindingError as exc:
            return ToolResult(content=str(exc), success=False)
        return _json_result(
            {
                "status": "switched",
                "previous_path_id": previous,
                "active_path_id": active,
                "instruction": (
                    "This conversation now follows that path. If it changed, "
                    "DeepSteam will load its materials on the next turn."
                ),
            },
            meta_key="mastery_switch",
        )


class MasteryLeaveTool(BaseTool):
    """Detach this conversation from the named path it was following."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="mastery_leave",
            description=(
                "Stop following the current mastery path in this conversation. "
                "The path keeps every bit of its progress and can be resumed "
                "any time with mastery_switch; this conversation falls back to "
                "a scratch path of its own, so the learner can start something "
                "new here. Use it when the learner says they are done with the "
                "course for now, or wants to work on something unrelated."
            ),
            parameters=[],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        from deeptutor.capabilities.mastery.binding import (
            PathBindingError,
            leave_active_path,
        )

        previous = _resolve_path_id(kwargs)
        try:
            active = await leave_active_path(
                session_id=_resolve_session_id(kwargs),
                turn_id=_resolve_turn_id(kwargs),
                bind_turn=kwargs.get("_bind_active_path"),
            )
        except PathBindingError as exc:
            return ToolResult(content=str(exc), success=False)
        return _json_result(
            {
                "status": "left",
                "previous_path_id": previous,
                "active_path_id": active,
                "instruction": (
                    "That path is untouched and resumable with mastery_switch. "
                    "This conversation is now on its own scratch path."
                ),
            },
            meta_key="mastery_leave",
        )


# Ordered by how well each key names the thing for a learner: a real name
# first, a description only when there is nothing better, the raw id last.
_KP_NAME_KEYS = ("name", "title", "label", "objective", "topic", "description", "id")
_MODULE_NAME_KEYS = ("name", "title", "label", "module", "id")
_KP_LIST_KEYS = ("knowledge_points", "objectives", "points", "items")
#: Where a module's one-sentence purpose may arrive. ``objective`` is what the
#: schema asks for; the rest are the substitutions models actually make. Kept
#: in the same spirit as ``_MODULE_NAME_KEYS`` — read the meaning, not the key.
_MODULE_OBJECTIVE_KEYS = ("objective", "goal", "purpose", "summary", "description")
#: One sentence, matching ``topic_generation._MAX_MODULE_OBJECTIVE``.
_MAX_MODULE_OBJECTIVE = 300


def _humanized(value: str) -> str:
    """Turn an identifier-shaped name into a readable one.

    Models that answer with ``{"id": "concept_framework"}`` mean the words,
    not the key. Only reshape when the value really looks like an ASCII
    identifier — CJK names carry no separators and must survive untouched.
    """
    if " " in value or not value.isascii():
        return value
    if "_" not in value and "-" not in value:
        return value
    return re.sub(r"[_-]+", " ", value).strip().title()


def _display_name(raw: Any, keys: tuple[str, ...]) -> str:
    """First readable name *raw* offers under *keys*, or ``""``."""
    if isinstance(raw, str):
        return _humanized(raw.strip())[:200]
    if not isinstance(raw, dict):
        return ""
    for key in keys:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return _humanized(value.strip())[:200]
    return ""


def _module_objective(raw: Any) -> str:
    """The module's stated purpose, or ``""`` when it declared none.

    Optional by design: an outline built before objectives existed, or by a
    model that ignored the field, must still produce a usable module.
    """
    if not isinstance(raw, dict):
        return ""
    for key in _MODULE_OBJECTIVE_KEYS:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:_MAX_MODULE_OBJECTIVE]
    return ""


def _raw_knowledge_points(raw: dict[str, Any]) -> list[Any] | None:
    """The knowledge-point list *raw* declares, or ``None`` if it declares none."""
    for key in _KP_LIST_KEYS:
        value = raw.get(key)
        if isinstance(value, list):
            return value
    return None


def _normalized_module_tree(
    raw_modules: Any, fallback_module_name: str
) -> list[tuple[str, str, list[Any]]]:
    """Reduce whatever the model emitted to ``[(name, objective, knowledge points)]``.

    The tool schema asks for ``[{name, knowledge_points: [{name, type}]}]``, but
    DeepTutor runs on whatever model the learner brings, and smaller ones
    routinely answer with ``objectives`` instead of ``modules``, ``title``
    instead of ``name``, bare strings instead of knowledge-point objects, or a
    flat objective list with no module layer at all (#1019). Every one of those
    used to be dropped silently, leaving an empty path and no error the learner
    could see. Read the meaning instead of rejecting the shape.
    """
    if isinstance(raw_modules, dict):
        for key in ("modules", *_KP_LIST_KEYS):
            value = raw_modules.get(key)
            if isinstance(value, list):
                raw_modules = value
                break
    if not isinstance(raw_modules, list):
        return []

    entries: list[tuple[str, str, list[Any]]] = []
    flat: list[Any] = []
    for raw in raw_modules:
        nested = _raw_knowledge_points(raw) if isinstance(raw, dict) else None
        if nested:
            entries.append((_display_name(raw, _MODULE_NAME_KEYS), _module_objective(raw), nested))
        elif nested is None:
            # No knowledge-point list at all: the model flattened the tree and
            # this entry is itself an objective.
            flat.append(raw)
    if flat:
        # A flattened tree states no module purpose — there was no module layer
        # to state it on.
        entries.append((fallback_module_name, "", flat))
    return entries


#: Waypoints one module may hold, matching
#: ``topic_generation._MAX_OBJECTIVES_PER_MODULE``. A module the tutor keeps
#: adding to stops being a module.
_MAX_POINTS_PER_MODULE = 7


def _revised_point_id(module_id: str, taken: set[str]) -> str:
    """A knowledge point id not already used anywhere on this path.

    Rewrites and additions both need one. Ids are never reused: a retired id's
    attempts, errors and repetition state are dropped by the engine, and
    handing that id to a *different* objective would resurrect them as
    evidence for something the learner never answered.
    """
    index = 0
    while True:
        candidate = f"{module_id}_kp{index}"
        if candidate not in taken:
            taken.add(candidate)
            return candidate
        index += 1


#: "酶动力学 [A12-14]": the notes begin like that, and some models copy it into the name.
_PAGES_IN_NAME = re.compile(r"\s*[\[【](?P<pages>[A-Z]{1,2}\d[-–—\dA-Z\s,，、]*)[\]】]\s*$")


def _name_and_places(raw: Any, places_of: PlacesOf) -> tuple[str, list[SourcePlace]]:
    """What a knowledge point is called, and the pages it is taught from."""
    name = _display_name(raw, _KP_NAME_KEYS)
    places = places_of(raw.get("pages")) if isinstance(raw, dict) else []
    if match := _PAGES_IN_NAME.search(name):
        there = places_of(match["pages"])
        if there:
            return name[: match.start()].rstrip(), places or there
    return name, places


def _with_sources(refs: list[str], places: list[SourcePlace]) -> list[str]:
    """The sources that are named, and the ones that the pages belong to."""
    return list(dict.fromkeys([*refs, *(place.source_id for place in places if place.source_id)]))


def _revise_points(
    progress: LearningProgress,
    module: LearningModule,
    kwargs: dict[str, Any],
    *,
    places_of: PlacesOf,
) -> tuple[list[KnowledgePoint], str | None, list[str], dict[str, str]]:
    """Apply one module's rewrite / add / remove instructions.

    Returns ``(points, error, reset_names, rewrite_ids)``. ``error`` is a sentence for the
    model — every rejection says what was wrong *and* what to do instead,
    because a tool that only says "no" is one the model retries verbatim.
    ``reset_names`` are the knowledge points whose progress this revision
    clears, so the tutor can tell the learner before they notice it themselves.
    """
    rewrites: dict[str, dict[str, Any]] = {}
    for raw in kwargs.get("rewrite") or []:
        if not isinstance(raw, dict):
            continue
        kp_id = str(raw.get("knowledge_point_id") or "").strip()
        if kp_id:
            rewrites[kp_id] = raw
    removals = {str(raw).strip() for raw in (kwargs.get("remove") or []) if str(raw or "").strip()}
    additions = [raw for raw in (kwargs.get("add") or []) if isinstance(raw, (dict, str))]
    if not rewrites and not removals and not additions:
        return (
            [],
            "mastery_revise needs at least one of rewrite, add or remove.",
            [],
            {},
        )

    known = {kp.id for kp in module.knowledge_points}
    unknown = sorted((set(rewrites) | removals) - known)
    if unknown:
        listed = ", ".join(f"{kp.id!r} ({kp.name})" for kp in module.knowledge_points)
        return (
            [],
            f"Module {module.id!r} has no knowledge point {unknown[0]!r}. Its "
            f"knowledge points are: {listed}.",
            [],
            {},
        )

    protected = sorted(
        kp.name
        for kp in module.knowledge_points
        if kp.id in (set(rewrites) | removals) and is_mastered(progress, kp)
    )
    if protected:
        return (
            [],
            f"{protected[0]!r} is already mastered, so it cannot be rewritten or "
            "removed — that would erase proof the learner has earned. Leave it "
            "in place and add a new knowledge point if they want to go further.",
            [],
            {},
        )

    taken = {kp.id for m in progress.modules for kp in m.knowledge_points}
    points: list[KnowledgePoint] = []
    reset_names: list[str] = []
    rewrite_ids: dict[str, str] = {}

    def relation_values(raw: dict[str, Any], key: str, current: list[str]) -> list[str]:
        if key not in raw or raw[key] is None:
            return list(current)
        return normalize_refs(raw[key], label=key)

    for kp in module.knowledge_points:
        if kp.id in removals:
            continue
        raw = rewrites.get(kp.id)
        if raw is None:
            points.append(kp)
            continue
        name, places = _name_and_places(raw, places_of)
        if len(name) < 2:
            return (
                [],
                f"The rewrite for {kp.name!r} needs a 'name' of at least two characters.",
                [],
                {},
            )
        # An unrecognised type keeps the current one: a targeted edit that
        # silently retyped a waypoint would change which gate it has to clear.
        kp_type = str(raw.get("type") or "").strip().lower()
        resolved = KnowledgeType(kp_type) if kp_type in _ALLOWED_KP_TYPES else kp.type
        points.append(
            KnowledgePoint(
                id=_revised_point_id(module.id, taken),
                name=name,
                type=resolved,
                module_id=module.id,
                prerequisite_ids=relation_values(raw, "prerequisite_ids", kp.prerequisite_ids),
                topic_source_ids=_with_sources(
                    relation_values(raw, "topic_source_ids", kp.topic_source_ids), places
                ),
                places=places or kp.places,
                required_visual_tasks=raw.get("required_visual_tasks", kp.required_visual_tasks),
            )
        )
        rewrite_ids[kp.id] = points[-1].id
        reset_names.append(kp.name)

    for raw in additions:
        name, places = _name_and_places(raw, places_of)
        if len(name) < 2:
            continue
        kp_type = "concept"
        if isinstance(raw, dict):
            kp_type = str(raw.get("type") or "concept").strip().lower()
            if kp_type not in _ALLOWED_KP_TYPES:
                kp_type = "concept"
        points.append(
            KnowledgePoint(
                id=_revised_point_id(module.id, taken),
                name=name,
                type=KnowledgeType(kp_type),
                module_id=module.id,
                prerequisite_ids=(
                    normalize_refs(raw.get("prerequisite_ids"), label="prerequisite")
                    if isinstance(raw, dict)
                    else []
                ),
                topic_source_ids=_with_sources(
                    normalize_refs(raw.get("topic_source_ids"), label="topic source")
                    if isinstance(raw, dict)
                    else [],
                    places,
                ),
                places=places,
                required_visual_tasks=(raw.get("required_visual_tasks") or [])
                if isinstance(raw, dict)
                else [],
            )
        )

    if not points:
        return (
            [],
            f"That would leave module {module.name!r} with no knowledge points. A "
            "module needs at least one; remove the module with mastery_build if "
            "the learner wants it gone entirely.",
            [],
            {},
        )
    if len(points) > _MAX_POINTS_PER_MODULE:
        return (
            [],
            f"A module may hold at most {_MAX_POINTS_PER_MODULE} knowledge points; "
            f"this revision would give {module.name!r} {len(points)}. Drop some, or "
            "split the material across modules with mastery_build.",
            [],
            {},
        )
    return points, None, reset_names, rewrite_ids


def _parse_modules_with_refs(
    raw_modules: Any,
    path_id: str,
    offset: int,
    fallback_module_name: str = "",
    places_of: PlacesOf = lambda said: [],
) -> tuple[list[LearningModule], dict[str, RelationRefs], str | None]:
    """Validate the model-designed module tree into engine models.

    Ids are generated server-side (``<path>_m<i>_kp<j>``) so the model never
    controls storage keys; unknown knowledge types fall back to 'concept'.
    """
    entries = _normalized_module_tree(raw_modules, fallback_module_name or "Objectives")
    if not entries:
        return [], {}, _BUILD_SHAPE_ERROR
    modules: list[LearningModule] = []
    relation_refs: dict[str, RelationRefs] = {}
    for i, (raw_name, raw_objective, raw_kps) in enumerate(entries):
        index = offset + len(modules)
        module_id = f"{path_id}_m{index}"
        name = raw_name or fallback_module_name or f"Module {index + 1}"
        kps: list[KnowledgePoint] = []
        for raw_kp in raw_kps:
            kp_name, places = _name_and_places(raw_kp, places_of)
            if len(kp_name) < 2:
                continue
            kp_type = "concept"
            prerequisite_refs: list[str] = []
            topic_source_refs: list[str] = []
            client_ref = ""
            if isinstance(raw_kp, dict):
                kp_type = str(raw_kp.get("type") or "concept").strip().lower()
                if kp_type not in _ALLOWED_KP_TYPES:
                    kp_type = "concept"
                prerequisite_refs = normalize_refs(
                    raw_kp.get("prerequisite_refs"), label="prerequisite"
                )
                topic_source_refs = normalize_refs(
                    raw_kp.get("topic_source_refs"), label="topic source"
                )
                client_ref = str(raw_kp.get("client_ref") or "").strip()
            kps.append(
                KnowledgePoint(
                    id=f"{module_id}_kp{len(kps)}",
                    name=kp_name,
                    type=KnowledgeType(kp_type),
                    module_id=module_id,
                    places=places,
                    required_visual_tasks=(raw_kp.get("required_visual_tasks") or [])
                    if isinstance(raw_kp, dict)
                    else [],
                )
            )
            relation_refs[kps[-1].id] = RelationRefs(
                client_ref=client_ref,
                prerequisite_refs=prerequisite_refs,
                topic_source_refs=_with_sources(topic_source_refs, places),
            )
        if not kps:
            continue
        modules.append(
            LearningModule(
                id=module_id,
                name=name,
                order=index,
                objective=raw_objective,
                knowledge_points=kps,
            )
        )
    if not modules:
        return [], {}, _BUILD_SHAPE_ERROR
    return modules, relation_refs, None


def _parse_modules(
    raw_modules: Any, path_id: str, offset: int, fallback_module_name: str = ""
) -> tuple[list[LearningModule], str | None]:
    modules, _relation_refs, error = _parse_modules_with_refs(
        raw_modules, path_id, offset, fallback_module_name
    )
    return modules, error


MASTERY_TOOL_TYPES: tuple[type[BaseTool], ...] = (
    MasteryStatusTool,
    MasteryNoteExplainedTool,
    MasteryQuizTool,
    MasteryExplainTool,
    MasteryPracticeTool,
    MasteryMicroDrillTool,
    MasteryMicroDrillResultTool,
    MasteryReteachTool,
    MasteryGradeTool,
    MasterySkipQuestionTool,
    MasteryRepairQuestionTool,
    MasteryDeferObjectiveTool,
    MasteryAssessTool,
    MasteryMaterialsTool,
    MasteryBuildTool,
    MasteryModeTool,
    MasteryProfileTool,
    MasteryReviseTool,
    MasteryPathsTool,
    MasterySwitchTool,
    MasteryLeaveTool,
)


__all__ = [
    "MASTERY_TOOL_NAMES",
    "MASTERY_TOOL_TYPES",
    "MasteryAssessTool",
    "MasteryBuildTool",
    "MasteryDeferObjectiveTool",
    "MasteryExplainTool",
    "MasteryReteachTool",
    "MasteryGradeTool",
    "MasteryLeaveTool",
    "MasteryMaterialsTool",
    "MasteryPathsTool",
    "MasteryModeTool",
    "MasteryNoteExplainedTool",
    "MasteryPracticeTool",
    "MasteryMicroDrillTool",
    "MasteryMicroDrillResultTool",
    "MasteryProfileTool",
    "MasteryQuizTool",
    "MasteryRepairQuestionTool",
    "MasteryReviseTool",
    "MasterySkipQuestionTool",
    "MasteryStatusTool",
    "MasterySwitchTool",
]
