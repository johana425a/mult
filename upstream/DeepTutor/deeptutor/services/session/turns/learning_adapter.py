"""Generated behavior slice of the unified turn runtime."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.core.trace import build_trace_metadata

from .._turn_runtime_shared import _topic_material_manifest

if TYPE_CHECKING:
    from deeptutor.learning.storage import MasteryPathLease
    from deeptutor.services.session.protocol import SessionStoreProtocol

    from .._turn_runtime_shared import _TurnExecution


logger = logging.getLogger(__name__)
_STARTED = time.time()

#: Shorter than this, reading the materials is not worth a word.
_UNNOTICED_SECONDS = 0.7


class LearningTurnAdapter:
    if TYPE_CHECKING:
        store: SessionStoreProtocol
        _lock: asyncio.Lock
        _executions: dict[str, _TurnExecution]

        async def _publish_live_event(
            self,
            execution: _TurnExecution,
            event: StreamEvent,
        ) -> dict[str, Any]: ...

        async def cancel_turn(self, turn_id: str) -> bool: ...

    async def _is_awaiting_user_reply(self, turn_id: str) -> bool:
        async with self._lock:
            execution = self._executions.get(turn_id)
            return execution is not None and execution.awaiting_user_reply

    async def _release_superseded_lease(self, path_id: str, lease: MasteryPathLease) -> None:
        """Free ``lease`` when its turn can no longer be working on the path.

        Two cases release it. A turn that is no longer ``running`` (finished,
        or orphaned by a restart) is simply gone. A turn parked inside
        ``ask_user`` is alive but idle — it holds the lease for as long as the
        learner takes to answer, which may be forever. Since the posed question
        is persisted on the path itself, the arriving turn resumes exactly
        where the parked one stopped, so handing the path over loses nothing;
        the parked turn is cancelled rather than left to mutate a path it no
        longer owns. Only a turn that is actively generating keeps the lease.
        """
        from deeptutor.learning.storage import LearningStore

        # Liveness is coordinator-owned. A request handled by another worker
        # must never infer that a persisted running turn is orphaned merely
        # because no Python task exists in this process.
        leased_turn = await self.store.get_turn(lease.turn_id)
        alive = leased_turn is not None and str(leased_turn.get("status") or "") == "running"
        if alive:
            if not await self._is_awaiting_user_reply(lease.turn_id):
                # Genuinely busy — leave the lease, and let the store report
                # the conflict to the caller.
                return
            await self.cancel_turn(lease.turn_id)
        # Scoped to the superseded turn id, so a lease already re-taken by
        # someone else survives.
        await asyncio.to_thread(
            LearningStore().release_path_lease,
            path_id,
            turn_id=lease.turn_id,
        )

    def _begin_topic_materials(
        self, path_id: str, *, designing: bool
    ) -> asyncio.Task[tuple[str, dict[str, str]]]:
        """What the tutor is told about the goal's materials, and their texts.

        Long files are read behind the turns, so this takes seconds at most
        (ADR 0069), longer only for the turn that designs the outline.
        """
        from deeptutor.learning.whole_documents import OUTLINE_SECONDS, TURN_SECONDS

        wait = OUTLINE_SECONDS if designing else TURN_SECONDS
        return asyncio.create_task(asyncio.to_thread(_topic_material_manifest, path_id, wait))

    async def _finish_topic_materials(
        self,
        execution: _TurnExecution,
        reading: asyncio.Task[tuple[str, dict[str, str]]],
    ) -> tuple[str, dict[str, str]]:
        """Wait for the materials, and tell the learner about it when that takes a while."""

        async def tell(state: str) -> None:
            await self._publish_live_event(
                execution,
                StreamEvent(
                    type=StreamEventType.PROGRESS,
                    source="mastery",
                    metadata={"trace_kind": "materials_reading", "call_state": state},
                ),
            )

        done, _ = await asyncio.wait({reading}, timeout=_UNNOTICED_SECONDS)
        if done:
            return reading.result()
        await tell("running")
        materials = await reading
        await tell("complete")
        return materials

    async def _commit_mastery_card_answer(
        self,
        *,
        path_id: str,
        session_id: str,
        turn_id: str,
        question_id: str,
        answer: str,
        retry_turn_id: str = "",
    ) -> None:
        """Record an answer submitted from a card that outlived its turn.

        Posing a question ends the turn, so the answer comes back as the next
        turn's message rather than through a parked turn's reply queue.
        Committing it here — before the tutor's first token — is what lets
        ``mastery_status`` report the interaction as ``answered`` carrying the
        learner's own words, so the model grades what they actually picked
        instead of having to pair a bare "C" with a question from scrollback.

        Do not spend a model call or move a session if the durable answer
        cannot be attributed to this turn or its exact failed attempt.
        """
        from deeptutor.learning.models import InteractionStatus
        from deeptutor.learning.service import LearningService, StaleInteractionError
        from deeptutor.services.session.turn_rejection import StaleMasteryAnswer

        def _commit() -> None:
            saved = LearningService().record_question_answer(
                path_id,
                answer,
                interaction_id=question_id,
                session_id=session_id,
                turn_id=turn_id,
            )
            if not (
                saved and saved.interaction_id == question_id
                and saved.session_id == session_id and saved.user_answer == answer
                and (
                    (saved.turn_id == turn_id and saved.status == InteractionStatus.ANSWERED)
                    or (
                        retry_turn_id and saved.turn_id == retry_turn_id
                        and saved.status in {InteractionStatus.ANSWERED, InteractionStatus.GRADED}
                    )
                )
            ):
                raise StaleMasteryAnswer()

        try:
            await asyncio.to_thread(_commit)
        except StaleInteractionError as exc:
            raise StaleMasteryAnswer() from exc

    async def _typed_card_answer(
        self, *, path_id: str, session_id: str, message: str
    ) -> dict[str, str]:
        """The open choice question this message answers, when it plainly does.

        "B" in the composer is the same answer as a tap on B. Left to the tutor
        it counted only when the model called ``mastery_grade``; when it posed
        the next question instead, the learner's answer was gone. Anything but a
        plain pick stays with the tutor.
        """
        from deeptutor.learning.models import InteractionStatus
        from deeptutor.learning.pending import is_typed_choice
        from deeptutor.learning.storage import LearningStore

        if not path_id or not message.strip():
            return {}
        try:
            interaction = await asyncio.to_thread(LearningStore().get_active_interaction, path_id)
        except Exception:
            logger.warning("Failed to read the open question on %s", path_id, exc_info=True)
            return {}
        if (
            interaction is None
            or interaction.status == InteractionStatus.ANSWERED
            or interaction.session_id != session_id
            or interaction.question.question_type != "choice"
            or not is_typed_choice(message, interaction.question.choice_map)
        ):
            return {}
        return {"question_id": interaction.interaction_id, "text": message}

    async def _check_typed_drill(self, *, path_id: str, message: str) -> dict[str, Any]:
        """Check a practice drill that the learner answers in the composer.

        Its card has a button for that; "B" in the conversation says the same.
        Returns the ruling for the tutor, or ``{}``.
        """
        if not path_id or not message.strip():
            return {}
        from deeptutor.capabilities.mastery.tools import settle_typed_drill

        try:
            return await settle_typed_drill(path_id, message)
        except Exception:
            logger.warning("Failed to check the open drill on %s", path_id, exc_info=True)
            return {}

    async def _grade_submitted_card_answer(
        self,
        execution: _TurnExecution,
        *,
        path_id: str,
        answer: dict[str, Any],
        session_mode: str = "",
    ) -> dict[str, Any] | None:
        """Rule on a card answer now, before the tutor writes a word.

        Everything the card needs to show a verdict is already server-side:
        the expected label and the explanation were registered when the
        question was posed. Waiting for the tutor to call ``mastery_grade``
        left the learner looking at their own pick for as long as a full LLM
        round took — half a minute, for a ruling that takes milliseconds and
        was never the model's to make.

        The verdict is published as the ``mastery_grade`` tool result the card
        already reads, so it renders with no client change and persists with
        the turn (a reload still shows it). The tutor's own grade call later in
        the turn replays the same committed attempt rather than scoring twice.

        Best-effort: an answer that cannot be graded — a stale card, an
        unreadable pick — leaves the interaction as it was for the tutor to
        sort out, and never sinks the turn.
        """
        question_id = str((answer or {}).get("question_id") or "").strip()
        text = str((answer or {}).get("text") or "")
        if not path_id or not question_id or not text:
            return None
        # Grading is one deterministic engine operation and this tool is its
        # only entry point; calling it here keeps that logic in one place
        # rather than growing a second copy on the runtime side.
        from deeptutor.capabilities.mastery.tools import MasteryGradeTool

        try:
            result = await MasteryGradeTool().execute(
                _mastery_path_id=path_id,
                _session_id=execution.session_id,
                _turn_id=execution.turn_id,
                question_id=question_id,
                answer=text,
                # Only review changes how an answer moves the path. An outline
                # sitting may still settle a card that was already open.
                _mastery_session_mode="review" if session_mode == "review" else None,
            )
        except Exception:
            logger.warning(
                "Failed to grade mastery card answer for path %s question %s",
                path_id,
                question_id,
                exc_info=True,
            )
            return None
        payload = (result.metadata or {}).get("mastery_grade")
        if not result.success or not isinstance(payload, dict):
            return None
        # A learner can answer the snapshot in another chat of the same
        # course. That transcript has a verdict but no posting of its own.
        # Attach the public prompt to the display event, never to model input.
        display = {"mastery_grade": payload}
        try:
            from deeptutor.learning.models import InteractionStatus
            from deeptutor.learning.question_card import graded_question_card
            from deeptutor.learning.storage import LearningStore

            settled = await asyncio.to_thread(
                LearningStore().get_interaction, path_id, question_id
            )
            if (
                settled and settled.status == InteractionStatus.GRADED
                and settled.session_id == execution.session_id
                and settled.turn_id == execution.turn_id
                and settled.question.question_id == question_id
            ):
                display["mastery_graded_question"] = graded_question_card(settled.question)
        except Exception:
            logger.warning("Could not attach the public prompt to a grade", exc_info=True)
        # One complete trace group, the same shape the dispatcher emits for a
        # tool the model called: a lone result with no terminal status renders
        # as a row that never stops running.
        call_id = f"mastery-grade-{execution.turn_id}-{question_id}"
        trace_meta = build_trace_metadata(
            call_id=call_id,
            phase="grading",
            label="Mastery Grade",
            call_kind="tool_call",
            trace_id=call_id,
            tool="mastery_grade",
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.TOOL_RESULT,
                source="mastery",
                stage="grading",
                content=result.content,
                metadata={
                    **trace_meta,
                    "trace_kind": "tool_result",
                    "tool_metadata": display,
                },
            ),
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.PROGRESS,
                source="mastery",
                stage="grading",
                content="",
                metadata={
                    **trace_meta,
                    "trace_kind": "call_status",
                    "call_state": "complete",
                },
            ),
        )
        return payload

    async def _skip_said_in_words(self, path_id: str, message: str) -> dict[str, Any]:
        from deeptutor.capabilities.mastery.turn_policy import declined_question
        from deeptutor.learning.storage import LearningStore

        try:
            progress = await asyncio.to_thread(LearningStore().load, path_id)
            return {"question_id": declined_question(progress, message)}
        except Exception:
            logger.warning("Failed to read mastery path %s", path_id, exc_info=True)
            return {}

    async def _skip_card_question(
        self,
        execution: _TurnExecution,
        *,
        path_id: str,
        skip: dict[str, Any],
        message: str = "",
    ) -> dict[str, Any] | None:
        """Drop the question the learner declined, before the tutor starts.

        A posed question ends its turn and stays open on the path, so a learner
        who does not want to answer it had no way past it: the engine holds one
        open question, and the tutor's next ``mastery_quiz`` simply re-presents
        the same card. Abandoning it here — the same place a card answer is
        graded — means the tutor's first ``mastery_status`` already sees a path
        with nothing pending, and can move on without being told to.

        Scoped to the question the card named: by the time this runs, an open
        question that is *not* the one on the learner's card is one they never
        declined. Saying "enough" in *message* declines an extra question the
        same way, so that its card closes too.

        Best-effort, like grading: a stale card must not sink the turn.
        """
        if not path_id:
            return None
        if not skip and message:
            skip = await self._skip_said_in_words(path_id, message)
        question_id = str((skip or {}).get("question_id") or "").strip()
        if not question_id:
            return None
        from deeptutor.capabilities.mastery.tools import MasterySkipQuestionTool
        from deeptutor.learning.service import LearningService

        try:
            service = await asyncio.to_thread(LearningService)
            active = await asyncio.to_thread(service.store.get_active_interaction, path_id)
            if active is None or active.interaction_id != question_id:
                # Already answered, already skipped, or superseded. Nothing to
                # drop, and nothing the card can be told that it does not
                # already show.
                return None
            result = await MasterySkipQuestionTool().execute(
                _mastery_path_id=path_id,
                _session_id=execution.session_id,
                _turn_id=execution.turn_id,
                _mastery_card_skip=skip,
            )
        except Exception:
            logger.warning(
                "Failed to skip mastery card question for path %s question %s",
                path_id,
                question_id,
                exc_info=True,
            )
            return None
        payload = (result.metadata or {}).get("mastery_skip_question")
        if not result.success or not isinstance(payload, dict):
            return None
        # The tool reports the interaction it dropped; the card matches on the
        # id it was posed with, which is the same value. Stated explicitly so
        # the card can find its own verdict without trusting that.
        payload = {**payload, "question_id": question_id}
        call_id = f"mastery-skip-{execution.turn_id}-{question_id}"
        trace_meta = build_trace_metadata(
            call_id=call_id,
            phase="grading",
            label="Mastery Skip",
            call_kind="tool_call",
            trace_id=call_id,
            tool="mastery_skip_question",
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.TOOL_RESULT,
                source="mastery",
                stage="grading",
                content=result.content,
                metadata={
                    **trace_meta,
                    "trace_kind": "tool_result",
                    "tool_metadata": {"mastery_skip_question": payload},
                },
            ),
        )
        await self._publish_live_event(
            execution,
            StreamEvent(
                type=StreamEventType.PROGRESS,
                source="mastery",
                stage="grading",
                content="",
                metadata={
                    **trace_meta,
                    "trace_kind": "call_status",
                    "call_state": "complete",
                },
            ),
        )
        return payload

    async def _acquire_mastery_path_lease(
        self,
        *,
        path_id: str,
        session_id: str,
        turn_id: str,
        owns_path: bool,
        reserve_answer: bool = False,
    ) -> None:
        """Reserve answers without moving the session until the commit succeeds."""
        from deeptutor.learning.storage import LearningStore, PathLeaseConflictError

        learning_store = LearningStore()
        lease = await asyncio.to_thread(learning_store.get_path_lease, path_id)
        if lease is not None and lease.turn_id != turn_id:
            if lease.session_id != "__path_api__":
                await self._release_superseded_lease(path_id, lease)
            elif lease.turn_id.startswith("turn_") and lease.acquired_at < _STARTED:
                # An interrupted admission from a previous run. Ordinary
                # administrative leases (api-*) remain owned by the router.
                if self.coordinator is None or not await self.coordinator.get_lease(lease.turn_id):
                    await self._release_superseded_lease(path_id, lease)
        try:
            await asyncio.to_thread(
                learning_store.acquire_path_lease,
                path_id,
                # A turn without a chat row would look orphaned. Use the
                # existing path mutation fence until the row is durable.
                "__path_api__" if reserve_answer else session_id,
                turn_id,
                bind_session=False,
                create_unbound_path=not reserve_answer,
            )
        except KeyError:
            if not reserve_answer:
                raise
            from deeptutor.services.session.turn_rejection import StaleMasteryAnswer

            raise StaleMasteryAnswer() from None
        except PathLeaseConflictError as exc:
            raise RuntimeError(
                "mastery_path_busy: "
                f"path {path_id!r} is already active in session {exc.lease.session_id!r}"
            ) from exc
        if not reserve_answer:
            try:
                await asyncio.to_thread(
                    learning_store.bind_session, path_id, session_id, owns_path=owns_path
                )
            except BaseException:
                await asyncio.to_thread(learning_store.release_path_lease, path_id, turn_id=turn_id)
                raise

    @staticmethod
    async def _validate_mastery_session_topic(
        *,
        session_id: str,
        requested_path_id: str,
        remembered_path_id: str,
    ) -> None:
        """Reject a topic URL paired with a conversation held on another path.

        A conversation is on exactly one path, so this is a comparison against
        one value: the membership the store holds, or — for a conversation
        that predates memberships — the path remembered on the session. A
        conversation with neither is new and may start anywhere.

        An in-chat ``mastery_switch`` moves the membership itself, so a
        legitimate move is never seen here as a mismatch.
        """

        from deeptutor.learning.storage import LearningStore

        learning_store = LearningStore()
        current = await asyncio.to_thread(
            learning_store.path_id_for_session,
            session_id,
        )
        expected = current or str(remembered_path_id or "").strip()
        if expected and requested_path_id != expected:
            from deeptutor.learning.navigation import can_resume_pending_session

            if await asyncio.to_thread(
                can_resume_pending_session, learning_store, requested_path_id,
                session_id, current, remembered_path_id,
            ):
                return
            raise RuntimeError(
                "mastery_session_topic_mismatch: "
                f"session {session_id!r} is on path {expected!r}, not {requested_path_id!r}"
            )
