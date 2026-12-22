"""Deterministic mastery control plane.

No model calls, no I/O. The builder reads persisted progress and returns one
snapshot; the transition function is the only place state changes are defined.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import time
from typing import Any

from deeptutor.learning import policy as learning_policy
from deeptutor.learning.models import (
    KnowledgePoint,
    LearningModule,
    LearningProgress,
    ReviewTask,
)
from deeptutor.learning.module_summary import build_module_summary

STATE_ACTIONS: dict[str, tuple[str, ...]] = {
    "diagnostic": ("quiz",),
    "review_due": ("quiz",),
    "study_explain": ("explain",),
    "study_quiz": ("quiz", "practice"),
    "variant_practice": ("quiz", "practice"),
    "wrong_reteach": ("reteach",),
    "micro_drill": ("micro_drill",),
    "study_restate": ("restate",),
    "chapter_test": ("quiz",),
    "assess": ("assess",),
    "module_summary": ("ack_summary",),
    "next_module": ("start_module",),
}

# state -> event -> next state
TRANSITIONS: dict[str, dict[str, str]] = {
    "diagnostic": {"quiz_correct": "diagnostic", "quiz_wrong": "diagnostic"},
    "review_due": {"quiz_correct": "study_restate", "quiz_wrong": "wrong_reteach"},
    "study_explain": {"explain_posted": "study_quiz", "explanation_asked": "assess"},
    "study_quiz": {
        "quiz_correct": "study_restate",
        "quiz_wrong": "wrong_reteach",
        "practice": "variant_practice",
    },
    "variant_practice": {
        "quiz_correct": "study_restate",
        "quiz_wrong": "wrong_reteach",
        "practice_done": "study_quiz",
    },
    "wrong_reteach": {"reteach_posted": "micro_drill"},
    "micro_drill": {"micro_complete": "study_quiz"},
    "study_restate": {
        "restate_posted": "assess",
        "assess_pass": "mastered",
        "assess_fail": "study_explain",
    },
    "chapter_test": {
        "quiz_correct": "module_summary",
        "quiz_wrong": "wrong_reteach",
    },
    "assess": {
        "assess_pass": "mastered",
        "assess_fail": "study_explain",
        # The same objective asked again, on a fresh card.
        "explanation_asked": "assess",
        "restate_posted": "assess",
    },
    "module_summary": {
        "ack_done": "next_module",
        "ack_review": "review_due",
        "ack_continue": "next_module",
    },
    "next_module": {"start_module": "study_explain"},
}


# States that hold a step the learner still owes. They come before a summary,
# and they are the only stored states ``build_state`` reads back. Every other
# state follows from the path itself: a stored copy goes stale the moment a
# module is opened, an objective reopens, is deferred, or the outline changes.
_OWED_STATES = frozenset({"wrong_reteach", "micro_drill", "study_restate", "assess"})


#: Blocker on the summary of the last module: there is no next one to open.
ROUTE_COMPLETE = "route-complete"

#: Blocker on a review question nothing asked for: no review is due today.
REVIEW_EARLY = "review-early"

#: ``focus_reason`` of the review the learner clicked.
CHOSEN_REVIEW = "review_selected"

#: ``focus_reason`` of an objective pinned by "review this module".
MODULE_REVIEW = "module-close-review"
#: The learner said this is enough for now, so the turn asks nothing of them.
LEARNER_STOPS = "learner-stops"

#: Blocker on a question about something that has to be taught on the same card.
LESSON_FIRST = "lesson-first"

#: Questions of the opening diagnosis, each about another objective.
DIAGNOSTIC_QUESTIONS = 3


INTENT_BY_STATE = {
    "diagnostic": "诊断",
    "review_due": "复习",
    "study_explain": "新学",
    "study_quiz": "练题",
    "variant_practice": "变式",
    "wrong_reteach": "补错",
    "micro_drill": "再练",
    "study_restate": "复述",
    "chapter_test": "章测",
    "assess": "检测",
    "module_summary": "收尾",
    "next_module": "下一模块",
}


MINUTES_BY_STATE = {
    "diagnostic": 10,
    "review_due": 15,
    "study_explain": 25,
    "study_quiz": 10,
    "variant_practice": 10,
    "wrong_reteach": 10,
    "micro_drill": 5,
    "study_restate": 10,
    "chapter_test": 20,
    "assess": 10,
    "module_summary": 3,
    "next_module": 25,
}


ACTION_TOOLS = {
    "quiz": "mastery_quiz",
    "explain": "mastery_explain",
    "reteach": "mastery_reteach",
    "micro": "mastery_micro_drill",
    "micro_drill": "mastery_micro_drill",
    "assess": "mastery_assess",
    "practice": "mastery_practice",
}


@dataclass(frozen=True)
class ControlState:
    state_id: str
    mode: str
    objective_id: str
    pending_action: str
    allowed_actions: tuple[str, ...]
    blockers: tuple[str, ...] = ()
    summary: dict[str, Any] = field(default_factory=dict)
    has_pending_question: bool = False
    objective_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "state_id": self.state_id,
            "mode": self.mode,
            "objective_id": self.objective_id,
            "pending_action": self.pending_action,
            "allowed_actions": list(self.allowed_actions),
            "allowed_tools": [
                "mastery_status",
                *[
                    ACTION_TOOLS[action]
                    for action in self.allowed_actions
                    if action in ACTION_TOOLS
                ],
            ],
            "blockers": list(self.blockers),
            "summary": self.summary,
            "has_pending_question": self.has_pending_question,
            "objective_name": self.objective_name,
            "intent": INTENT_BY_STATE.get(self.state_id, ""),
            "estimated_minutes": MINUTES_BY_STATE.get(self.state_id, 0),
        }


@dataclass(frozen=True)
class TransitionResult:
    ok: bool
    state: ControlState
    next_action: str
    code: str = ""


def _objective_type(progress: LearningProgress, kp_id: str) -> str:
    for module in progress.modules:
        for kp in module.knowledge_points:
            if kp.id == kp_id:
                return str(getattr(kp.type, "value", kp.type))
    return ""


def _objective_name(progress: LearningProgress, kp_id: str) -> str:
    for module in progress.modules:
        for kp in module.knowledge_points:
            if kp.id == kp_id:
                return kp.name
    return ""


def _current_module(progress: LearningProgress) -> LearningModule | None:
    module_id = str(getattr(progress, "current_module_id", "") or "")
    return next(
        (m for m in getattr(progress, "modules", []) if m.id == module_id), None
    )


def _in_current_module(progress: LearningProgress, kp_id: str) -> bool:
    module = _current_module(progress)
    return module is not None and any(kp.id == kp_id for kp in module.knowledge_points)


def _module_complete(progress: LearningProgress) -> bool:
    """Every objective of the current module has cleared its own gate.

    ``policy.is_mastered`` is the only judge. Comparing ``mastery_levels`` with
    the module's looser ``pass_threshold`` closed modules after two correct
    choice answers, before any objective in them was mastered.

    An objective of an earlier module that a wrong answer reopened comes first:
    closing this module over it left the last module with a summary and nothing
    to continue to. A deferred one waits until there is no next module.
    """
    module = _current_module(progress)
    if module is None or not module.knowledge_points:
        return False
    if not all(learning_policy.is_mastered(progress, kp) for kp in module.knowledge_points):
        return False
    ordered = sorted(progress.modules, key=lambda item: item.order)
    position = next(i for i, item in enumerate(ordered) if item.id == module.id)
    last = position == len(ordered) - 1
    deferred = set(progress.deferred_objectives)
    return not any(
        (last or kp.id not in deferred) and not learning_policy.is_mastered(progress, kp)
        for earlier in ordered[:position]
        for kp in earlier.knowledge_points
    )


def weakest_objective(progress: LearningProgress, module: LearningModule | None) -> str:
    """The objective of a module most worth asking about once more.

    Lowest shown mastery first, then most wrong answers, then the one answered
    longest ago. The chapter test and "review this module" both use it. Without
    an objective of its own the chapter test fell through to
    ``next_objective``, which is already in the next, untaught module.
    """
    return _weakest(progress, module.knowledge_points if module is not None else [])


def _weakest(progress: LearningProgress, points: list[KnowledgePoint]) -> str:
    if not points:
        return ""
    wrong: dict[str, int] = {}
    last_at: dict[str, float] = {}
    for attempt in progress.quiz_attempts:
        if attempt.voided:
            continue
        kp_id = attempt.knowledge_point_id
        wrong[kp_id] = wrong.get(kp_id, 0) + (0 if attempt.is_correct else 1)
        last_at[kp_id] = max(last_at.get(kp_id, 0.0), float(attempt.timestamp or 0.0))
    return min(
        points,
        key=lambda kp: (
            learning_policy.display_mastery(progress, kp),
            -wrong.get(kp.id, 0),
            last_at.get(kp.id, 0.0),
        ),
    ).id


def _needs_explanation(progress: LearningProgress, kp_id: str) -> bool:
    """Whether a correct answer on *kp_id* still leaves its explanation owed."""
    kp, _, _ = learning_policy.find_knowledge_point(progress, kp_id)
    return (
        kp is not None
        and kp.type in learning_policy.QUALITATIVE_TYPES
        and not learning_policy.is_mastered(progress, kp)
    )


def module_review_objective(progress: LearningProgress) -> str:
    """The objective to ask about once more on a finished module.

    It is already mastered, so ``next_objective`` passes over it; without this
    "review this module" closed the summary and asked nothing. The weakest one
    is pinned and one answer clears it. When the learner asked for several, the
    objective left alone the longest follows, so that the practice goes round.
    """
    if not _module_complete(progress):
        return ""
    focus_id = str(getattr(progress, "focus_objective_id", "") or "")
    if progress.focus_reason == MODULE_REVIEW and _in_current_module(progress, focus_id):
        return focus_id
    module = _current_module(progress)
    if not progress.extra_questions or module is None:
        return ""
    last_at = {row.knowledge_point_id: float(row.timestamp or 0.0) for row in progress.quiz_attempts}
    return min(module.knowledge_points, key=lambda kp: last_at.get(kp.id, 0.0)).id


def _wants_lessons_first(progress: LearningProgress) -> bool:
    profile = progress.learner_profile
    return profile is not None and profile.teaching_strategy == "teach_first"


def in_diagnostic(progress: LearningProgress) -> bool:
    """Whether the path is still at its opening diagnosis.

    It asks about what nobody has taught yet, so a learner who wants the lesson
    before the question has none.
    """
    return (
        getattr(progress, "diagnostic_state", "done") == "running"
        and progress.diagnostic_total < DIAGNOSTIC_QUESTIONS
        and not _wants_lessons_first(progress)
    )


def asked_in_diagnostic(progress: LearningProgress, kp_id: str) -> bool:
    """Whether a question on *kp_id* belongs to the diagnosis now, in any mode.

    Something the learner marked as known is reviewed as usual meanwhile.
    """
    if not in_diagnostic(progress):
        return False
    kp, _, _ = learning_policy.find_knowledge_point(progress, kp_id)
    return kp is None or not learning_policy.is_mastered(progress, kp)


def diagnostic_objective(progress: LearningProgress) -> str:
    """The objective the diagnosis asks about next, ``""`` when it is over.

    One module after another, and no objective twice. With all three questions
    on the first objective, the diagnosis said nothing about the rest.
    """
    if not in_diagnostic(progress):
        return ""
    asked = set(progress.diagnostic_asked) | {
        attempt.knowledge_point_id for attempt in progress.quiz_attempts
    }
    candidates = []
    for position, module in enumerate(sorted(progress.modules, key=lambda item: item.order)):
        for kp in module.knowledge_points:
            if (
                kp.id not in asked
                and kp.id not in progress.deferred_objectives
                and not learning_policy.is_mastered(progress, kp)
            ):
                already = sum(point.id in asked for point in module.knowledge_points)
                candidates.append((already, position, kp.id))
                break
    return min(candidates)[2] if candidates else ""


def _count_diagnostic_question(progress: LearningProgress, kp_id: str) -> None:
    """Book one question of the diagnosis, and end it when nothing is left to ask."""
    if kp_id and kp_id not in progress.diagnostic_asked:
        progress.diagnostic_asked.append(kp_id)
    progress.diagnostic_total += 1
    if not diagnostic_objective(progress):
        progress.diagnostic_state = "done"


def skip_diagnostic_question(progress: LearningProgress, kp_id: str) -> None:
    """Count a question of the diagnosis that the learner would not answer.

    Without this the diagnosis asked about the same objective again, or went
    through the whole course as long as the learner kept declining.
    """
    if asked_in_diagnostic(progress, kp_id):
        _count_diagnostic_question(progress, kp_id)


def lesson_owed(progress: LearningProgress, kp_id: str) -> bool:
    """Whether the next question on *kp_id* has to come with its lesson.

    Either they missed it or passed on it in the diagnosis, or they want to be
    taught before they are asked. An explanation card always teaches, so this
    matters for facts and procedures, which are only ever asked about.
    """
    if (
        in_diagnostic(progress)
        or kp_id in progress.teaching_cache
        or kp_id in progress.explained_objectives
    ):
        return False
    answers = [
        attempt.is_correct
        for attempt in progress.quiz_attempts
        if attempt.knowledge_point_id == kp_id and not attempt.voided
    ]
    if kp_id in progress.diagnostic_asked:
        return answers in ([], [False])
    return not answers and _wants_lessons_first(progress)


def pin_explanation(progress: LearningProgress, kp_id: str) -> None:
    """Keep the objective the learner owes an explanation for as the next one."""
    if kp_id and _needs_explanation(progress, kp_id):
        progress.focus_objective_id = kp_id
        progress.focus_reason = "explanation"


def _drill_owner(row: dict[str, Any], default: str) -> str:
    """The objective a queued mistake was made on."""
    owner, _, kind = str(row.get("point_id") or "").rpartition(":")
    return str(row.get("knowledge_point_id") or (owner if kind in {"micro", "chapter"} else default))


def drop_remediation(progress: LearningProgress, kp_id: str = "") -> None:
    """Forget the correction, drill or explanation still owed for *kp_id*, or any at all.

    Called when the learner leaves the objective. Only its focus used to be
    released. The step stayed behind with no objective to it, and since the path
    accepts nothing before an owed step, the tutor went on correcting what the
    learner had put aside.
    """
    focus = progress.focus_objective_id
    progress.micro_drill_queue = [
        row
        for row in progress.micro_drill_queue or []
        if row.get("covered") or kp_id and _drill_owner(row, focus or kp_id) != kp_id
    ]
    if kp_id and focus not in {"", kp_id}:
        return
    progress.focus_objective_id = ""
    progress.focus_reason = ""
    if progress.control_state in _OWED_STATES:
        # A mistake on another objective has had its correction; its drill has not.
        owed = any(not row.get("covered") for row in progress.micro_drill_queue)
        progress.control_state = "micro_drill" if owed else ""
        progress.control_revision += 1


def _chosen_review(progress: LearningProgress) -> str:
    """The objective of the review the learner clicked, until it is answered."""
    if progress.focus_reason != CHOSEN_REVIEW:
        return ""
    kp, _, _ = learning_policy.find_knowledge_point(progress, progress.focus_objective_id)
    return kp.id if kp is not None else ""


def awaits_explanation(progress: LearningProgress) -> bool:
    """Whether an explanation card is out and its answer has not been judged."""
    return (
        progress.control_state == "assess"
        and progress.focus_reason == "explanation"
        and _needs_explanation(progress, progress.focus_objective_id)
    )


def _summary_state(mode: str, blockers: list[str], summary: dict[str, Any]) -> ControlState:
    if summary.get("route_complete"):
        blockers = [*blockers, ROUTE_COMPLETE]
    return ControlState(
        "module_summary",
        mode,
        "",
        "ack_summary",
        STATE_ACTIONS["module_summary"],
        tuple(blockers),
        summary,
        objective_name=str(summary.get("module_name") or ""),
    )


def _review_order(progress: LearningProgress) -> tuple[list[ReviewTask], int]:
    """Mastered objectives in the order a review sitting asks them, and how many are due.

    What is due comes first. A learner may also review early; then the
    objective left alone the longest comes next, so the sitting goes round
    instead of asking the one just answered again. What they skipped in this
    sitting comes last.
    """

    def skipped(task: ReviewTask) -> bool:
        return learning_policy.skipped_this_sitting(progress, task.knowledge_point_id)

    def reviewable(task: ReviewTask) -> bool:
        kp, _, _ = learning_policy.find_knowledge_point(progress, task.knowledge_point_id)
        return bool(task.state) and kp is not None and learning_policy.is_mastered(progress, kp)

    due = [
        task
        for task in learning_policy.due_reviews(progress)
        if reviewable(task) and not skipped(task)
    ]
    waiting = {task.knowledge_point_id for task in due}
    early = [
        task
        for task in (progress.review_queue or [])
        if task.knowledge_point_id not in waiting and reviewable(task)
    ]
    early.sort(key=lambda task: (skipped(task), task.state.last_review_at or 0.0))
    return [*due, *early], len(due)


def build_state(
    progress: LearningProgress,
    *,
    mode: str = "study",
    summary_ack: bool = False,
) -> ControlState:
    summary = build_module_summary(progress)
    blockers: list[str] = []
    pending = progress.pending_question
    if (
        mode == "study"
        and in_diagnostic(progress)
        # The diagnosis itself owes none; one left by a review comes first.
        and progress.control_state not in _OWED_STATES
    ):
        kp_id = pending.knowledge_point_id if pending else diagnostic_objective(progress)
        if kp_id:
            return ControlState(
                "diagnostic",
                mode,
                kp_id,
                "quiz",
                STATE_ACTIONS["diagnostic"],
                has_pending_question=pending is not None,
                objective_name=_objective_name(progress, kp_id),
            )
    if (
        mode == "study"
        and _module_complete(progress)
        and not bool(getattr(progress, "chapter_test_passed", True))
        # A question left open by a review of another module does not test this one.
        and (pending is None or _in_current_module(progress, pending.knowledge_point_id))
    ):
        kp_id = (
            pending.knowledge_point_id
            if pending is not None
            else weakest_objective(progress, _current_module(progress))
        )
        return ControlState(
            "chapter_test",
            mode,
            kp_id,
            "quiz",
            STATE_ACTIONS["chapter_test"],
            summary=summary,
            has_pending_question=pending is not None,
            objective_name=_objective_name(progress, kp_id),
        )
    if pending is not None:
        return ControlState(
            "study_quiz",
            mode,
            str(getattr(pending, "knowledge_point_id", "") or ""),
            "quiz",
            STATE_ACTIONS["study_quiz"],
            has_pending_question=True,
            objective_name=_objective_name(
                progress, str(getattr(pending, "knowledge_point_id", "") or "")
            ),
        )

    uncovered = [
        row for row in (progress.micro_drill_queue or []) if not row.get("covered")
    ]
    if uncovered and str(getattr(progress, "control_state", "") or "") != "wrong_reteach":
        return ControlState(
            "micro_drill",
            mode,
            "",
            "micro_drill",
            STATE_ACTIONS["micro_drill"],
        )

    queue_rows = list(getattr(progress, "micro_drill_queue", []) or [])
    has_uncovered_micro = any(
        not (row.get("covered") if isinstance(row, dict) else getattr(row, "covered", False))
        for row in queue_rows
    )
    persisted = str(progress.control_state or "")
    reviewing_module = module_review_objective(progress) if mode == "study" else ""
    if (
        mode == "study"
        and persisted not in _OWED_STATES
        and not summary_ack
        and _module_complete(progress)
        and not reviewing_module
    ):
        # The chapter test has been passed, or this module never had one.
        return _summary_state(mode, blockers, summary)
    if persisted in _OWED_STATES:
        wrong_mode = mode == "review" and persisted == "micro_drill"
        if (
            mode == "review"
            and persisted == "assess"
            and getattr(progress, "pending_question", None) is None
            and not awaits_explanation(progress)
        ):
            # A persisted assess state without a learner answer is stale. The
            # review turn must go back through review_due instead of demanding
            # an assessment tool that has nothing to assess.
            wrong_mode = True
        queue_rows = list(getattr(progress, "micro_drill_queue", []) or [])
        stale_micro = persisted == "micro_drill" and not has_uncovered_micro
        stale_reteach = (
            persisted == "wrong_reteach"
            and bool(queue_rows)
            and not has_uncovered_micro
        )
        focus_id = str(getattr(progress, "focus_objective_id", "") or "")
        focus_type = _objective_type(progress, focus_id) if focus_id else ""
        owed = focus_id
        stale_restate = (
            persisted == "study_restate"
            and bool(focus_id)
            and focus_type not in {"concept", "design"}
        )
        if persisted in {"study_restate", "assess"} and not stale_restate:
            # Nothing is left to explain once the objective is mastered or
            # deferred. Staying here would refuse every other tool.
            owed = focus_id or str(
                getattr(learning_policy.next_objective(progress), "knowledge_point_id", "") or ""
            )
            stale_restate = not _needs_explanation(progress, owed)
        if not (wrong_mode or stale_micro or stale_reteach or stale_restate):
            return ControlState(
                persisted,
                mode,
                owed,
                STATE_ACTIONS[persisted][0],
                STATE_ACTIONS[persisted],
                objective_name=_objective_name(progress, owed),
            )

    chosen = _chosen_review(progress) if mode == "review" else ""
    if chosen:
        # Neither a reached target nor a later date is a reason to refuse it.
        return ControlState(
            "review_due",
            mode,
            chosen,
            "quiz",
            STATE_ACTIONS["review_due"],
            objective_name=_objective_name(progress, chosen),
        )

    if mode == "review" and not progress.extra_questions:
        # A correction still owed came first, above: the target is a sum over
        # the whole path, and one wrong answer rarely moves it.
        projection = progress.score_projection()
        if projection.get("target_reached"):
            light = sorted(
                (
                    task
                    for task in (progress.review_queue or [])
                    if task.state
                    and float(getattr(task, "forgetting_risk", 0.0) or 0.0) >= 0.7
                    and not learning_policy.skipped_this_sitting(progress, task.knowledge_point_id)
                ),
                key=lambda task: -float(getattr(task, "forgetting_risk", 0.0) or 0.0),
            )[:3]
            if light:
                return ControlState(
                    "review_due",
                    mode,
                    light[0].knowledge_point_id,
                    "quiz",
                    ("quiz",),
                    ("target-reached", "light-review"),
                    {
                        "review_complete": False,
                        "light_review": True,
                        "due_count": len(light),
                        "projection": projection,
                    },
                    objective_name=_objective_name(
                        progress, light[0].knowledge_point_id
                    ),
                )
            return ControlState(
                "review_due",
                mode,
                "",
                "ack_review",
                ("ack_review",),
                ("target-reached",),
                {"review_complete": True, "projection": projection},
            )

    if mode == "review":
        reviews, due_count = _review_order(progress)
        if reviews:
            objective_id = reviews[0].knowledge_point_id
            return ControlState(
                "review_due",
                mode,
                objective_id,
                "quiz",
                STATE_ACTIONS["review_due"],
                () if due_count else (REVIEW_EARLY,),
                {"due_count": due_count},
                objective_name=_objective_name(progress, objective_id),
            )
        blockers.append("no-due-review")

    if (
        mode == "study"
        and _module_complete(progress)
        and not summary_ack
        and not reviewing_module
    ):
        return _summary_state(mode, blockers, summary)

    kp_id = reviewing_module or str(
        getattr(learning_policy.next_objective(progress), "knowledge_point_id", "") or ""
    )
    if mode == "review" and not kp_id:
        # Everything is mastered and nothing has a review date, for instance
        # because the learner marked it as known.
        kp_id = _weakest(progress, [kp for m in progress.modules for kp in m.knowledge_points])
    if mode == "study" and _needs_explanation(progress, kp_id):
        # A mastered concept whose review is due gets a question, as it does in
        # review mode. Its explanation is not owed any more, so asking for one
        # led to no verdict and the same request came back every turn.
        state_id, action = "study_explain", "explain"
    else:
        state_id, action = "study_quiz", "quiz"
        if mode == "study" and lesson_owed(progress, kp_id):
            blockers.append(LESSON_FIRST)
    return ControlState(
        state_id,
        mode,
        kp_id,
        action,
        STATE_ACTIONS[state_id],
        tuple(blockers),
        summary,
        objective_name=_objective_name(progress, kp_id),
    )


def next_step(
    progress: LearningProgress,
    *,
    mode: str = "study",
    now: float | None = None,
    pending_session_id: str = "",
    include_reviews: bool = True,
) -> learning_policy.NextStep:
    """What comes next on the path, with the diagnosis, chapter tests and module reviews.

    ``policy.next_objective`` knows objectives only. Once a module is mastered
    it already names the first objective of the next one, while the control
    plane still holds the learner at this module. Every surface that says what
    is next, and the check that a question targets it, reads this instead.
    """
    if progress.pending_question is None and mode == "study":
        control = build_state(progress, mode=mode)
        testing = control.state_id == "chapter_test"
        diagnosing = control.state_id == "diagnostic"
        kp, module_id, module_name = learning_policy.find_knowledge_point(
            progress,
            control.objective_id if testing or diagnosing else module_review_objective(progress),
        )
        if kp is not None:
            return learning_policy.NextStep(
                action="chapter_test" if testing else "probe" if diagnosing else "review",
                module_id=module_id,
                module_name=module_name,
                knowledge_point_id=kp.id,
                knowledge_point_name=kp.name,
                knowledge_point_type=kp.type.value,
                status=learning_policy.objective_status(progress, kp),
                gate=learning_policy.gate_kind(kp),
                mastery=learning_policy.display_mastery(progress, kp),
                threshold=learning_policy.gate_threshold(kp.type),
                reason=(
                    "Every objective of this module is mastered; one question on it "
                    "closes the module."
                    if testing
                    else "Opening diagnosis: one question each on a few objectives, "
                    "before any lesson."
                    if diagnosing
                    else "The learner asked to go over this finished module again."
                ),
            )
    return learning_policy.next_objective(
        progress,
        now=now,
        pending_session_id=pending_session_id,
        include_reviews=include_reviews,
    )


def transition(state: ControlState, event: str) -> TransitionResult:
    allowed = TRANSITIONS.get(state.state_id, {})
    next_state = allowed.get(event)
    if next_state is None:
        return TransitionResult(
            False,
            state,
            state.pending_action,
            "illegal-transition",
        )
    if next_state == "mastered":
        return TransitionResult(
            True,
            ControlState("mastered", state.mode, state.objective_id, "", ()),
            "",
        )
    return TransitionResult(
        True,
        ControlState(
            next_state,
            state.mode,
            state.objective_id,
            STATE_ACTIONS[next_state][0],
            STATE_ACTIONS[next_state],
            state.blockers,
        ),
        STATE_ACTIONS[next_state][0],
    )


def apply_quiz_result(
    progress: LearningProgress,
    correct: bool,
    *,
    mode: str = "study",
    needs_assess: bool = False,
    objective_id: str = "",
    chapter_test: bool | None = None,
) -> TransitionResult:
    """Apply a graded choice answer even if pending was cleared before the call.

    ``objective_id`` is the objective the question was about. ``chapter_test``
    says whether the question was posed as one: the answer that clears a
    module's last objective opens the chapter test, and must not also pass it.
    ``None`` reads it from the current state.
    """
    needs_assess = needs_assess or _needs_explanation(progress, objective_id)
    diagnosing = asked_in_diagnostic(progress, objective_id)
    if correct and not diagnosing:
        pin_explanation(progress, objective_id)
    before = str(getattr(progress, "control_state", "") or "")
    if mode == "review" and not diagnosing:
        if correct and needs_assess:
            # A qualitative gate needs the learner's own explanation first.
            # Pose a restate card; assess happens after that answer.
            next_id = "study_restate"
        else:
            next_id = "review_due" if correct else "wrong_reteach"
        progress.control_state = next_id
        progress.control_revision += 1
        _trace(progress, "review_answer", before, next_id)
        action = "restate" if next_id == "study_restate" else (
            "assess" if next_id == "assess" else ("quiz" if correct else "reteach")
        )
        return TransitionResult(
            True,
            ControlState(
                next_id,
                "review",
                "",
                action,
                STATE_ACTIONS[next_id],
            ),
            action,
        )
    if chapter_test is None:
        chapter_test = build_state(progress).state_id == "chapter_test"
    if chapter_test:
        pending = progress.pending_question
        if correct:
            progress.chapter_test_passed = True
            progress.micro_drill_queue = []
            progress.control_state = ""
            next_state = build_state(progress)
            progress.control_state = next_state.state_id
            progress.control_revision += 1
            _trace(progress, "chapter_pass", before, progress.control_state)
            return TransitionResult(True, next_state, next_state.pending_action)
        kp_id = objective_id or str(getattr(pending, "knowledge_point_id", "") or "")
        queue = [
            row
            for row in (getattr(progress, "micro_drill_queue", []) or [])
            if not row.get("covered")
        ]
        if not queue and pending is not None:
            progress.micro_drill_queue = [
                {
                    "point_id": f"{kp_id}:chapter",
                    "point": "章测错点",
                    "question": getattr(pending, "prompt", ""),
                    "options": [],
                    "expected_answer": str(
                        getattr(pending, "expected_answer", "") or ""
                    ),
                    "knowledge_point_id": kp_id,
                    "covered": False,
                    "posed": False,
                }
            ]
        progress.control_state = "wrong_reteach"
        progress.control_revision += 1
        _trace(progress, "chapter_fail", before, "wrong_reteach")
        return TransitionResult(
            True,
            ControlState(
                "wrong_reteach",
                "study",
                kp_id,
                "reteach",
                STATE_ACTIONS["wrong_reteach"],
            ),
            "reteach",
        )
    if diagnosing:
        _count_diagnostic_question(progress, objective_id)
        progress.diagnostic_correct += int(correct)
        # The lessons then begin at the first objective of the path. What was
        # answered correctly keeps its evidence, and what was missed is taught.
        progress.control_state = ""
        next_state = build_state(progress)
        progress.control_state = next_state.state_id
        progress.control_revision += 1
        event = "diagnostic_done" if progress.diagnostic_state == "done" else "diagnostic_answer"
        _trace(progress, event, before, progress.control_state)
        return TransitionResult(True, next_state, next_state.pending_action)
    if correct and objective_id and not needs_assess:
        # Restating is how a concept is checked. A memory or procedure objective
        # goes on to its next question, or to the next objective once its gate
        # is open; asking it to restate refused every further question. Leaving
        # the state empty lets ``build_state`` derive which of the two it is.
        progress.control_state = ""
        progress.control_revision += 1
        _trace(progress, "quiz_correct", before, "")
        next_state = build_state(progress)
        return TransitionResult(True, next_state, next_state.pending_action)
    pending = progress.pending_question
    state = ControlState(
        "study_quiz",
        "study",
        objective_id or str(getattr(pending, "knowledge_point_id", "") or ""),
        "quiz",
        STATE_ACTIONS["study_quiz"],
        has_pending_question=pending is not None,
    )
    result = transition(state, "quiz_correct" if correct else "quiz_wrong")
    if result.ok:
        progress.control_state = result.state.state_id
        progress.control_revision += 1
    _trace(
        progress,
        "quiz_correct" if correct else "quiz_wrong",
        before,
        str(progress.control_state or ""),
    )
    return result


def _trace(progress: LearningProgress, event: str, before: str, after: str) -> None:
    path = os.environ.get("DEEPSTUDENT_CONTROL_TRACE", "")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(
                f"{time.time():.3f}\t{before}\t{event}\t{after}\t"
                f"{getattr(progress, 'control_revision', 0)}\n"
            )
    except OSError:
        pass


def apply_transition(progress: LearningProgress, event: str) -> TransitionResult:
    """Apply a transition to persisted progress, or leave it untouched."""
    before = str(getattr(progress, "control_state", "") or "")
    if event == "micro_complete" and before == "micro_drill":
        progress.control_state = "study_quiz"
        progress.control_revision += 1
        _trace(progress, event, before, progress.control_state)
        return TransitionResult(
            True,
            ControlState(
                "study_quiz",
                "study",
                "",
                "quiz",
                STATE_ACTIONS["study_quiz"],
            ),
            "quiz",
        )
    current = build_state(progress)
    if event in {"assess_pass", "assess_fail"}:
        # The verdict is already recorded, so the derived state is past the
        # explanation: at the next objective, or at the drill of a missed
        # point. The stored "assess" has to go all the same. Left behind, it
        # asked for a verdict on an explanation nobody had given.
        current = ControlState(
            "assess", current.mode, current.objective_id, "assess", STATE_ACTIONS["assess"]
        )
    result = transition(current, event)
    if result.ok:
        progress.control_state = result.state.state_id
        progress.control_revision += 1
    _trace(progress, event, before, str(progress.control_state or ""))
    return result
