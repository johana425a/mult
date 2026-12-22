"""Deterministic module close-out data.

No model call, no new tool: the dashboard and the summary card read the same
projection of persisted progress.
"""

from __future__ import annotations

from typing import Any

from deeptutor.learning import policy as learning_policy
from deeptutor.learning.models import LearningProgress


def _module_index(progress: LearningProgress, module_id: str) -> int:
    for index, module in enumerate(progress.modules):
        if module.id == module_id:
            return index
    return 0


def build_module_summary(
    progress: LearningProgress,
    module_id: str = "",
) -> dict[str, Any]:
    if not progress.modules:
        return {
            "complete": False,
            "blockers": ["no-modules"],
            "module_id": "",
            "module_name": "",
            "mastered_count": 0,
            "total_count": 0,
            "checkpoint_passed": False,
            "micro_covered": 0,
            "micro_total": 0,
            "abilities": [],
            "retained_risks": [],
            "next_review_at": None,
            "next_module_id": "",
            "next_module_name": "",
            "bridge_text": "",
            "next_objectives": [],
            "route_complete": True,
        }

    target_id = module_id or progress.current_module_id
    index = _module_index(progress, target_id)
    module = progress.modules[index]
    kps = list(module.knowledge_points)
    mastered = [kp for kp in kps if learning_policy.is_mastered(progress, kp)]
    pending_ids = {kp.id for kp in kps}
    queue = [
        row
        for row in (progress.micro_drill_queue or [])
        if str(row.get("point_id") or "") in pending_ids
    ]
    # The queue stores point text, not module ids; an empty queue is complete.
    micro_total = len(progress.micro_drill_queue or [])
    micro_covered = sum(
        1 for row in (progress.micro_drill_queue or []) if row.get("covered")
    )
    has_pending = progress.pending_question is not None
    blockers: list[str] = []
    if len(mastered) < len(kps):
        blockers.append("unmastered-objectives")
    if has_pending:
        blockers.append("pending-question")
    if micro_total and micro_covered < micro_total:
        blockers.append("micro-uncovered")
    complete = not blockers
    checkpoint_passed = complete

    next_module = (
        progress.modules[index + 1] if index + 1 < len(progress.modules) else None
    )
    next_objectives = (
        [kp.name for kp in next_module.knowledge_points[:3]] if next_module else []
    )
    due = [task.due_at for task in (progress.review_queue or []) if task.due_at]
    bridge = ""
    if next_module and complete:
        bridge = (
            f"你刚掌握的《{module.name}》，是下一模块《{next_module.name}》的前提。"
        )

    risks = [
        {
            "knowledge_point_id": kp.id,
            "name": kp.name,
            "mastery": learning_policy.display_mastery(progress, kp),
        }
        for kp in kps
        if not learning_policy.is_mastered(progress, kp)
    ][:3]

    return {
        "complete": complete,
        "blockers": blockers,
        "module_id": module.id,
        "module_name": module.name,
        "mastered_count": len(mastered),
        "total_count": len(kps),
        "checkpoint_passed": checkpoint_passed,
        "micro_covered": micro_covered,
        "micro_total": micro_total,
        "abilities": [kp.name for kp in mastered][:6],
        "retained_risks": risks,
        "next_review_at": min(due) if due else None,
        "next_module_id": next_module.id if next_module else "",
        "next_module_name": next_module.name if next_module else "",
        "bridge_text": bridge,
        "next_objectives": next_objectives,
        "route_complete": next_module is None,
    }
