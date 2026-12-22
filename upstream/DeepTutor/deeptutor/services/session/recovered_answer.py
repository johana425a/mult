"""Keep the text a learner already saw when a turn's worker disappears.

A worker that loses its lease (process killed, frozen, Redis flake) stops
without writing anything: it can no longer prove ownership. Leader recovery
then ends the turn as ``worker_lost``. The answer text that streamed before
the loss is only in the turn's event journal, so a reopened conversation,
which reads messages, would show the question with no answer at all.

:func:`save_recovered_answer` is called by the recovery paths after they have
won the terminal write. It saves the streamed answer text once, as the
assistant message of that turn, under the turn's own question.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_ANSWER_CALL_KINDS = frozenset({"llm_final_response", "agent_loop_round"})


def _answer_text(events: list[dict[str, Any]]) -> str:
    retracted: set[str] = set()
    for event in events:
        metadata = event.get("metadata") or {}
        if (
            metadata.get("trace_kind") == "call_status"
            and metadata.get("call_state") == "complete"
            and metadata.get("answer_visible") is False
            and metadata.get("call_id")
        ):
            retracted.add(str(metadata["call_id"]))
    parts: list[str] = []
    for event in events:
        if event.get("type") != "content":
            continue
        metadata = event.get("metadata") or {}
        call_id = metadata.get("call_id")
        if call_id and metadata.get("call_kind") not in _ANSWER_CALL_KINDS:
            continue
        if call_id and str(call_id) in retracted:
            continue
        parts.append(str(event.get("content") or ""))
    return "".join(parts)


def _answering_model(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The model the turn announced, stored the way a finished answer stores it."""
    for event in reversed(events):
        model = (event.get("metadata") or {}).get("resolved_model")
        if event.get("source") == "model" and isinstance(model, dict) and model:
            return {"resolved_model": model}
    return {}


async def _question_id(store: Any, session_id: str, turn_id: str, events: list[dict[str, Any]]) -> Any:
    for event in events:
        if event.get("type") == "session":
            regenerated = (event.get("metadata") or {}).get("regenerated_from_message_id")
            if regenerated is not None:
                return regenerated
    get_messages = getattr(store, "get_messages", None)
    if not callable(get_messages):
        return None
    for message in reversed(await get_messages(session_id)):
        if message.get("role") == "user" and (message.get("metadata") or {}).get("turn_id") == turn_id:
            return message.get("id")
    return None


async def save_recovered_answer(
    store: Any, turn_id: str, *, open_question: bool = False
) -> int | str | None:
    """Save a lost turn's streamed answer text; return the new message id.

    With ``open_question`` the turn ended on a card that the learner can still
    answer. The card needs its message even when no text came with it.
    """
    try:
        turn = await store.get_turn(turn_id)
        if not turn or turn.get("assistant_message_id") is not None:
            return None
        if str(turn.get("status") or "") not in {"failed", "cancelled"} and not open_question:
            return None
        get_events = getattr(store, "get_turn_events", None) or getattr(store, "get_events", None)
        if not callable(get_events) or not callable(getattr(store, "add_message", None)):
            return None
        events = await get_events(turn_id, 0)
        text = _answer_text(events)
        if not text.strip() and not open_question:
            return None
        session_id = str(turn.get("session_id") or "")
        parent = await _question_id(store, session_id, turn_id, events)
        kwargs: dict[str, Any] = {"parent_message_id": parent} if parent is not None else {}
        message_id = await store.add_message(
            session_id=session_id,
            role="assistant",
            content=text,
            capability=str(turn.get("capability") or ""),
            events=[],
            metadata={
                **({} if open_question else {"recovered_partial_answer": True}),
                **_answering_model(events),
            },
            **kwargs,
        )
        link = getattr(store, "link_turn_message", None)
        if callable(link):
            await link(turn_id, message_id)
        return message_id
    except Exception:
        logger.warning("Could not keep the streamed answer of lost turn %s", turn_id, exc_info=True)
        return None


__all__ = ["save_recovered_answer"]
