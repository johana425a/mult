"""Resolve what a mastery turn may do, once, before its first model round.

The capability, the native loop and the Harness bridge can each be the first to
need it, so all three call :func:`prepare_turn_policy`; the first call wins.
"""

from __future__ import annotations

import asyncio

from deeptutor.capabilities.mastery.mode import OUTLINE, REVIEW, STUDY, normalize_mode
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.models import LearningProgress


def set_turn_policy(context: UnifiedContext, progress: LearningProgress) -> None:
    """Point the rest of the turn at the path as it stands in *progress*."""
    from deeptutor.learning.mastery_policy import resolve_mastery_policy

    metadata = context.metadata
    metadata["mastery_policy"] = resolve_mastery_policy(
        progress,
        mode=normalize_mode(metadata.get("mastery_session_mode")),
        has_materials=bool(
            metadata.get("mastery_topic_source_index") or metadata.get("source_index")
        ),
    )


def _leaves_for_study(progress: LearningProgress, message: str, mode: str) -> bool:
    """Whether the learner just said the current sitting is over and lessons begin.

    The mode buttons do this too. Asking the learner to press one after they
    have said "good, let's start" only makes them say it twice.
    """
    from deeptutor.learning.control_plane import build_state
    from deeptutor.learning.requests import asks_to_start_studying

    if mode == STUDY or not any(module.knowledge_points for module in progress.modules):
        return False
    finished_review = mode == REVIEW and (
        build_state(progress, mode=mode).pending_action == "ack_review"
    )
    return (mode == OUTLINE or finished_review) and asks_to_start_studying(message)


def _load(path_id: str, message: str, mode: str) -> LearningProgress:
    """Read the path, opening the next module when the learner asks to go on.

    The summary card has a button for that, but a closed card must not leave
    the learner with no way forward, and the tutor has no tool for it: moving
    along the path belongs to the program (docs/mastery-control-plane.md).
    """
    from deeptutor.learning.control_plane import build_state
    from deeptutor.learning.requests import asks_to_go_on
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    store = LearningStore()
    progress = store.load(path_id)
    if progress is None:
        return LearningProgress(book_id=path_id)
    if (
        mode == STUDY
        and asks_to_go_on(message)
        and build_state(progress, mode=mode).state_id == "module_summary"
    ):
        progress = LearningService(store).open_next_module(path_id, progress.current_module_id)
    return progress


async def prepare_turn_policy(context: UnifiedContext) -> None:
    """Resolve this turn's policy unless an earlier entry point already did."""
    metadata = context.metadata
    path_id = str(metadata.get("mastery_path_id") or "")
    if not path_id or metadata.get("mastery_policy") is not None:
        return
    said = metadata.get("learner_message")
    message = str(context.user_message or "") if said is None else str(said)
    mode = normalize_mode(metadata.get("mastery_session_mode"))
    progress = await asyncio.to_thread(_load, path_id, message, mode)
    if _leaves_for_study(progress, message, mode):
        from deeptutor.capabilities.mastery.binding import change_mode
        from deeptutor.learning.storage import LearningStore

        # The turn runtime tells the open client once the turn ends, so the
        # buttons above the conversation follow.
        await change_mode(str(context.session_id or ""), path_id, STUDY, LearningStore())
        metadata["mastery_session_mode"] = STUDY
    set_turn_policy(context, progress)


__all__ = ["prepare_turn_policy", "set_turn_policy"]
