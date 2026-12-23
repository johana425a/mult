"""What a turn still does once its answer is saved (DeepSteam ADR 0098).

The conversation gets its title, and the answer is read once more. The composer
is free by then: the learner's next message cancels both (``request_preparer``)
instead of being turned away, and a shutdown does not wait for the reading.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
from typing import TYPE_CHECKING, Any

from deeptutor.core.stream import StreamEvent, StreamEventType

from .._turn_runtime_shared import _repair_chinese_emphasis_for_persistence, _TurnExecution

if TYPE_CHECKING:
    from deeptutor.services.session.protocol import SessionStoreProtocol

logger = logging.getLogger(__name__)


class AfterAnswer:
    if TYPE_CHECKING:
        store: SessionStoreProtocol

        async def _publish_live_event(
            self,
            execution: _TurnExecution,
            event: StreamEvent,
        ) -> dict[str, Any]: ...

        async def _maybe_generate_session_title(
            self,
            *,
            execution: _TurnExecution,
            session_id: str,
            ui_language: str,
        ) -> None: ...

    async def _follow_up_answer(
        self,
        execution: _TurnExecution,
        done: StreamEvent,
        *,
        language: str,
        name_session: bool,
        read: Callable[[], Awaitable[str | None]] | None,
    ) -> None:
        """Name the conversation, and put below the answer what *read* found wrong in it."""
        if name_session:
            execution.title_task = asyncio.create_task(
                self._maybe_generate_session_title(
                    execution=execution, session_id=execution.session_id, ui_language=language
                )
            )
        has_answer = done.metadata.get("assistant_message_id") is not None
        if read is not None and has_answer and not execution.shutdown_requested:
            execution.reading_task = asyncio.create_task(read())
        try:
            note = await _outcome(execution.reading_task, "Second reading", execution.turn_id)
            if note:
                await self._add_below_answer(execution, done, note, language)
            await _outcome(execution.title_task, "Session title generation", execution.turn_id)
        finally:
            for task in (execution.title_task, execution.reading_task):
                if task is not None:
                    task.cancel()

    async def _add_below_answer(
        self, execution: _TurnExecution, done: StreamEvent, note: str, language: str
    ) -> None:
        """Add *note* to the saved answer, then to the pages that show it."""
        answer_id = done.metadata["assistant_message_id"]
        text = "\n\n" + _repair_chinese_emphasis_for_persistence(note, language)
        try:
            if not await self.store.append_to_answer(execution.session_id, answer_id, text):
                return
        except Exception:
            logger.warning(
                "Cannot save what was added to the answer of turn %s",
                execution.turn_id, exc_info=True,
            )
            return
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.CONTENT,
                source=done.source,
                stage="responding",
                content=text,
                # The page and the store read from the last event how long the
                # answer took. This is no part of that time.
                timestamp=done.timestamp,
                metadata={
                    "call_id": f"second-reading-{execution.turn_id}",
                    "call_kind": "llm_final_response",
                    "trace_role": "response",
                    "trace_kind": "llm_output",
                    "added_to_message": answer_id,
                },
            ),
        )


async def _outcome(task: asyncio.Task[Any] | None, what: str, turn_id: str) -> Any:
    """What *task* gave, or None when it failed or the learner's next message cancelled it."""
    if task is None:
        return None
    await asyncio.wait({task})
    if task.cancelled():
        return None
    if (failure := task.exception()) is not None:
        # Not debug: nothing else shows that this step does not work.
        logger.warning("%s failed for turn %s", what, turn_id, exc_info=failure)
        return None
    return task.result()
