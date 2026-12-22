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
    """Read the path, taking the step past a finished sitting the learner asks for.

    A finished module opens the next one, or asks about itself again when it
    was the last or they want practice or several questions; a finished review
    goes on. Both ask as many as they want, until they have had enough. The
    cards have buttons for that, but a closed card must not leave the learner
    with no way forward, and the tutor has no tool for it: moving along the
    path belongs to the program (docs/mastery-control-plane.md).
    """
    from deeptutor.learning.control_plane import ROUTE_COMPLETE, build_state
    from deeptutor.learning.requests import (
        asks_for_more_questions,
        asks_for_practice,
        asks_for_the_next_module,
        asks_to_go_on,
        asks_to_start_studying,
        asks_to_stop,
        just_goes_on,
    )
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    store = LearningStore()
    progress = store.load(path_id)
    if progress is None:
        return LearningProgress(book_id=path_id)
    more = asks_for_more_questions(message)
    if progress.extra_questions and (asks_to_stop(message) or asks_for_the_next_module(message)):
        progress = LearningService(store).ask_extra_questions(path_id, 0)
        more = 0
    left = progress.extra_questions
    state = build_state(progress, mode=mode)
    finished = state.pending_action == "ack_review"
    if finished and just_goes_on(message) and asks_to_go_on(message):
        # "Start the next module" leaves the review instead.
        more = more or int(not asks_to_start_studying(message))
    if more and (left or finished):
        return LearningService(store).ask_extra_questions(path_id, max(more, left))
    if state.state_id != "module_summary":
        return progress
    if more > 1 or more and (ROUTE_COMPLETE in state.blockers or asks_for_practice(message)):
        return LearningService(store).review_module(path_id, questions=more)[0]
    if asks_to_go_on(message):
        return LearningService(store).open_next_module(path_id, progress.current_module_id)
    return progress


async def prepare_turn_policy(context: UnifiedContext) -> None:
    """Resolve this turn's policy unless an earlier entry point already did."""
    metadata = context.metadata
    path_id = str(metadata.get("mastery_path_id") or "")
    if not path_id or metadata.get("mastery_policy") is not None:
        return
    said = metadata.get("learner_message")
    message = str(context.user_message if said is None else said)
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
