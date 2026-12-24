"""Resolve what a mastery turn may do, once, before its first model round.

The capability, the native loops and the Harness bridge can each be the first to
need it, so all of them call :func:`prepare_turn_policy`; the first call wins.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
import re

from deeptutor.capabilities.mastery.mode import OUTLINE, REVIEW, STUDY, normalize_mode
from deeptutor.core.context import UnifiedContext
from deeptutor.learning.models import LearningProgress


#: The letter of an option, which makes "A, but I never learned this" an answer.
_LABEL_RE = re.compile(
    r"(?<![A-Za-z])(?:[A-H](?![A-Za-z'’])|[a-h](?=\W*[\u4e00-\u9fff]))|[\u4e00-\u9fff]\s*[a-h](?![A-Za-z])"
)


def set_turn_policy(context: UnifiedContext, progress: LearningProgress) -> None:
    """Point the rest of the turn at the path as it stands in *progress*."""
    from deeptutor.learning.control_plane import ACTION_TOOLS, LEARNER_STOPS
    from deeptutor.learning.mastery_policy import resolve_mastery_policy
    from deeptutor.learning.requests import just_stops, pauses_micro_drill

    metadata = context.metadata
    policy = resolve_mastery_policy(
        progress,
        mode=normalize_mode(metadata.get("mastery_session_mode")),
    )
    finished = policy.pending_action in ("ack_review", "ack_summary")
    message = _request(context)
    pause_drill = (
        policy.state_id == "micro_drill"
        and pauses_micro_drill(message)
        and not _LABEL_RE.search(message)
    )
    if policy.state_id != "outline" and not finished and (pause_drill or just_stops(message)):
        # Whatever the path would ask next can wait. An open card stays open.
        cards = {*ACTION_TOOLS.values(), "mastery_grade", "mastery_micro_drill_result"}
        policy = replace(
            policy,
            pending_action="",
            allowed_actions=(),
            allowed_tools=tuple(tool for tool in policy.allowed_tools if tool not in cards),
            follow_up_tools=(),
            blockers=(LEARNER_STOPS,),
        )
    metadata["mastery_policy"] = policy


def _request(context: UnifiedContext) -> str:
    """The learner's message, unless it is the answer to a card."""
    if context.metadata.get("mastery_card_answered"):
        return ""
    said = context.metadata.get("learner_message")
    return str(context.user_message if said is None else said)


def declined_question(progress: LearningProgress | None, message: str) -> str:
    """The open question the learner drops in words, or ``""``.

    "Skip this one" drops any question, as the button on its card does. An
    extra one also goes when they say "enough", because they asked for it on
    top of what the path needs. One of the opening diagnosis goes when they do
    not know, which is all it wanted to find out, or want the lesson first.
    Any other question of the path stays open, so that they find it again when
    they come back.
    """
    from deeptutor.learning.control_plane import in_diagnostic
    from deeptutor.learning.requests import (
        asks_for_lessons_first,
        just_leaves,
        just_passes,
        just_skips,
    )

    question = progress.pending_question if progress is not None else None
    if question is None:
        return ""
    if just_skips(message):
        declined = True
    elif progress.extra_questions:
        declined = just_leaves(message)
    else:
        declined = (
            in_diagnostic(progress)
            and not _LABEL_RE.search(message)
            and (just_passes(message) or asks_for_lessons_first(message))
        )
    return question.question_id if declined else ""


def _skips_the_diagnosis(progress: LearningProgress, message: str, mode: str) -> bool:
    """Whether the learner asks for the lessons while the path would still test them."""
    from deeptutor.learning.control_plane import diagnostic_objective
    from deeptutor.learning.requests import asks_for_explanation, asks_for_lessons_first

    return (
        mode == STUDY
        and progress.pending_question is None
        # Without an outline yet, "teach me biology" names the goal.
        and bool(diagnostic_objective(progress))
        and (asks_for_explanation(message) or asks_for_lessons_first(message))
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
        just_skips,
    )
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    store = LearningStore()
    progress = store.load(path_id)
    if progress is None:
        return LearningProgress(book_id=path_id)
    if declined_question(progress, message):
        # The card's own skip runs before this; other entry points have none.
        progress, _ = LearningService(store).abandon_active_question(path_id)
    elif just_skips(message) and build_state(progress, mode=mode).state_id == "micro_drill":
        progress = LearningService(store).skip_drill(path_id)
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
    message = _request(context)
    mode = normalize_mode(metadata.get("mastery_session_mode"))
    progress = await asyncio.to_thread(_load, path_id, message, mode)
    if _leaves_for_study(progress, message, mode):
        from deeptutor.capabilities.mastery.binding import change_mode
        from deeptutor.learning.storage import LearningStore

        # The turn runtime tells the open client once the turn ends, so the
        # buttons above the conversation follow.
        await change_mode(str(context.session_id or ""), path_id, STUDY, LearningStore())
        metadata["mastery_session_mode"] = mode = STUDY
    if _skips_the_diagnosis(progress, message, mode):
        from deeptutor.learning.requests import asks_for_lessons_first
        from deeptutor.learning.service import LearningService
        from deeptutor.learning.storage import LearningStore

        service = LearningService(LearningStore())
        if asks_for_lessons_first(message):
            # It holds for the rest of the course, not for the diagnosis alone.
            await asyncio.to_thread(
                service.record_learner_profile,
                path_id,
                fields={"teaching_strategy": "teach_first"},
            )
        progress = await asyncio.to_thread(service.end_diagnostic, path_id)
    set_turn_policy(context, progress)


__all__ = ["prepare_turn_policy", "set_turn_policy"]
