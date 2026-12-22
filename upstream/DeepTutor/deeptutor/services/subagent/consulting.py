"""One consult, as the chat tool and the sidebar both run it (ADR 0075)."""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, Any

from deeptutor.services.subagent.types import (
    EVENT_LOG,
    EVENT_REASONING,
    EVENT_TEXT,
    EVENT_TOOL,
    EVENT_TOOL_RESULT,
    ConsultResult,
    SubagentEvent,
)

if TYPE_CHECKING:
    from deeptutor.services.subagent.base import OnEvent, SubagentBackend

logger = logging.getLogger(__name__)

#: How often the growing text of one row is passed on.
_STEP_SECONDS = 0.25

#: What the agents say about a session they no longer have: "No conversation found
#: with session ID …" (Claude Code), "no rollout found for thread id …" (Codex).
_SESSION_GONE = re.compile(
    r"\bno (?:conversation|session|thread|rollout)s? (?:was |were )?found\b"
    r"|\b(?:conversation|session|thread|rollout)\b.{0,80}\b(?:not found|does ?n[o']t exist|no longer exists)\b"
    r"|\b404 not found\b.{0,80}/session/|\bexecution_task_missing\b",
    re.IGNORECASE,
)


class _Steps:
    """Pass events on, the growing text of one row only a few times a second.

    A backend sends the whole text of a row again with every token, and each
    event is stored and sent to the page. An answer of 2,000 tokens was kept
    2,000 times.
    """

    def __init__(self, on_event: OnEvent) -> None:
        self._on_event = on_event
        self._row: str | None = None
        self._sent_at = 0.0
        self._held: SubagentEvent | None = None

    async def pass_on(self, event: SubagentEvent) -> None:
        row = event.meta.get("merge_id") if event.kind in (EVENT_TEXT, EVENT_REASONING) else None
        if row and row == self._row and time.monotonic() - self._sent_at < _STEP_SECONDS:
            self._held = event
            return
        if row != self._row:
            await self.finish()
        self._held = None
        self._row = row
        await self._on_event(event)
        self._sent_at = time.monotonic()

    async def finish(self) -> None:
        held, self._held = self._held, None
        if held is not None:
            await self._on_event(held)


async def consult_agent(
    backend: SubagentBackend,
    question: str,
    *,
    on_event: OnEvent,
    session_id: str | None = None,
    **options: Any,
) -> ConsultResult:
    """Ask *backend*, in a new session when the one to resume is gone.

    Agents delete their old sessions. Until then the chat kept the id of the lost
    one, and every later question to that agent failed. The question is asked
    again only if the agent had not begun to work on it.
    """
    began = False
    said: list[str] = []

    async def ask(session: str | None) -> ConsultResult:
        steps = _Steps(on_event)

        async def listen(event: SubagentEvent) -> None:
            nonlocal began
            if event.kind in (EVENT_TEXT, EVENT_REASONING, EVENT_TOOL, EVENT_TOOL_RESULT):
                began = True
            else:
                said.append(event.text)
            await steps.pass_on(event)

        try:
            return await backend.consult(question, on_event=listen, session_id=session, **options)
        finally:
            await steps.finish()

    def gone(*words: object) -> bool:
        text = "\n".join(str(word) for word in (*words, *said))
        return bool(session_id) and not began and _SESSION_GONE.search(text) is not None

    try:
        result = await ask(session_id)
        if result.final_text or not gone(result.error):
            return result
    except Exception as exc:
        if not gone(exc, getattr(exc, "code", "")):
            raise
    logger.info("%s no longer has session %s; starting a new one", backend.kind, session_id)
    await on_event(
        SubagentEvent(kind=EVENT_LOG, text="The earlier session no longer exists. Starting a new one.")
    )
    result = await ask(None)
    result.new_session = True
    return result


__all__ = ["consult_agent"]
