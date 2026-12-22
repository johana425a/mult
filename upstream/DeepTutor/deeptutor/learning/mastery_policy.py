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

# "restate" is an explain card with a restatement prompt.
ACTION_TOOLS.setdefault("restate", "mastery_explain")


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

    def allows_tool(self, name: str) -> bool:
        return str(name or "") in self.allowed_tools

    def to_dict(self) -> dict[str, Any]:
        return {
            "state_id": self.state_id,
            "mode": self.mode,
            "objective_id": self.objective_id,
            "objective_name": self.objective_name,
            "pending_action": self.pending_action,
            "allowed_actions": list(self.allowed_actions),
            "allowed_tools": list(self.allowed_tools),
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


def resolve_mastery_policy(
    progress: LearningProgress,
    *,
    mode: str = "study",
    coverage: str = "",
    brief_hash: str = "",
) -> MasteryTurnPolicy:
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
    tools = list(tools_for_actions(actions))
    if mode == "outline":
        tools += ["mastery_build", "mastery_revise"]
    else:
        if progress.pending_question is not None:
            # The learner may type the answer instead of picking it on the card.
            tools.append("mastery_grade")
        if control.state_id == "assess":
            # Asked for more teaching instead of explaining.
            tools.append("mastery_explain")
        # The two honest ways past a stuck objective. Neither gives credit.
        tools += ["mastery_defer_objective", "mastery_repair_question"]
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
    )


__all__ = [
    "BASE_TOOLS",
    "MasteryTurnPolicy",
    "resolve_mastery_policy",
    "tools_for_actions",
]
