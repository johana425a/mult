"""Leader-only recovery of turns whose owner lease has expired."""

from __future__ import annotations

import contextlib
import logging
from typing import Any

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.session.protocol import TurnRepository

from .protocol import RuntimeCoordinator
from .types import TurnFailureCode, TurnStatus

logger = logging.getLogger(__name__)


_ACTIVE_STATUSES = frozenset(
    {TurnStatus.QUEUED.value, TurnStatus.RUNNING.value, TurnStatus.WAITING_INPUT.value}
)


# Here an ordinary message goes on with the conversation, so the answer to a
# card can be one. The other capabilities would take it for a new request.
_CONVERSATIONS = frozenset({"", "chat", "mastery_path", "immersive_reading"})


def _question_left_open(turn: dict[str, Any], events: list[dict[str, Any]]) -> bool:
    """The turn only waited for the learner, who can still answer (ADR 0049)."""
    from deeptutor.services.session.ask_user_trace import open_question

    regenerates = any(
        event.get("type") == "session"
        and (event.get("metadata") or {}).get("regenerated_from_message_id") is not None
        for event in events
    )
    return (
        turn.get("status") == TurnStatus.WAITING_INPUT.value
        and str(turn.get("capability") or "") in _CONVERSATIONS
        # The answer that this turn was to replace stays the good one.
        and not regenerates
        and open_question(events) is not None
    )


def _ending_events(
    turn: dict[str, Any], failure: dict[str, Any] | None, retry_flags: dict[str, Any]
) -> list[dict[str, Any]]:
    """What ends a turn whose owner is gone: an error and DONE, or an open question."""
    if failure is None:
        ends = [
            (
                StreamEventType.DONE,
                "",
                {"status": TurnStatus.COMPLETED.value, "open_question": True},
            )
        ]
    else:
        done = {
            "status": TurnStatus.FAILED.value,
            "error_code": TurnFailureCode.WORKER_LOST.value,
            "retryable": True,
        }
        ends = [
            (
                StreamEventType.ERROR,
                failure["content"],
                {**failure["metadata"], **retry_flags},
            ),
            (StreamEventType.DONE, "", {**done, **retry_flags}),
        ]
    # Complete envelopes: the page refuses an event without a timestamp, and
    # would then wait for the end of this turn for good.
    return [
        StreamEvent(
            type=kind,
            source="turn_recovery",
            stage="recovery",
            content=content,
            metadata=metadata,
            session_id=str(turn.get("session_id") or ""),
            turn_id=str(turn["id"]),
        ).to_dict()
        for kind, content, metadata in ends
    ]


async def end_lost_turn(
    coordinator: RuntimeCoordinator,
    repository: TurnRepository,
    turn: dict[str, Any],
    *,
    stopped: bool = False,
) -> bool:
    """End one unfinished turn whose owner is gone and keep the text it wrote.

    A turn that only waited for the learner's answer did not fail. It ends with
    its question open, and the answer starts the next turn. ``stopped`` says
    that the learner gave the question up.

    The status changes first, under the fencing token of the lost owner:
    whoever ended the turn before keeps the outcome, and nothing is added to
    it. Returns whether this call ended the turn.
    """
    from deeptutor.services.llm.turn_recovery import (
        auto_retry_flags_from_events,
        worker_lost_failure,
    )
    from deeptutor.services.session.recovered_answer import save_recovered_answer

    turn_id = str(turn["id"])
    fencing_token = int(turn.get("fencing_token") or 0)
    # The learner sees this event when the chat reopens: calm copy in the
    # conversation's language; the diagnostic stays in the server log.
    language = "en"
    with contextlib.suppress(Exception):
        session = await repository.get_session(str(turn.get("session_id") or ""))
        language = str(((session or {}).get("preferences") or {}).get("language") or "en")
    failure = worker_lost_failure(language)

    streamed = await coordinator.read_events(turn_id)
    if streamed:
        await repository.append_events(turn_id, streamed, fencing_token=fencing_token)
        seen = streamed
        # A turn that already ran a tool or posted a card must not be
        # regenerated silently by a client; Retry stays available.
        retry_flags = auto_retry_flags_from_events(streamed)
    else:
        # The process ended with its journal. What the turn did after the last
        # save is unknown, so only the learner may start it again.
        seen = await repository.get_events(turn_id, 0)
        retry_flags = {**auto_retry_flags_from_events(seen), "auto_retry": False}

    asks = not stopped and _question_left_open(turn, seen)
    logger.warning(
        "Ending turn %s: its worker is gone%s", turn_id, "; its question stays open" if asks else ""
    )
    outcome: dict[str, Any] = {
        "error": failure["content"],
        "failure_code": TurnFailureCode.WORKER_LOST.value,
        "retryable": True,
    }
    if not await repository.transition_turn(
        turn_id,
        TurnStatus.COMPLETED.value if asks else TurnStatus.FAILED.value,
        expected_status=str(turn["status"]),
        fencing_token=fencing_token,
        **({} if asks else outcome),
    ):
        return False
    # Keep the answer text the learner already saw before the loss.
    await save_recovered_answer(repository, turn_id, open_question=asks)
    # A page that misses these still learns the outcome from the turn itself.
    try:
        # Numbered by the repository, which outlives the coordinator's journal.
        for event in await repository.append_events(
            turn_id,
            _ending_events(turn, None if asks else failure, retry_flags),
            fencing_token=fencing_token,
        ):
            await coordinator.publish_event(turn_id, event)
    except Exception:
        logger.warning("Could not publish the end of lost turn %s", turn_id, exc_info=True)
    return True


class TurnRecoveryService:
    def __init__(
        self,
        coordinator: RuntimeCoordinator,
        repository: TurnRepository,
    ) -> None:
        self.coordinator = coordinator
        self.repository = repository
        self.backlog = 0
        self._looked_back = False

    async def recover_once(self) -> int:
        expired = await self.coordinator.list_expired_turn_ids()
        try:
            left = await self._left_by_an_earlier_run()
        except Exception:
            logger.warning("Could not look for turns of an earlier run", exc_info=True)
            left = []
        turn_ids = list(dict.fromkeys([*expired, *left]))
        self.backlog = len(turn_ids)
        recovered = 0
        for turn_id in turn_ids:
            try:
                outcome = await self._recover_turn(turn_id)
                # An expired id can belong to a different user repository.
                # Do not globally acknowledge it until the leader finds the
                # repository that owns the turn.
                if outcome is None:
                    continue
                if outcome:
                    recovered += 1
                await self.coordinator.acknowledge_expired_turn(turn_id)
            except Exception:
                logger.exception("Failed to recover expired turn %s", turn_id)
        self.backlog = max(0, self.backlog - recovered)
        return recovered

    async def _left_by_an_earlier_run(self) -> list[str]:
        """Unfinished turns of a process that ended without closing them.

        The in-memory coordinator knows only the turns of its own process, so
        their leases never expire here. Redis keeps the leases itself.
        """
        if self._looked_back or getattr(self.coordinator, "mode", "") != "memory":
            return []
        turns = await self.repository.list_nonterminal_turns()
        left = [
            str(turn["id"])
            for turn in turns
            if await self.coordinator.get_lease(str(turn["id"])) is None
        ]
        self._looked_back = True
        return left

    async def _recover_turn(self, turn_id: str) -> bool | None:
        turn = await self.repository.get_turn(turn_id)
        if turn is None:
            return None
        if turn.get("status") not in _ACTIVE_STATUSES:
            return False
        return await end_lost_turn(self.coordinator, self.repository, turn)


__all__ = ["TurnRecoveryService", "end_lost_turn"]
