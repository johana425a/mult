"""One resolved policy per mastery turn.

The control plane owns the state. This module turns that state into the exact
set of actions and tools the turn may use, once. Pipeline, dispatch and tools
read the policy instead of rebuilding state or keeping their own maps.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from deeptutor.learning.control_plane import (
    ACTION_TOOLS,
    STATE_ACTIONS,
    ControlState,
    awaits_explanation,
    build_state,
)
from deeptutor.learning.models import LearningProgress

BASE_TOOLS: tuple[str, ...] = (
    "mastery_status",
    "read_source",
    "rag",
    "ask_user",
    "read_memory",
    "write_memory",
)

#: Right in every mode and state: what the learner says about themselves, which
#: other goals they have, and going to one of those or back to ordinary chat.
#: Changing course keeps the lease and access checks of the path. It neither
#: grades an answer nor moves the lesson on.
SHARED_TOOLS: tuple[str, ...] = (
    "mastery_profile",
    "mastery_paths",
    "mastery_switch",
    "mastery_leave",
)

#: Reading the open folder. A course with materials needs it too: the lesson
#: brief names files nobody chose and pages without text (ADR 0060).
WORKSPACE_READ_TOOLS: tuple[str, ...] = (
    "workspace_list",
    "workspace_search",
    "workspace_read",
    "workspace_document_read",
)

#: The two cards that open an objective. Grading, assessing a reply, setting an
#: objective aside or building the outline ends a step inside the turn, and the
#: tutor can only go straight on if it was shown these when the turn started.
STEP_CARD_TOOLS: tuple[str, ...] = ("mastery_quiz", "mastery_explain")

# "restate" is an explain card with a restatement prompt.
ACTION_TOOLS.setdefault("restate", "mastery_explain")

OUTLINE_TOOLS: tuple[str, ...] = (
    *BASE_TOOLS,
    *SHARED_TOOLS,
    "mastery_materials",
    "mastery_build",
    "mastery_revise",
    *WORKSPACE_READ_TOOLS,
)

#: The two honest ways past a stuck objective. Neither gives credit.
PAST_AN_OBJECTIVE: tuple[str, ...] = ("mastery_defer_objective", "mastery_repair_question")


@dataclass(frozen=True)
class MasteryTurnPolicy:
    state_id: str
    mode: str
    objective_id: str
    objective_name: str
    pending_action: str
    allowed_actions: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    coverage: str = ""
    brief_hash: str = ""
    blockers: tuple[str, ...] = ()
    follow_up_tools: tuple[str, ...] = ()

    def allows_tool(self, name: str) -> bool:
        """Whether *name* may run in the step the turn is in now."""
        return str(name or "") in self.allowed_tools

    @property
    def offered_tools(self) -> tuple[str, ...]:
        """What the model is shown when the turn starts.

        A little more than ``allowed_tools``: the shown list is fixed for the
        whole turn, while the step can change inside it.
        """
        return tuple(dict.fromkeys((*self.allowed_tools, *self.follow_up_tools)))

    def refusal(self, name: str) -> str:
        """Why *name* did not run, and what the current step does have."""
        step = [tool for tool in self.allowed_tools if tool.startswith("mastery_")]
        asks = f"; it asks for {self.pending_action!r}" if self.pending_action else ""
        return (
            f"Tool call not executed: {name} is not part of the current mastery step "
            f"({self.state_id}{asks}). Mastery tools you can use now: {', '.join(step)}. "
            "mastery_status.do_next says which one comes next."
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "state_id": self.state_id,
            "mode": self.mode,
            "objective_id": self.objective_id,
            "objective_name": self.objective_name,
            "pending_action": self.pending_action,
            "allowed_actions": list(self.allowed_actions),
            "allowed_tools": list(self.allowed_tools),
            "offered_tools": list(self.offered_tools),
            "coverage": self.coverage,
            "brief_hash": self.brief_hash,
            "blockers": list(self.blockers),
        }


def tools_for_actions(actions: tuple[str, ...]) -> tuple[str, ...]:
    tools = list(BASE_TOOLS)
    for action in actions:
        tool = ACTION_TOOLS.get(action)
        if tool and tool not in tools:
            tools.append(tool)
    return tuple(tools)


def mode_tools(policy: MasteryTurnPolicy) -> tuple[str, ...]:
    """What any step of this sitting can offer, always in the same order.

    The tutor is given the definitions of all of them with its fixed rules
    (ADR 0110). Those rules open every request, so this list may depend on the
    mode, never on the step: another list would mean reading the whole
    conversation again at the full price. ``offered_tools`` stays the authority
    on what the present step has.
    """
    if policy.mode == "outline":
        # Without an outline, a study sitting also shows the two opening cards.
        return tuple(dict.fromkeys((*OUTLINE_TOOLS, *policy.follow_up_tools)))
    return tuple(
        dict.fromkeys(
            (
                *BASE_TOOLS,
                *SHARED_TOOLS,
                *STEP_CARD_TOOLS,
                *ACTION_TOOLS.values(),
                "mastery_grade",
                "mastery_micro_drill_result",
                *WORKSPACE_READ_TOOLS,
                *PAST_AN_OBJECTIVE,
            )
        )
    )


def resolve_mastery_policy(
    progress: LearningProgress,
    *,
    mode: str = "study",
    coverage: str = "",
    brief_hash: str = "",
) -> MasteryTurnPolicy:
    """Resolve what this turn may do.

    Everything the prompts and tool results tell the tutor to call must be in
    ``offered_tools`` for the state they describe; ``tests/r11`` checks that.
    """
    if mode == "outline" or not any(m.knowledge_points for m in progress.modules):
        # Without an outline there is nothing to study or review yet, whatever
        # mode the conversation was left in.
        return MasteryTurnPolicy(
            state_id="outline",
            mode="outline",
            objective_id="",
            objective_name="",
            pending_action="",
            allowed_actions=(),
            allowed_tools=OUTLINE_TOOLS,
            coverage=coverage,
            brief_hash=brief_hash,
            # Built in a study sitting, the outline can be started right away.
            follow_up_tools=() if mode == "outline" else STEP_CARD_TOOLS,
        )
    control = build_state(progress, mode=mode)
    actions = tuple(control.allowed_actions or STATE_ACTIONS.get(control.state_id, ()))
    if (
        mode == "review"
        and control.state_id == "assess"
        and getattr(progress, "pending_question", None) is None
        and not awaits_explanation(progress)
    ):
        # A persisted assess state without a learner answer is stale. Review
        # asked for a question; do not trap the turn on a tool that needs an
        # answer that does not exist.
        actions = ("quiz",)
    tools = [*tools_for_actions(actions), *SHARED_TOOLS]
    follow_ups = [] if control.state_id == "module_summary" else list(STEP_CARD_TOOLS)
    if progress.pending_question is not None:
        # The learner may type the answer instead of picking it on the card.
        # A wrong answer then asks for a correction card.
        tools.append("mastery_grade")
        follow_ups.append("mastery_reteach")
    if control.state_id == "assess":
        # Asked for more teaching instead of explaining.
        tools.append("mastery_explain")
    if control.state_id == "micro_drill":
        # The learner may answer the drill in the conversation.
        tools.append("mastery_micro_drill_result")
    tools += WORKSPACE_READ_TOOLS
    tools += PAST_AN_OBJECTIVE
    return MasteryTurnPolicy(
        state_id=control.state_id,
        mode=control.mode,
        objective_id=control.objective_id,
        objective_name=control.objective_name,
        pending_action=control.pending_action,
        allowed_actions=actions,
        allowed_tools=tuple(dict.fromkeys(tools)),
        coverage=coverage,
        brief_hash=brief_hash,
        blockers=tuple(control.blockers),
        follow_up_tools=tuple(follow_ups),
    )


__all__ = [
    "BASE_TOOLS",
    "MasteryTurnPolicy",
    "OUTLINE_TOOLS",
    "PAST_AN_OBJECTIVE",
    "SHARED_TOOLS",
    "STEP_CARD_TOOLS",
    "WORKSPACE_READ_TOOLS",
    "mode_tools",
    "resolve_mastery_policy",
    "tools_for_actions",
]
