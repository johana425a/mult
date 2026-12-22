"""One application service used by WebSocket, CLI, and Python SDK adapters."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncIterator
import contextlib
import hashlib
import json
import logging
import time
from typing import Any

from deeptutor.runtime.coordination import RuntimeCoordinator
from deeptutor.services.session.protocol import ActiveTurnConflict, SessionStoreProtocol
from deeptutor.services.session.turn_runtime import TurnRuntimeManager
from deeptutor.services.workspace.activity import workspace_writer

from .contracts import TurnRequest

logger = logging.getLogger(__name__)


class TurnApplicationService:
    def __init__(
        self,
        store_provider: Any,
        runtime_registry: Any,
        coordinator: RuntimeCoordinator,
    ) -> None:
        self.store_provider = store_provider
        self.runtime_registry = runtime_registry
        self.coordinator = coordinator
        #: Starts in progress per submission. A repeated send of one message
        #: shares its reservation with the first one.
        self._starting: Counter[str] = Counter()

    def _resolve(self) -> tuple[SessionStoreProtocol, TurnRuntimeManager]:
        store = self.store_provider.get()
        return store, self.runtime_registry.get(store)

    @workspace_writer
    async def start_turn(
        self, payload: TurnRequest | dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        request = (
            payload if isinstance(payload, TurnRequest) else TurnRequest.model_validate(payload)
        )
        payload = request.to_payload()
        from deeptutor.services.workspace.context import get_workspace_scope, workspace_context

        # SDK/CLI callers may specify the scope in the request instead of
        # wrapping their application in workspace_context. Resolve it before
        # the store/runtime, and let the spawned turn inherit this context.
        if get_workspace_scope() is None and "workspace_id" in payload:
            with workspace_context(payload.get("workspace_id")):
                return await self.start_turn(payload)
        store, runtime = self._resolve()
        submission_id = str(request.client_submission_id or "")
        self._starting[submission_id] += 1
        try:
            return await self._start_admitted(request, payload, store, runtime)
        except Exception:
            release = getattr(store, "release_unstarted", None)
            session_id = str(payload.get("session_id") or "")
            shared = submission_id and self._starting[submission_id] > 1
            if callable(release) and session_id and not shared:
                try:
                    await release(
                        session_id,
                        submission_id or None,
                        created_session=not request.session_id,
                    )
                except Exception:
                    logger.warning("Could not undo a refused start", exc_info=True)
            raise
        finally:
            self._starting[submission_id] -= 1
            if not self._starting[submission_id]:
                del self._starting[submission_id]

    async def _start_admitted(
        self,
        request: TurnRequest,
        payload: dict[str, Any],
        store: SessionStoreProtocol,
        runtime: TurnRuntimeManager,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Start the turn. ``payload`` names the session as soon as it is known."""
        reserve = getattr(store, "reserve_submission", None)
        submission_turn = getattr(store, "submission_turn", None)
        if (
            request.client_submission_id
            and request.persist_user_message
            and not request.regenerate
            and callable(reserve)
            and callable(submission_turn)
        ):
            identity_payload = {
                key: value
                for key, value in payload.items()
                if key not in {"session_id", "workspace_id"}
            }
            digest = hashlib.sha256(
                json.dumps(identity_payload, sort_keys=True, default=str).encode()
            ).hexdigest()
            payload["session_id"] = await reserve(
                request.client_submission_id, digest, request.session_id
            )
            prior = await submission_turn(request.client_submission_id)
            if prior is not None and prior["status"] not in {"failed", "cancelled"}:
                session = await store.get_session(payload["session_id"])
                if session is None:
                    raise RuntimeError("Conversation not found in this workspace.")
                return session, prior
        elif not request.session_id and callable(getattr(store, "release_unstarted", None)):
            payload["session_id"] = (await store.ensure_session(None))["id"]
        try:
            session, turn = await runtime.start_turn(payload)
        except ActiveTurnConflict:
            if request.client_submission_id and callable(reserve) and callable(submission_turn):
                prior = await submission_turn(request.client_submission_id)
                if prior is not None:
                    session = await store.get_session(prior["session_id"])
                    if session is not None:
                        return session, prior
            # Retry once, and only after something was actually reclaimed, so a
            # session busy with a live turn still gets its conflict.
            session_id = str(payload.get("session_id") or "")
            if not session_id or not await self._reclaim_unowned_active_turn(session_id):
                raise
            session, turn = await runtime.start_turn(payload)
        await store.update_session_preferences(
            session["id"],
            {
                "language": str(payload.get("language") or "en"),
                "notebook_references": list(payload.get("notebook_references") or []),
                "history_references": list(payload.get("history_references") or []),
                "book_references": list(payload.get("book_references") or []),
                "reading_references": list(payload.get("reading_references") or []),
                "question_notebook_references": list(
                    payload.get("question_notebook_references") or []
                ),
                "knowledge_bases": list(payload.get("knowledge_bases") or []),
                "partner_group_references": list(payload.get("partner_group_references") or []),
            },
        )
        # Keep historical source references even when the current turn no
        # longer selects them. Migration must preserve earlier citations too.
        previous = (session.get("preferences") or {}).get("workspace_dependencies", {})
        dependencies = {}
        for key in (
            "notebook_references",
            "history_references",
            "book_references",
            "reading_references",
            "question_notebook_references",
            "knowledge_bases",
        ):
            values = list(previous.get(key) or [])
            for value in list((session.get("preferences") or {}).get(key) or []) + list(
                payload.get(key) or []
            ):
                if value not in values:
                    values.append(value)
            dependencies[key] = values
        await store.update_session_preferences(
            session["id"], {"workspace_dependencies": dependencies}
        )
        return session, turn

    async def regenerate_last_turn(
        self,
        session_id: str,
        overrides: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        _store, runtime = self._resolve()
        try:
            return await runtime.regenerate_last_turn(session_id, overrides=overrides)
        except ActiveTurnConflict:
            if not await self._reclaim_unowned_active_turn(session_id):
                raise
            return await runtime.regenerate_last_turn(session_id, overrides=overrides)

    # How long to keep reading after DONE before closing the stream.
    #
    # DONE is not a turn's last event. The runtime deliberately publishes
    # post-turn metadata after it — notably the LLM-written session title,
    # which ``SessionTitleService`` emits once the answer is saved so the
    # composer and the duration clock stop immediately rather than waiting on
    # the title model. Both loops below used to ``return`` the instant they
    # saw DONE, so every post-DONE event was dropped: the title landed in
    # ``turn_events`` and in the database while no subscriber ever received
    # it, which is why a finished conversation could sit on "New conversation"
    # indefinitely. The frontend even holds its socket open for 15s waiting
    # for that frame; it never had a chance to arrive.
    #
    # End of stream is the turn's lease disappearing, not a timeout.
    #
    # The turn task releases its lease in its own ``finally``, which runs after
    # every post-turn event has been published. So "lease gone" is an honest
    # end-of-stream signal and needs no guessing about how long a title model
    # might take — an idle timeout would have to exceed that model's own 20s
    # ceiling to be safe, and would then hold every finished stream open for
    # 20s whenever no title was written at all.
    #
    # The cap below exists only for a leaked lease; it is not the normal path.
    _POST_DONE_MAX_SECONDS = 30.0
    _CANCEL_WAIT_INTERVAL_SECONDS = 0.05
    _ACTIVE_TURN_STATUSES = frozenset({"queued", "running", "waiting_input"})

    @staticmethod
    def _done_has_tail(event: dict[str, Any]) -> bool:
        """Can more events follow this DONE?"""
        status = str((event.get("metadata") or {}).get("status") or "completed")
        return status == "completed"

    async def subscribe_turn(
        self,
        turn_id: str,
        after_seq: int = 0,
    ) -> AsyncIterator[dict[str, Any]]:
        store, _runtime = self._resolve()
        if await store.get_turn(turn_id) is None:
            return
        last_seq = max(0, int(after_seq))
        done = False
        tail_possible = False

        # Durable replay covers a process/Redis restart. Shared-stream replay
        # then fills the live tail owned by any worker.
        for event in await store.get_events(turn_id, last_seq):
            seq = int(event.get("seq") or 0)
            if seq <= last_seq:
                continue
            last_seq = seq
            if str(event.get("type") or "") == "done":
                done = True
                tail_possible = self._done_has_tail(event)
            yield event
        if done and not tail_possible:
            return

        first_done_at: float | None = time.monotonic() if done else None
        while True:
            emitted = False
            for event in await self.coordinator.read_events(turn_id, last_seq):
                seq = int(event.get("seq") or 0)
                if seq <= last_seq:
                    continue
                emitted = True
                last_seq = seq
                if str(event.get("type") or "") == "done":
                    done = True
                    tail_possible = self._done_has_tail(event)
                    if first_done_at is None:
                        first_done_at = time.monotonic()
                yield event
            if done and not tail_possible:
                return
            if done:
                now = time.monotonic()
                if first_done_at is None:
                    first_done_at = now
                # The turn task publishes its post-turn events before releasing
                # the lease, so once the lease is gone the tail is complete.
                if await self.coordinator.get_lease(turn_id) is None:
                    # A title can land between read_events and lease release.
                    for event in await store.get_events(turn_id, last_seq):
                        if int(event.get("seq") or 0) > last_seq:
                            last_seq = int(event["seq"])
                            yield event
                    return
                if now - first_done_at >= self._POST_DONE_MAX_SECONDS:
                    return
                if not emitted:
                    await asyncio.sleep(0.1)
                continue
            turn = await store.get_turn(turn_id)
            if turn is None:
                return
            status = str(turn.get("status") or "")
            if status in {"completed", "failed", "cancelled"}:
                # DeepSteam commits the terminal row BEFORE publishing DONE
                # with the saved message ids. Do not replace that real frame
                # with an id-less synthetic one while its owner is still live.
                if first_done_at is None:
                    first_done_at = time.monotonic()
                if (await self.coordinator.get_lease(turn_id) is not None
                        and time.monotonic() - first_done_at < self._POST_DONE_MAX_SECONDS):
                    await asyncio.sleep(0.05)
                    continue
                for event in await store.get_events(turn_id, last_seq):
                    if int(event.get("seq") or 0) <= last_seq:
                        continue
                    last_seq = int(event["seq"])
                    done = done or event.get("type") == "done"
                    yield event
                if done:
                    return
                # Legacy and interrupted turns may genuinely lack DONE.
                metadata = {
                    "status": status,
                    "synthesized": True,
                    "error_code": str(turn.get("failure_code") or ""),
                    "retryable": bool(turn.get("retryable")),
                }
                if status == "failed":
                    from deeptutor.services.llm.turn_recovery import normalize_cause, terminal_retryable

                    metadata["retryable"] = terminal_retryable(metadata["error_code"])
                    cause = normalize_cause(metadata["error_code"])
                    if cause:
                        metadata["cause_code"] = cause
                yield {
                    "type": "done",
                    "source": "turn_application",
                    "stage": "",
                    "content": "",
                    "metadata": metadata,
                    "session_id": turn.get("session_id", ""),
                    "turn_id": turn_id,
                    "seq": last_seq + 1,
                    "timestamp": time.time(),
                }
                return
            if not emitted:
                await asyncio.sleep(0.1)

    async def subscribe_session(
        self,
        session_id: str,
        after_seq: int = 0,
    ) -> AsyncIterator[dict[str, Any]]:
        active = await self.check_active_turn(session_id)
        turn_id = str((active or {}).get("turn_id") or "")
        if not turn_id:
            return
        async for event in self.subscribe_turn(turn_id, after_seq):
            yield event

    async def check_active_turn(self, session_id: str) -> dict[str, Any] | None:
        store, _runtime = self._resolve()
        turn = await store.get_active_turn(session_id)
        if turn is None:
            return None
        turn_id = str(turn.get("id") or turn.get("turn_id") or "")
        lease = await self.coordinator.get_lease(turn_id)
        return {
            "turn_id": turn_id,
            "status": str(turn.get("status") or "running") if lease else "recovering",
            "owner_id": lease.owner_id if lease else str(turn.get("owner_id") or ""),
        }

    @workspace_writer
    async def cancel_turn(self, turn_id: str, *, command_id: str | None = None) -> bool:
        store, _runtime = self._resolve()
        turn = await store.get_turn(turn_id)
        if turn is None or turn.get("status") not in {
            "queued",
            "running",
            "waiting_input",
        }:
            return False
        if await self.coordinator.get_lease(turn_id) is None:
            # Nobody owns it, so a queued cancel would never be read. Stopping
            # a turn nothing is executing is what the learner asked for, and
            # the row is what blocks the session — reap it here for the same
            # reason ``submit_user_reply`` does, and report the stop as done
            # rather than as a refusal the UI cannot act on.
            return await self._reap_unowned_live_turn(turn_id)
        await self.coordinator.submit_command(turn_id, "cancel", {}, command_id=command_id)
        # A duplicate command ID means the mutation was already accepted. The
        # WebSocket adapter must acknowledge that retry as success so a client
        # that lost the first ACK can retire its durable outbox entry.
        return True

    @workspace_writer
    async def cancel_turn_and_wait(
        self,
        turn_id: str,
        *,
        command_id: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> bool:
        """Stop a live turn and wait until its owner has finished teardown."""
        if not await self.cancel_turn(turn_id, command_id=command_id):
            return False
        store, _runtime = self._resolve()
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        released = False
        while True:
            turn = await store.get_turn(turn_id)
            status = str((turn or {}).get("status") or "")
            lease = await self.coordinator.get_lease(turn_id)
            if turn is not None and status not in self._ACTIVE_TURN_STATUSES and lease is None:
                released = True
                break
            if turn is None and lease is None:
                released = True
                break
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(self._CANCEL_WAIT_INTERVAL_SECONDS)
        if released:
            # Lease release happens just before the owner's activity guard
            # exits. Leave one polling interval so deletion does not race that
            # final unwind.
            await asyncio.sleep(self._CANCEL_WAIT_INTERVAL_SECONDS)
        return released

    @workspace_writer
    async def submit_user_reply(
        self,
        turn_id: str,
        text: str | None = None,
        *,
        answers: list[dict[str, Any]] | None = None,
        waiting_version: int | None = None,
        command_id: str | None = None,
    ) -> bool:
        store, _runtime = self._resolve()
        turn = await store.get_turn(turn_id)
        if turn is None:
            return False
        if await self.coordinator.get_lease(turn_id) is None:
            # Nobody owns the turn: a queued command would never be read. If
            # the durable row still says ``waiting_input`` it is a zombie —
            # the worker that owned the waiter is gone, and without this the
            # session is blocked forever while the card sits on screen
            # (#1297). Reap it synchronously (the background recovery pass
            # would only sweep it on its next tick) so the client's ack
            # rejection comes with a terminal state to recover from.
            await self._reap_unowned_live_turn(turn_id)
            return False
        # Backport HKUDS/DeepTutor #3452 (59136ce0fb9ad84a6d58324f0bc5c1ba452fc6f8).
        # A retried command can belong to an earlier question in this turn.
        commands = await self.coordinator.read_commands(turn_id)
        if command_id and any(
            prior.kind == "submit_user_reply"
            and prior.payload.get("reply_command_id", prior.command_id) == command_id
            for _, prior in commands
        ):
            return True
        if turn.get("status") != "waiting_input" or any(cmd.kind == "cancel" for _, cmd in commands):
            return False

        # A stale tab can mint a fresh command ID for the previous card.
        # Check what it actually saw before claiming the current pause.
        version = turn["state_version"]
        if waiting_version is not None and waiting_version != version:
            return False
        # The coordinator atomically claims the current question for one tab.
        pause_id = f"reply:{turn_id}:{version}"
        accepted = await self.coordinator.submit_command(
            turn_id,
            "submit_user_reply",
            {
                "text": text or "",
                "answers": answers,
                "waiting_version": version,
                "reply_command_id": command_id,
            },
            command_id=pause_id,
        )
        if accepted is not None:
            return True
        return bool(command_id) and any(
            prior.command_id == pause_id and prior.payload.get("reply_command_id") == command_id
            for _, prior in await self.coordinator.read_commands(turn_id)
        )

    async def _reclaim_unowned_active_turn(self, session_id: str) -> bool:
        """Clear the rows blocking this session that nothing is executing.

        ``_begin_turn_sync`` refuses a new turn while the session owns any row
        in ``queued``/``running``/``waiting_input``. That is right while a turn
        is alive and catastrophic once one is not: a single row left behind by
        a lost worker or a restart blocks *every* later message, with no way
        out from the UI (#1297, #1359). Users reported exactly that — one
        window, no refresh, and a conversation that never accepts another word.

        Liveness is the lease, never the row's age: a turn parked on an
        ``ask_user`` card emits no events, so ``updated_at`` stops advancing
        while it legitimately waits for a person to type. A sweep on age would
        cancel that reader mid-answer. A live worker renews its lease every few
        seconds whether or not it is producing output, so "no lease" is the one
        signal that separates a zombie from a slow human.

        Doing it here rather than on a timer is what makes it safe: the only
        rows ever considered are ones already blocking a real request, so
        there is no window in which a just-inserted turn can be swept before
        its first renewal — the hazard that kept the periodic version out.

        Returns ``True`` when something was reaped and the caller should retry.
        """
        store, _runtime = self._resolve()
        try:
            active = await store.list_active_turns(session_id)
        except Exception:
            return False
        reclaimed = False
        for row in active:
            turn_id = str(row.get("id") or row.get("turn_id") or "")
            if not turn_id:
                continue
            if await self.coordinator.get_lease(turn_id) is not None:
                # Something is genuinely executing it. The conflict is real and
                # the caller should see it.
                continue
            if await self._reap_unowned_live_turn(turn_id):
                reclaimed = True
        return reclaimed

    async def _reap_unowned_live_turn(self, turn_id: str) -> bool:
        """Fail a persisted live turn that has no live lease.

        ``queued``, ``running`` and ``waiting_input`` are all rows
        ``_begin_turn_sync`` counts as active, so any of them left behind by a
        lost worker blocks the whole session, not just the card on screen.

        Mirrors :class:`TurnRecoveryService`'s terminal write (CAS on status
        with the fencing token, ``worker_lost`` failure code, error+done
        events) so whatever raced us wins cleanly and subscribed clients
        stop deterministically. Returns ``True`` when a zombie was reaped.
        """
        store, _runtime = self._resolve()
        try:
            turn = await store.get_turn(turn_id)
        except Exception:
            return False
        if turn is None or str(turn.get("status") or "") not in {
            "queued",
            "running",
            "waiting_input",
        }:
            return False
        # Shown to the learner when the chat reopens: calm, localized copy.
        from deeptutor.services.llm.turn_recovery import worker_lost_failure

        language = "en"
        with contextlib.suppress(Exception):
            session = await store.get_session(str(turn.get("session_id") or ""))
            language = str(((session or {}).get("preferences") or {}).get("language") or "en")
        failure = worker_lost_failure(language)
        error = failure["content"]
        metadata = failure["metadata"]
        retry_flags: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            # Tools or cards that already ran must not rerun on a silent regenerate.
            from deeptutor.services.llm.turn_recovery import auto_retry_flags_from_events

            retry_flags = auto_retry_flags_from_events(await store.get_turn_events(turn_id))
        metadata.update(retry_flags)
        reap_event: dict[str, Any] = {
            "type": "error",
            "source": "turn_recovery",
            "stage": "recovery",
            "content": error,
            "metadata": metadata,
            "session_id": turn.get("session_id", ""),
        }
        done_event: dict[str, Any] = {
            "type": "done",
            "source": "turn_recovery",
            "stage": "recovery",
            "content": "",
            "metadata": {
                "status": "failed",
                "error_code": "worker_lost",
                "retryable": True,
                **retry_flags,
            },
            "session_id": turn.get("session_id", ""),
        }
        try:
            transitioned = await store.transition_turn(
                turn_id,
                "failed",
                expected_status=str(turn["status"]),
                fencing_token=int(turn.get("fencing_token") or 0),
                error=error,
                failure_code="worker_lost",
                retryable=True,
            )
            if not transitioned:
                # A recovery pass or a late executor write beat us to it.
                return False
            await store.append_events(
                turn_id,
                [reap_event, done_event],
                fencing_token=int(turn.get("fencing_token") or 0),
            )
        except Exception:
            return False
        from deeptutor.services.session.recovered_answer import save_recovered_answer

        await save_recovered_answer(store, turn_id)
        for event in (reap_event, done_event):
            with contextlib.suppress(Exception):
                await self.coordinator.publish_event(turn_id, event)
        return True

    async def submit_user_input(
        self,
        turn_id: str,
        content: str,
        *,
        command_id: str | None = None,
    ) -> bool:
        store, _runtime = self._resolve()
        turn = await store.get_turn(turn_id)
        if (not turn or turn.get("status") not in self._ACTIVE_TURN_STATUSES
                or await self.coordinator.get_lease(turn_id) is None):
            return False
        await self.coordinator.submit_command(
            turn_id,
            "user_input",
            {"content": content},
            command_id=command_id,
        )
        return True

    async def list_sessions(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        store, _runtime = self._resolve()
        return await store.list_sessions(limit=limit, offset=offset)

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        store, _runtime = self._resolve()
        return await store.get_session_with_messages(session_id)

    async def rename_session(self, session_id: str, title: str) -> bool:
        store, _runtime = self._resolve()
        return await store.update_session_title(session_id, title)

    async def delete_session(self, session_id: str) -> bool:
        store, _runtime = self._resolve()
        active = await store.list_active_turns(session_id)
        for turn in active:
            await self.cancel_turn(str(turn["id"]))
        if active:
            return False
        return await store.delete_session(session_id)


__all__ = ["TurnApplicationService"]
