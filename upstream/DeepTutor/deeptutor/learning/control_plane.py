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
from deeptutor.learning.models import LearningProgress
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


def _module_complete(progress: LearningProgress) -> bool:
    """Every objective of the current module has cleared its own gate.

    ``policy.is_mastered`` is the only judge. Comparing ``mastery_levels`` with
    the module's looser ``pass_threshold`` closed modules after two correct
    choice answers, before any objective in them was mastered.
    """
    module_id = str(getattr(progress, "current_module_id", "") or "")
    module = next(
        (m for m in getattr(progress, "modules", []) if m.id == module_id), None
    )
    if module is None or not module.knowledge_points:
        return False
    return all(learning_policy.is_mastered(progress, kp) for kp in module.knowledge_points)


def _needs_explanation(progress: LearningProgress, kp_id: str) -> bool:
    """Whether a correct answer on *kp_id* still leaves its explanation owed."""
    kp, _, _ = learning_policy.find_knowledge_point(progress, kp_id)
    return (
        kp is not None
        and kp.type in learning_policy.QUALITATIVE_TYPES
        and not learning_policy.is_mastered(progress, kp)
    )


def pin_explanation(progress: LearningProgress, kp_id: str) -> None:
    """Keep the objective the learner owes an explanation for as the next one."""
    if kp_id and _needs_explanation(progress, kp_id):
        progress.focus_objective_id = kp_id
        progress.focus_reason = "explanation"


def awaits_explanation(progress: LearningProgress) -> bool:
    """Whether an explanation card is out and its answer has not been judged."""
    return (
        progress.control_state == "assess"
        and progress.focus_reason == "explanation"
        and _needs_explanation(progress, progress.focus_objective_id)
    )


def _mastery_threshold(progress: LearningProgress, kp_id: str) -> float:
    for module in getattr(progress, "modules", []):
        if any(kp.id == kp_id for kp in module.knowledge_points):
            return float(getattr(module, "pass_threshold", 0.7) or 0.7)
    return 0.7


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
        and str(getattr(progress, "diagnostic_state", "done") or "done") == "running"
        and int(getattr(progress, "diagnostic_total", 0) or 0) < 3
    ):
        return ControlState(
            "diagnostic",
            mode,
            "",
            "quiz",
            STATE_ACTIONS["diagnostic"],
            has_pending_question=pending is not None,
            objective_name="入门诊断",
        )
    if (
        mode == "study"
        and _module_complete(progress)
        and not bool(getattr(progress, "chapter_test_passed", True))
    ):
        return ControlState(
            "chapter_test",
            mode,
            "",
            "quiz",
            STATE_ACTIONS["chapter_test"],
            has_pending_question=pending is not None,
            objective_name=str(summary.get("module_name") or ""),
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

    if mode == "review":
        projection = progress.score_projection()
        if projection.get("target_reached"):
            light = sorted(
                (
                    task
                    for task in (progress.review_queue or [])
                    if task.state and float(getattr(task, "forgetting_risk", 0.0) or 0.0) >= 0.7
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
    if progress.control_state in STATE_ACTIONS:
        persisted = progress.control_state
        study_only = {
            "study_explain",
            "study_quiz",
            "micro_drill",
            "chapter_test",
            "diagnostic",
        }
        wrong_mode = mode == "review" and persisted in study_only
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
        stale_quiz = persisted == "study_quiz" and progress.pending_question is None
        queue_rows = list(getattr(progress, "micro_drill_queue", []) or [])
        stale_micro = persisted == "micro_drill" and not has_uncovered_micro
        stale_reteach = (
            persisted == "wrong_reteach"
            and bool(queue_rows)
            and not has_uncovered_micro
        )
        focus_id = str(getattr(progress, "focus_objective_id", "") or "")
        focus_type = _objective_type(progress, focus_id) if focus_id else ""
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
            stale_restate = bool(owed) and not _needs_explanation(progress, owed)
        if not wrong_mode and not stale_quiz and not stale_micro and not stale_reteach and not stale_restate and not (
            persisted == "module_summary" and mode != "study"
        ):
            objective_id = ""
            if persisted in {"study_restate", "wrong_reteach", "micro_drill", "assess"}:
                objective_id = str(
                    getattr(progress, "focus_objective_id", "") or ""
                )
            return ControlState(
                persisted,
                mode,
                objective_id,
                STATE_ACTIONS[persisted][0],
                STATE_ACTIONS[persisted],
                objective_name=_objective_name(
                    progress,
                    objective_id
                    or str(getattr(progress, "focus_objective_id", "") or ""),
                ),
            )

    if mode == "review":
        levels = getattr(progress, "mastery_levels", {}) or {}
        due = [
            task
            for task in (progress.review_queue or [])
            if task.state
            and float(levels.get(task.knowledge_point_id, 0.0) or 0.0)
            >= _mastery_threshold(progress, task.knowledge_point_id)
        ]
        if due:
            return ControlState(
                "review_due",
                mode,
                due[0].knowledge_point_id,
                "quiz",
                STATE_ACTIONS["review_due"],
                summary={"due_count": len(due)},
            )
        blockers.append("no-due-review")

    if (
        mode == "study"
        and _module_complete(progress)
        and bool(getattr(progress, "chapter_test_passed", True))
        and not summary_ack
    ):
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

    next_step = learning_policy.next_objective(progress)
    kp_id = str(getattr(next_step, "knowledge_point_id", "") or "")
    kp_type = _objective_type(progress, kp_id)
    if mode == "study" and kp_type in {"concept", "design"}:
        state_id, action = "study_explain", "explain"
    else:
        state_id, action = "study_quiz", "quiz"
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
    if correct:
        pin_explanation(progress, objective_id)
    before = str(getattr(progress, "control_state", "") or "")
    if mode == "review":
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
                    "covered": False,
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
    if str(getattr(progress, "diagnostic_state", "done") or "done") == "running":
        progress.diagnostic_total = int(getattr(progress, "diagnostic_total", 0) or 0) + 1
        if correct:
            progress.diagnostic_correct = int(
                getattr(progress, "diagnostic_correct", 0) or 0
            ) + 1
        if progress.diagnostic_total >= 3:
            progress.diagnostic_state = "done"
            progress.control_state = ""
            next_state = build_state(progress)
            progress.control_state = next_state.state_id
            progress.control_revision += 1
            _trace(progress, "diagnostic_done", before, progress.control_state)
            return TransitionResult(True, next_state, next_state.pending_action)
        else:
            progress.control_state = "diagnostic"
            progress.control_revision += 1
            _trace(progress, "diagnostic_answer", before, progress.control_state)
            return TransitionResult(
                True,
                ControlState(
                    "diagnostic", "study", "", "quiz", STATE_ACTIONS["diagnostic"]
                ),
                "quiz",
            )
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
    result = transition(build_state(progress), event)
    if result.ok:
        progress.control_state = result.state.state_id
        progress.control_revision += 1
    _trace(progress, event, before, str(progress.control_state or ""))
    return result
