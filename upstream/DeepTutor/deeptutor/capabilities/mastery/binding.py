"""Moving a live turn from one mastery path to another.

A conversation and a path have independent lifetimes: a path outlives any one
chat, and a chat may work several paths in sequence. The binding between them
is therefore not a property of the session — it is state that has to be changed
in three places at once, and this module is the only thing allowed to change
it:

* **the lease** — exclusion is per path, so leaving one and entering another is
  a handoff, not two independent operations. Released by *turn*, since the path
  a turn began on is not the path it may end on.
* **the session preference** — what the next turn resumes on.
* **the live turn** — what the rest of *this* turn's tool calls operate on,
  applied through a caller-supplied binder so nothing here needs to know what a
  turn context is.

Order matters: release before acquire (one lease row per turn), and persist
only after the acquire succeeds, so a rejected handoff leaves the learner
exactly where they were.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging

from deeptutor.learning.identity import sanitize_mastery_path_id

logger = logging.getLogger(__name__)

# Rebinds the running turn to a path id. Injected by the loop capability, which
# is the only layer that holds the turn context.
PathBinder = Callable[[str], None]


class PathBindingError(RuntimeError):
    """The requested path cannot be entered."""


async def rebind_active_path(
    *,
    path_id: str,
    session_id: str,
    turn_id: str,
    bind_turn: PathBinder | None,
    require_existing: bool = True,
) -> str:
    """Move this turn (and the conversation) onto ``path_id``.

    Returns the resolved path id. Raises :class:`PathBindingError` when the
    target does not exist or is busy in another conversation.
    """
    from deeptutor.learning.storage import (
        LearningStore,
        PathLeaseConflictError,
    )

    target = sanitize_mastery_path_id(path_id)
    store = LearningStore()
    if require_existing and not await asyncio.to_thread(store.exists, target):
        raise PathBindingError(
            f"No mastery path {path_id!r} exists. Call mastery_paths for the "
            "ids you can switch to, or mastery_build to create one here."
        )

    # One lease row per turn: the old one has to go before the new one can be
    # taken, and both are scoped to this turn so a concurrent conversation on
    # either path is never disturbed.
    released = await asyncio.to_thread(store.release_leases_for_turn, turn_id)
    try:
        await asyncio.to_thread(store.acquire_path_lease, target, session_id, turn_id)
    except PathLeaseConflictError as exc:
        # Put the learner back where they were rather than stranding the turn
        # with no lease at all.
        if released and released != target:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(store.acquire_path_lease, released, session_id, turn_id)
        raise PathBindingError(
            f"Mastery path {target!r} is being tutored in another conversation "
            f"right now (session {exc.lease.session_id!r}). Try again once that "
            "turn finishes."
        ) from exc

    _apply(bind_turn, target)
    await _remember_on_session(session_id, target)
    return target


async def leave_active_path(
    *,
    session_id: str,
    turn_id: str,
    bind_turn: PathBinder | None,
) -> str:
    """Detach the conversation from any named path.

    The conversation falls back to the scratch path it owns itself — the same
    binding a mastery chat that was never pointed at a path would get — so the
    learner can start something new here without disturbing the course they
    stepped away from.
    """
    from deeptutor.learning.storage import LearningStore

    scratch = sanitize_mastery_path_id(session_id or "default")
    resolved = await rebind_active_path(
        path_id=scratch,
        session_id=session_id,
        turn_id=turn_id,
        bind_turn=bind_turn,
        require_existing=False,
    )
    if session_id:
        # Mark the conversation as the scratch path's owner, the same way an
        # unbound mastery turn resolves it, so deleting the conversation takes
        # the scratch path with it instead of leaving an empty orphan behind.
        # Ownership is sticky in the store, so this can only ever add it.
        await asyncio.to_thread(LearningStore().bind_session, resolved, session_id, owns_path=True)
    # Clear the stored association so the next turn resolves the fallback for
    # itself rather than being pinned to a scratch id that may be renamed.
    await _remember_on_session(session_id, "")
    return resolved


def _apply(bind_turn: PathBinder | None, path_id: str) -> None:
    if bind_turn is not None:
        bind_turn(path_id)


async def _remember_on_session(session_id: str, path_id: str) -> None:
    """Persist the association so the next turn resumes on the same path.

    What the conversation remembered about the old path goes with it: an
    objective of that course would otherwise be the only one the next card may
    be for, and the new course has no such objective.

    Best-effort: the handoff itself has already happened, and a conversation
    that forgets its path merely falls back to its own scratch path next turn.
    """
    if not session_id:
        return
    try:
        from deeptutor.services.session import get_session_store

        store = get_session_store()
        session = await store.get_session(session_id) or {}
        remembered = (session.get("preferences") or {}).get("mastery_path_id")
        changes: dict[str, object] = {"mastery_path_id": path_id}
        if remembered != path_id:
            changes.update(
                mastery_goal_id=path_id,
                mastery_group_id=path_id,
                mastery_objective_id="",
                mastery_next_kp_id="",
                mastery_review_handoff=False,
            )
        await store.update_session_preferences(session_id, changes)
    except Exception:
        logger.warning(
            "Failed to persist mastery path %r on session %s", path_id, session_id, exc_info=True
        )


async def remember_mode_on_session(session_id: str, mode: str) -> None:
    """Persist the conversation's mode so the next turn resumes in it.

    The same shape as :func:`_remember_on_session` above, and best-effort for
    the same reason: the switch has already taken effect for the rest of this
    turn, and a conversation that forgets it merely resumes where it began —
    visibly, because the mode is shown above the transcript.
    """
    if not session_id or not mode:
        return
    try:
        from deeptutor.services.session import get_session_store

        await get_session_store().update_session_preferences(
            session_id, {"mastery_session_mode": mode}
        )
    except Exception:
        logger.warning(
            "Failed to persist mastery mode %r on session %s", mode, session_id, exc_info=True
        )


async def remember_review_handoff(session_id: str, pending: bool) -> None:
    """Persist that review handed the learner to study before any explanation."""
    if not session_id:
        return
    try:
        from deeptutor.services.session import get_session_store

        await get_session_store().update_session_preferences(
            session_id, {"mastery_review_handoff": bool(pending)}
        )
    except Exception:
        logger.warning(
            "Failed to persist review handoff on session %s", session_id, exc_info=True
        )


async def remember_next_kp(session_id: str, knowledge_point_id: str) -> None:
    """Persist the only objective the next card may target."""
    if not session_id:
        return
    try:
        from deeptutor.services.session import get_session_store

        await get_session_store().update_session_preferences(
            session_id, {"mastery_next_kp_id": str(knowledge_point_id or "")}
        )
    except Exception:
        logger.warning(
            "Failed to persist next knowledge point on session %s",
            session_id,
            exc_info=True,
        )


async def review_handoff_pending(session_id: str) -> bool:
    """Read the durable handoff flag. The only read path for tutoring tools."""
    if not session_id:
        return False
    try:
        from deeptutor.services.session import get_session_store

        session = await get_session_store().get_session(session_id)
        preferences = (session or {}).get("preferences") or {}
        return bool(preferences.get("mastery_review_handoff"))
    except Exception:
        logger.warning(
            "Failed to read review handoff on session %s", session_id, exc_info=True
        )
        return False


async def remember_asked(session_id: str, knowledge_point_id: str, prompt: str) -> None:
    """Keep the wording of an explanation question for the question bank.

    The question lives on a card in the transcript, and the turn that judges
    the answer no longer has to have that card in front of it.
    """
    if not session_id:
        return
    try:
        from deeptutor.services.session import get_session_store

        await get_session_store().update_session_preferences(
            session_id, {"mastery_asked": {"objective": knowledge_point_id, "prompt": prompt}}
        )
    except Exception:
        logger.warning(
            "Failed to persist the explanation question on session %s", session_id, exc_info=True
        )


async def asked_prompt(session_id: str, knowledge_point_id: str) -> str:
    """The last explanation question put for this objective, or ``""``."""
    if not session_id:
        return ""
    try:
        from deeptutor.services.session import get_session_store

        session = await get_session_store().get_session(session_id)
        asked = ((session or {}).get("preferences") or {}).get("mastery_asked") or {}
        return str(asked["prompt"]) if asked.get("objective") == knowledge_point_id else ""
    except Exception:
        logger.warning(
            "Failed to read the explanation question on session %s", session_id, exc_info=True
        )
        return ""


async def remember_materials(session_id: str, path_id: str, names: dict[str, str]) -> None:
    """Keep which materials this conversation has had the notes on, in the notes' order."""
    if not session_id:
        return
    try:
        from deeptutor.services.session import get_session_store

        await get_session_store().update_session_preferences(
            session_id, {"mastery_materials": {"path_id": path_id, "names": names}}
        )
    except Exception:
        logger.warning(
            "Failed to persist the materials given on session %s", session_id, exc_info=True
        )


async def materials_given(session_id: str, path_id: str) -> dict[str, str]:
    """What :func:`remember_materials` kept for this path."""
    if not session_id:
        return {}
    try:
        from deeptutor.services.session import get_session_store

        session = await get_session_store().get_session(session_id)
        kept = ((session or {}).get("preferences") or {}).get("mastery_materials") or {}
        return dict(kept["names"]) if kept.get("path_id") == path_id else {}
    except Exception:
        logger.warning(
            "Failed to read the materials given on session %s", session_id, exc_info=True
        )
        return {}


async def remember_pending_assess(session_id: str, kind: str) -> None:
    """Persist that a long-answer card is waiting for ``mastery_assess``."""
    if not session_id:
        return
    try:
        from deeptutor.services.session import get_session_store

        await get_session_store().update_session_preferences(
            session_id,
            {"mastery_pending_assess_kind": str(kind or "")},
        )
    except Exception:
        logger.warning(
            "Failed to persist pending assess on session %s", session_id, exc_info=True
        )


async def change_mode(
    session_id: str,
    path_id: str,
    requested: str,
    store: object,
) -> bool:
    """Apply a mode change once. Returns True for review -> study.

    The API button and the ``mastery_mode`` tool both call this; neither writes
    the mode or handoff preference directly.
    """
    from deeptutor.learning.service import LearningService
    from deeptutor.services.session import get_session_store

    session = await get_session_store().get_session(session_id) if session_id else None
    previous = str(((session or {}).get("preferences") or {}).get("mastery_session_mode") or "")
    transition = previous == "review" and requested == "study"
    if transition and path_id:
        # Leaving the review is not a wish to skip what is due.
        await asyncio.to_thread(
            LearningService(store).abandon_active_question, path_id, skipped=False
        )
    if previous and previous != requested and path_id:
        # Extra practice belongs to the sitting it was asked for in.
        await asyncio.to_thread(LearningService(store).ask_extra_questions, path_id, 0)
    await remember_mode_on_session(session_id, requested)
    await remember_review_handoff(session_id, transition)
    return transition


__all__ = [
    "PathBindingError",
    "change_mode",
    "leave_active_path",
    "materials_given",
    "rebind_active_path",
    "remember_materials",
    "remember_mode_on_session",
    "remember_pending_assess",
    "remember_next_kp",
    "remember_review_handoff",
    "review_handoff_pending",
]
