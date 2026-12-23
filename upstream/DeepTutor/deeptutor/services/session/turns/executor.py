"""Generated behavior slice of the unified turn runtime."""

from __future__ import annotations
from deeptutor.product_brand import PRODUCT_NAME

import asyncio
import base64
from collections.abc import Awaitable, Callable
import contextlib
from contextvars import Token
from dataclasses import asdict
from functools import wraps
import logging
from typing import TYPE_CHECKING, Any
import uuid

from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.services.session.artifact_attachments import (
    artifact_attachments,
    fill_preview_text,
)
from deeptutor.services.session.provider_response_state import (
    normalize_provider_response_state,
)
from deeptutor.services.session.workspace_preferences import (
    WORKSPACE_MODE_MASTERY,
    WORKSPACE_MODE_READING,
)
from deeptutor.services.workspace.activity import workspace_writer

from .._turn_runtime_shared import (
    _assemble_persisted_answer,
    _build_question_bank_context,
    _count_branch_user_turns,
    _extract_followup_question_context,
    _extract_memory_references,
    _extract_selection_tutor_context,
    _format_followup_question_context,
    _format_selection_tutor_context,
    _mastery_action_context,
    _mastery_path_id,
    _partner_group_references,
    _reading_action_context,
    _reading_material_id,
    _reading_material_revision,
    _reading_references,
    _reading_sections_context,
    _reading_viewport,
    _reading_viewport_image_attachments,
    _reading_workspace_id,
    _repair_chinese_emphasis_for_persistence,
    _request_snapshot_metadata,
    _resolve_selection_tutor_context,
    _resolve_turn_failure_metadata,
    _resolve_turn_outcome,
    _retracted_round_call_id,
    _should_capture_assistant_content,
    _stamp_content_offset,
    _TurnExecution,
    _workspace_mode,
)

if TYPE_CHECKING:
    from deeptutor.runtime.coordination import RuntimeCoordinator
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.session.protocol import SessionStoreProtocol

logger = logging.getLogger(__name__)

# These take passages from the sources of a turn, see agents/_shared/turn_sources.py.
_TAKES_PASSAGES = frozenset({"deep_question", "deep_research"})


def _is_reply_card(event: StreamEvent) -> bool:
    # This build sends interactive cards as tool results. The legacy
    # WAIT_FOR_INPUT event uses StreamBus.submit_input and a separate queue.
    if event.type != StreamEventType.TOOL_RESULT:
        return False
    metadata = event.metadata or {}
    details = metadata.get("tool_metadata")
    return (
        metadata.get("tool") in ("ask_user", "workspace_export")
        and isinstance(details, dict)
        and bool(details.get("ask_user"))
    )


def _restore_prior_images(attachments, prior_images, resolved_model) -> int:
    """Attach only replayable history. Return the number of unsent images."""
    if not prior_images:
        return 0
    capabilities = (resolved_model or {}).get("capabilities") or {}
    if not (capabilities.get("vision") is True or capabilities.get("vision_verified") is True):
        return len(prior_images)
    from deeptutor.core.context import Attachment

    attachments.extend(
        Attachment(**{key: value for key, value in record.items() if key != "embedded"})
        for record in prior_images
    )
    return 0


def _withhold_document_images(attachments, records, resolved_model) -> int:
    """Drop the pictures the application added when the model reads text only.

    The open reading page and an attached document bring their own pictures
    along (``embedded``). The learner did not choose them and cannot remove
    them, so they must not refuse a question that the text can answer. A
    picture the learner attached stays and is checked as before.
    """
    capabilities = (resolved_model or {}).get("capabilities") or {}
    if capabilities.get("vision") is True or capabilities.get("vision_verified") is True:
        return 0
    kept = [
        item for item, record in zip(attachments, records, strict=True)
        if not (record.get("embedded") and item.type == "image")
    ]
    withheld = len(attachments) - len(kept)
    attachments[:] = kept
    return withheld


def _learner_safe_terminal(event: StreamEvent, language: str, *, partial: bool) -> StreamEvent:
    """Replace a terminal error's raw text with calm, retryable copy.

    The orchestrator already does this for capability failures; this is the
    last gate before anything is shown or persisted, so a raw provider string
    from any other producer can never reach the learner.
    """
    if event.type != StreamEventType.ERROR or not (event.metadata or {}).get("turn_terminal"):
        return event
    from deeptutor.services.llm.turn_recovery import sanitize_terminal_error

    content, metadata, changed = sanitize_terminal_error(
        event.content, event.metadata, language, partial=partial
    )
    if changed:
        logger.warning(
            "Terminal error rewritten for the learner (code=%s): %s",
            metadata.get("error_code"),
            str(event.content or "")[:2000],
        )
        event.content = content
        event.metadata = metadata
    return event


class _ImageInputUnsupported(ValueError):
    """The selected model cannot take this turn's images."""


def _learner_failure(exc: BaseException, language: str, *, partial: bool) -> tuple[str, str]:
    """Calm text and failure code for an exception that escaped the engine."""
    from deeptutor.services.llm import turn_recovery as recovery

    if isinstance(exc, _ImageInputUnsupported):
        return recovery.learner_message("image_unsupported", language), recovery.IMAGE_UNSUPPORTED_CODE
    cause = recovery.cause_of(exc)
    if cause:
        return recovery.cause_message(cause, language), cause
    kind = recovery.classify_failure(exc)
    code = str(getattr(exc, "error_code", "") or "") or recovery.failure_code_for(kind)
    return recovery.learner_message(kind, language, partial=partial), code


def _terminal_metadata(status: str, failure_code: str, retryable: bool) -> dict[str, Any]:
    """Terminal ERROR/DONE metadata with an explicit cause and retry flag."""
    from deeptutor.services.llm import turn_recovery as recovery

    metadata: dict[str, Any] = {"status": status, "error_code": failure_code, "retryable": retryable}
    if status == "failed":
        cause = recovery.normalize_cause(failure_code)
        if cause:
            metadata["cause_code"] = cause
        metadata["retryable"] = recovery.terminal_retryable(failure_code, cause)
    return metadata


def _terminal_retry_flags(
    assistant_events: list[dict[str, Any]], *, partial: bool = False, code: str = ""
) -> dict[str, Any]:
    """``auto_retry``/``side_effects`` for a failed turn (empty when a regenerate is safe).

    An explicit flag on the turn's terminal error wins; otherwise an action in
    the turn's events (tool call/result, posted question) or answer text the
    learner already reads means a client must not regenerate by itself.
    """
    try:
        from deeptutor.services.llm import turn_recovery as recovery

        for event in reversed(assistant_events):
            metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
            if event.get("type") == StreamEventType.ERROR.value and metadata.get("turn_terminal"):
                if "auto_retry" in metadata:
                    return {
                        key: metadata[key]
                        for key in recovery.TERMINAL_RETRY_KEYS
                        if key in metadata
                    }
                code = code or str(metadata.get("error_code") or "")
                break
        flags = recovery.auto_retry_flags_from_events(assistant_events, code=code)
        if not flags and partial:
            flags = recovery.auto_retry_flags(side_effects=False, visible_output=True)
        return flags
    except Exception:
        # Never let flag bookkeeping stop a terminal write. Without proof that
        # a regenerate is safe, say it is not.
        logger.debug("Cannot derive retry flags", exc_info=True)
        return {"auto_retry": False, "side_effects": True}


def _sent_attachments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """What the learner attached, as records of this turn.

    A regenerated or edited question names files that are already stored: by URL,
    without their bytes and sometimes without their id. The stored id keeps such a
    file the same file.
    """
    from deeptutor.services.storage import parse_attachment_url

    records = []
    for item in payload.get("attachments", []) or []:
        stored = parse_attachment_url(item.get("url") or "")
        records.append(
            {
                "type": item.get("type") or "file",
                "url": item.get("url") or "",
                "base64": item.get("base64") or "",
                "filename": item.get("filename") or "",
                "mime_type": item.get("mime_type") or "",
                "id": item.get("id") or (stored[1] if stored else uuid.uuid4().hex[:12]),
            }
        )
    return records


async def _host_attachments(store, session_id: str, records: list[dict[str, Any]]) -> None:
    """Give every record that has bytes but no address a URL in the attachment store.

    A file that cannot be stored does not end the turn: it is still read from memory.
    """
    for record in records:
        if record.get("url") or not record.get("base64"):
            continue
        try:
            data = base64.b64decode(record["base64"], validate=False)
        except Exception as exc:
            logger.warning("skipping attachment %r: invalid base64 (%s)", record.get("filename"), exc)
            continue
        try:
            record["url"] = await store.put(
                session_id=session_id,
                attachment_id=record.get("id") or uuid.uuid4().hex[:12],
                filename=record.get("filename", "")
                or ("image" if record.get("type") == "image" else "file"),
                data=data,
                mime_type=record.get("mime_type", "") or "",
            )
        except Exception as exc:
            logger.warning("attachment store rejected %r: %s", record.get("filename"), exc)


async def _read_attachments(
    store, session_id: str, sent: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Store what the learner attached and read its documents.

    A document that is already stored is read from there again, so a regenerated or
    edited question reaches the model with the same files as the first time. The
    pictures that an earlier reading took out of it are taken out again.
    """
    from deeptutor.services.session.attachment_reading import mark_unread
    from deeptutor.services.storage import read_attachment
    from deeptutor.utils.document_extractor import (
        embedded_image_source,
        extract_documents_from_records,
        is_document_extension,
    )

    await _host_attachments(store, session_id, sent)
    records, read_again = [], set()
    for record in sent:
        if record["base64"] or not is_document_extension(record["filename"]):
            records.append(record)
            continue
        data = await asyncio.to_thread(read_attachment, record["url"])
        if data is None:
            records.append(record)
            continue
        read_again.add(record["id"])
        records.append({**record, "base64": base64.b64encode(data).decode("ascii")})
    records = [
        record
        for record in records
        if embedded_image_source(record["id"]) not in read_again
    ]
    # A large PDF takes seconds, so it is read in a worker thread: every other
    # conversation shares this event loop.
    texts, records = await asyncio.to_thread(extract_documents_from_records, records)
    await _host_attachments(store, session_id, records)
    mark_unread(session_id, records)
    return texts, records


def _saved_attachments(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The copy for the message row. The bytes are in the attachment store."""
    return [{**record, "base64": ""} for record in records]


async def _insert_turn_message(store, persisted_ids, **row):
    """Keep the committed id even when Stop races a worker-thread insert."""
    async def insert():
        message_id = await store.add_message(**row)
        persisted_ids[f"{row['role']}_message_id"] = message_id
        return message_id

    pending = asyncio.create_task(insert())
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        # SQLite can still commit after its coroutine is cancelled. Join
        # that exact write before deciding whether to save a partial answer.
        with contextlib.suppress(Exception):
            await pending
        raise


def _keeps_store_open(function):
    """A turn makes dozens of small writes; the store need not start over for each."""

    @wraps(function)
    async def run(self, *args):
        async with getattr(self.store, "kept_open", contextlib.nullcontext)():
            return await function(self, *args)

    return run


class TurnExecutor:
    if TYPE_CHECKING:
        store: SessionStoreProtocol
        coordinator: RuntimeCoordinator | None
        turn_engine: Any
        _lock: asyncio.Lock
        _executions: dict[str, _TurnExecution]
        _reply_queues: dict[str, asyncio.Queue[dict[str, Any] | None]]

        def _create_context_builder(self) -> Any: ...

        async def _publish_live_event(
            self,
            execution: _TurnExecution,
            event: StreamEvent,
        ) -> dict[str, Any]: ...

        async def _typed_card_answer(
            self, *, path_id: str, session_id: str, message: str
        ) -> dict[str, str]: ...

        async def _check_typed_drill(self, *, path_id: str, message: str) -> dict[str, Any]: ...

        async def _grade_submitted_card_answer(
            self,
            execution: _TurnExecution,
            *,
            path_id: str,
            answer: dict[str, Any],
        ) -> dict[str, Any] | None: ...

        async def _skip_card_question(
            self,
            execution: _TurnExecution,
            *,
            path_id: str,
            skip: dict[str, Any],
            message: str = "",
        ) -> dict[str, Any] | None: ...

        def _begin_topic_materials(
            self, path_id: str, *, designing: bool
        ) -> asyncio.Task[tuple[str, dict[str, str]]]: ...

        async def _finish_topic_materials(
            self,
            execution: _TurnExecution,
            reading: asyncio.Task[tuple[str, dict[str, str]]],
        ) -> tuple[str, dict[str, str]]: ...

        async def _publish_mastery_path_change(
            self,
            execution: _TurnExecution,
            *,
            capability_name: str,
            started_on: str,
            ended_on: str,
            mastery_mode: bool = False,
        ) -> None: ...

        async def _publish_mastery_mode_change(
            self,
            execution: _TurnExecution,
            *,
            started_in: str,
            ended_in: str,
        ) -> None: ...

        async def _flush_buffered_events(self, execution: _TurnExecution) -> None: ...

        async def _transition_execution(
            self,
            execution: _TurnExecution,
            status: str,
            error: str = "",
            *,
            failure_code: str = "",
            retryable: bool = False,
        ) -> bool: ...

        async def _follow_up_answer(
            self,
            execution: _TurnExecution,
            done: StreamEvent,
            *,
            language: str,
            name_session: bool,
            read: Callable[[], Awaitable[str | None]] | None,
        ) -> None: ...

    async def _answer_rows(
        self, execution: _TurnExecution, persisted_ids: dict[str, int | str]
    ) -> dict[str, int | str]:
        """The rows DONE may name, once the end of the turn has settled them.

        A turn that was to replace an answer and did not gives that answer back
        (``kept_answer_id``), and its own row goes when it held nothing.
        """
        replaced = execution.replaced_answer_id
        if replaced is None:
            return persisted_ids
        own = persisted_ids.get("assistant_message_id")
        try:
            left = await self.store.existing_message_ids(
                [row for row in (replaced, own) if row is not None]
            )
        except Exception:
            logger.warning("Cannot read the answers of turn %s", execution.turn_id, exc_info=True)
            return persisted_ids
        rows = {
            name: row for name, row in persisted_ids.items()
            if name != "assistant_message_id" or row in left
        }
        return {**rows, "kept_answer_id": replaced} if replaced in left else rows

    async def _finish_interrupted_turn(
        self,
        execution: _TurnExecution,
        *,
        status: str,
        error: str,
        failure_code: str,
        retryable: bool,
        persisted_ids: dict[str, int | str],
        usage_summary: dict[str, Any] | None = None,
        retry_flags: dict[str, Any] | None = None,
    ) -> None:
        """Commit the outcome even if the event stream or journal is unavailable."""
        if execution.lease_lost:
            return
        with contextlib.suppress(Exception):
            await self._flush_buffered_events(execution)
        transitioned = False
        write_failed: Exception | None = None
        for delay in (0.0, 0.2, 0.5, 1.0):
            # A busy store must not leave the turn "running": that would
            # block every later message in this conversation.
            if delay:
                await asyncio.sleep(delay)
            try:
                transitioned = await self._transition_execution(
                    execution, status, error, failure_code=failure_code, retryable=retryable
                )
            except Exception as exc:
                write_failed = exc
                logger.warning(
                    "Terminal write for turn %s failed; retrying", execution.turn_id, exc_info=True
                )
                continue
            write_failed = None
            break
        if write_failed:
            logger.error("Turn %s could not be marked %s after retries", execution.turn_id, status)
            await self._tell_disk_full(execution, write_failed)
        if not transitioned:
            # Another owner or a previously committed answer won the race.
            # Do not contradict it with a second terminal stream.
            return
        metadata = _terminal_metadata(status, failure_code, retryable)
        if status == "failed" and retry_flags:
            metadata.update(retry_flags)
        error_event = StreamEvent(
            type=StreamEventType.ERROR,
            source=execution.capability,
            content=error,
            metadata={"turn_terminal": True, **metadata},
        )
        done_event = StreamEvent(
            type=StreamEventType.DONE,
            source=execution.capability,
            metadata={**metadata, **await self._answer_rows(execution, persisted_ids)},
        )
        if usage_summary:
            done_event.metadata["usage_summary"] = usage_summary
        for event in (error_event, done_event):
            try:
                await self._publish_live_event(execution, event)
            except Exception:
                if event is error_event:
                    done_event.metadata["error"] = error
                logger.warning(
                    "Cannot deliver %s for turn %s", event.type, execution.turn_id, exc_info=True
                )
        # DONE normally flushes the entire prefix. Retry a transient journal
        # failure, or persist ERROR if the coordinator could not publish DONE.
        with contextlib.suppress(Exception):
            await self._flush_buffered_events(execution)

    async def _tell_disk_full(self, execution: _TurnExecution, failure: Exception) -> None:
        """Nothing can be saved, so no stored event ends this turn: the page would wait until
        there is room. Leader recovery writes the outcome then."""
        from deeptutor.services.llm import turn_recovery as recovery

        if not recovery.is_disk_full(failure):
            return
        language = execution.payload.get("language", "en")
        event = StreamEvent(
            type=StreamEventType.ERROR,
            source=execution.capability,
            content=recovery.cause_message(recovery.DISK_FULL, language),
            metadata={"turn_terminal": True, **_terminal_metadata("failed", recovery.DISK_FULL, True)},
        )
        with contextlib.suppress(Exception):
            await self._publish_live_event(execution, event)

    @workspace_writer
    @_keeps_store_open
    async def _run_turn(self, execution: _TurnExecution) -> None:
        payload = execution.payload
        session_id = execution.session_id
        capability_name = execution.capability
        workspace_mode = _workspace_mode(payload.get("workspace_mode"), capability=capability_name)
        mastery_lease_managed = bool(payload.get("mastery_path_lease_managed"))
        turn_id = execution.turn_id
        attachments = []
        attachment_records = []
        sent_attachments = _sent_attachments(payload)
        assistant_events: list[dict[str, Any]] = []
        assistant_content = ""
        persisted_ids: dict[str, int | str] = {}
        if payload.get("regenerate") and payload.get("regenerated_from_message_id") is not None:
            persisted_ids["user_message_id"] = payload["regenerated_from_message_id"]

        provider_response_state: dict[str, Any] | None = None
        context: UnifiedContext | None = None
        pending_done_event: StreamEvent | None = None
        branch_parent_explicit = False
        branch_parent_id: int | None = None

        def _assistant_parent() -> dict[str, Any]:
            # Both new turns and regenerations carry the saved question id.
            # A partial answer must follow that question even when another
            # branch was written more recently. Keep opaque ids intact.
            if "user_message_id" in persisted_ids:
                return {"parent_message_id": persisted_ids["user_message_id"]}
            if branch_parent_explicit:
                return {"parent_message_id": branch_parent_id}
            return {}

        async def _save_question_if_missing() -> None:
            """Keep the learner's question when the turn ends before saving it.

            Every terminal message says "your question is saved"; a failure or
            Stop while files are read or the context is assembled happens
            before the normal insert, so save the question here, with what the
            learner attached but without its derived context.
            """
            if (
                not bool(payload.get("persist_user_message", True))
                or payload.get("regenerate")
                or "user_message_id" in persisted_ids
            ):
                return
            content = str(payload.get("content", "") or "")
            records = attachment_records
            if sent_attachments and not records:
                from deeptutor.services.storage import get_attachment_store

                # The turn ended before it had read the files. They are read
                # now, or later questions would be told that they have no text.
                _, records = await _read_attachments(
                    get_attachment_store(), session_id, sent_attachments
                )
            saved_attachments = _saved_attachments(records)
            metadata: dict[str, Any] = {}
            try:
                metadata.update(
                    _request_snapshot_metadata(
                        payload=payload,
                        content=content,
                        capability=capability_name,
                        config=dict(payload.get("config", {}) or {}),
                        attachments=saved_attachments,
                        notebook_references=payload.get("notebook_references", []) or [],
                        history_references=payload.get("history_references", []) or [],
                        partner_group_references=_partner_group_references(
                            payload.get("partner_group_references")
                        ),
                        question_notebook_references=payload.get("question_notebook_references", [])
                        or [],
                        book_references=payload.get("book_references", []) or [],
                        reading_references=_reading_references(payload.get("reading_references")),
                        persona=str(payload.get("persona") or ""),
                        memory_references=_extract_memory_references(payload),
                        llm_selection=payload.get("llm_selection"),
                    )
                )
            except Exception:
                logger.debug("Request snapshot unavailable for turn %s", turn_id, exc_info=True)
            metadata["turn_id"] = turn_id
            parent_kwargs: dict[str, Any] = (
                {"parent_message_id": branch_parent_id} if branch_parent_explicit else {}
            )
            await _insert_turn_message(
                self.store,
                persisted_ids,
                session_id=session_id,
                role="user",
                content=content,
                capability=capability_name,
                attachments=saved_attachments,
                metadata=metadata,
                **parent_kwargs,
            )

        def _reported_usage() -> dict[str, Any] | None:
            if context is None:
                return None
            usage = (
                ((pending_done_event.metadata or {}).get("usage_summary") if pending_done_event else None)
                or context.metadata.get("usage_summary")
                or getattr(context.runtime, "usage_summary", None)
            )
            return dict(usage) if isinstance(usage, dict) and usage else None

        # Per-round content segments + retracted call_ids: every chat-loop
        # round's text is captured live and kept, commentary written before a
        # tool call included. Only a round a capability retracted is dropped
        # from the persisted answer (mirrors the frontend bubble).
        content_segments: list[tuple[str | None, str]] = []
        retracted_call_ids: set[str] = set()

        def _persisted_answer() -> str:
            # clean_thinking_tags is a second line of defence: providers that
            # inline <think> in the content channel are split at streaming
            # time by the agent loop, but anything that slips through must
            # never be persisted as the user-facing answer.
            return _assemble_persisted_answer(content_segments, retracted_call_ids)

        # Files the model generated this turn (exec artifacts),
        # persisted as assistant-message attachments so the UI shows openable
        # cards. Deduped by URL across the turn's SOURCES events.
        generated_attachments: list[dict[str, Any]] = []
        seen_artifact_urls: set[str] = set()
        terminal_committed = False
        resolved_model: dict[str, Any] | None = None
        llm_scope_token: Token[LLMConfig | None] | None = None
        reset_active_llm_selection: Callable[[Token[LLMConfig | None] | None], None] | None = None
        # Keep a slot while the runner is alive. Each distinct pause gets a
        # new queue so a delivery already in flight cannot reach the next card.
        reply_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=1)
        self._reply_queues[turn_id] = reply_queue
        pause_lock = asyncio.Lock()
        parked_version: int | None = None

        async def _park_for_reply() -> int:
            # The consumer publishing the card can race the agent's waiter.
            # Commit one pause before the client gets an actionable card.
            nonlocal parked_version, reply_queue
            async with pause_lock:
                if parked_version is not None:
                    return parked_version
                # Another connection can observe the commit before this
                # coroutine resumes. Arm delivery first and never re-open it.
                if self._reply_queues.get(turn_id) is not reply_queue:
                    raise asyncio.CancelledError
                reply_queue = asyncio.Queue(maxsize=1)
                self._reply_queues[turn_id] = reply_queue
                execution.awaiting_user_reply = True
                try:
                    parked = await self.store.transition_turn(
                        execution.turn_id,
                        "waiting_input",
                        expected_status="running",
                        fencing_token=(
                            execution.lease.fencing_token if execution.lease is not None else None
                        ),
                    )
                    waiting = await self.store.get_turn(turn_id) if parked else None
                    if not waiting or waiting.get("status") != "waiting_input":
                        execution.lease_lost = self.coordinator is not None
                        raise asyncio.CancelledError
                    # Both the waiter and the rendered card use this exact
                    # committed pause, including on WebSocket replay.
                    parked_version = waiting["state_version"]
                    return parked_version
                finally:
                    if parked_version is None:
                        execution.awaiting_user_reply = False

        async def _wait_for_user_reply() -> dict[str, Any] | None:
            nonlocal parked_version
            # Another Harness view can settle this card while the database
            # is still committing its pause. Join that write before undoing it.
            parking = asyncio.create_task(_park_for_reply())
            try:
                await asyncio.shield(parking)
                return await reply_queue.get()
            finally:
                if not parking.done():
                    await asyncio.gather(parking, return_exceptions=True)
                execution.awaiting_user_reply = False
                parked_version = None
                # Discard a reply accepted just before an external settlement.
                if not reply_queue.empty():
                    reply_queue.get_nowait()
                # Restore the active execution state before the loop resumes or
                # the outer cancellation handler performs its terminal CAS.
                # A stale fencing token is rejected by the repository.
                with contextlib.suppress(Exception):
                    await asyncio.shield(
                        self.store.transition_turn(
                            execution.turn_id,
                            "running",
                            expected_status="waiting_input",
                            fencing_token=(
                                execution.lease.fencing_token
                                if execution.lease is not None
                                else None
                            ),
                        )
                    )

        # What this conversation narrowed its reach to. Entered before the turn
        # body so prompt building, the deferred tool view and ``read_skill``
        # all resolve against the same selection; ContextVars are task-local,
        # so a concurrent turn in another conversation is unaffected.
        from deeptutor.services.workspace.resources import turn_resource_selection

        resource_scope = contextlib.ExitStack()
        resource_scope.enter_context(
            turn_resource_selection(
                skills=list(payload.get("skills") or []),
                mcp=list(payload.get("mcp") or []),
            )
        )
        try:
            # A queued turn may start after a learner's material grant changes.
            # Recheck before prompt construction and reading-tool execution.
            material_id = _reading_material_id(payload.get("reading_material_id"))
            if material_id:
                from deeptutor.multi_user.learning_access import assert_learning_material

                assert_learning_material(material_id)
            from deeptutor.agents.notebook import NotebookAnalysisAgent
            from deeptutor.book.context import (
                BookContextResult,
                build_book_context,
                normalize_book_references,
            )
            from deeptutor.core.context import Attachment, TurnRuntimeContext, UnifiedContext
            from deeptutor.services.learning_journal import get_learning_journal_store
            from deeptutor.services.memory import get_memory_store
            from deeptutor.services.model_selection.runtime import (
                reset_llm_selection as reset_active_llm_selection,
            )
            from deeptutor.services.notebook import get_notebook_manager
            from deeptutor.services.workspace import get_content_workspace_service

            request_config = dict(payload.get("config", {}) or {})
            followup_question_context = _extract_followup_question_context(
                {"followup_question_context": payload.get("followup_question_context")}
            )
            selection_tutor_context = _extract_selection_tutor_context(
                {"selection_tutor_context": payload.get("selection_tutor_context")}
            )
            if selection_tutor_context:
                selection_tutor_context = await _resolve_selection_tutor_context(
                    self.store,
                    selection_tutor_context,
                )
            persist_user_message = bool(payload.get("persist_user_message", True))
            is_regenerate = bool(payload.get("regenerate", False))
            raw_user_content = str(payload.get("content", "") or "")
            # Edit-branching tip: when the FE includes ``parent_message_id``
            # (even as ``null``), the new user message attaches at that
            # exact parent — creating a sibling of any existing children
            # and forcing LLM context to come from that parent's ancestor
            # chain only. When the key is absent (legacy callers), the
            # store auto-appends to the latest message in the session.
            branch_parent_explicit = "parent_message_id" in payload
            branch_parent_raw = payload.get("parent_message_id")
            if branch_parent_explicit:
                try:
                    branch_parent_id = (
                        int(branch_parent_raw) if branch_parent_raw is not None else None
                    )
                except (TypeError, ValueError):
                    branch_parent_id = None
                    branch_parent_explicit = False
            else:
                branch_parent_id = None
            # DeepSteam: never read sibling branches into a prompt, image list
            # or attachment inventory. Keep the storage parent separate because
            # a regenerate answers the existing user row, not its predecessor.
            history_leaf, history_branch = branch_parent_id, None
            resolve_history = getattr(self.store, "resolve_turn_history", None)
            if callable(resolve_history):
                history_leaf, history_branch = await resolve_history(
                    session_id, parent=branch_parent_id, pinned=branch_parent_explicit,
                    regenerate_from=payload.get("regenerated_from_message_id") if is_regenerate else None,
                )
            notebook_references = payload.get("notebook_references", []) or []
            history_references = payload.get("history_references", []) or []
            partner_group_references = _partner_group_references(
                payload.get("partner_group_references")
            )
            question_notebook_references = payload.get("question_notebook_references", []) or []
            book_references = [
                ref.model_dump() for ref in normalize_book_references(payload.get("book_references"))
            ]
            book_context_result = BookContextResult()
            reading_references = _reading_references(payload.get("reading_references"))
            memory_references = _extract_memory_references(payload)
            notebook_context = ""
            history_context = ""
            question_bank_context = ""
            book_context = ""

            from deeptutor.services.storage import get_attachment_store

            attachment_store = get_attachment_store()
            materialize_session = getattr(attachment_store, "materialize_session", None)
            if callable(materialize_session):
                try:
                    await materialize_session(session_id)
                except OSError as exc:
                    logger.warning("could not move previous attachments into workspace: %s", exc)

            is_chat_capability = (capability_name or "") in {"", "chat"}
            takes_passages = capability_name in _TAKES_PASSAGES
            # They open a long file to its end; the others get what the message has room for.
            opens_sources = is_chat_capability or takes_passages

            # The files are stored first, so that the preview drawer can fetch
            # them later. Keep the built-in extractor as a graceful fallback, then
            # replace every PDF's result with the configured parser output. Running
            # the configured parser regardless of a native text layer is what lets
            # OCR/layout engines see scanned pages and figures.
            document_texts, attachment_records = await _read_attachments(
                attachment_store, session_id, sent_attachments
            )
            pdf_records = [
                record
                for record in attachment_records
                if str(record.get("filename") or "").lower().endswith(".pdf")
            ]
            file_names = {record["id"]: record["filename"] for record in attachment_records}
            from deeptutor.services.session.attachment_parsing import (
                parse_chat_pdf_attachments,
                reading_state,
            )
            from deeptutor.services.session.attachment_reading import (
                read_chosen_pages,
                rest_is_readable,
            )

            loop = asyncio.get_running_loop()

            def _attachment_progress(attachment_id, phase, message, read=None, name="") -> None:
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(
                        self._publish_live_event(
                            execution,
                            StreamEvent(
                                type=StreamEventType.PROGRESS,
                                source="attachment_parsing",
                                stage=phase,
                                content=message,
                                metadata={
                                    "attachment_id": attachment_id,
                                    "filename": name or file_names.get(attachment_id, ""),
                                    "phase": phase,
                                    **({"progress": asdict(read)} if read else {}),
                                },
                            ),
                        )
                    )
                )

            for record in pdf_records:
                _attachment_progress(
                    str(record.get("id") or ""),
                    "received",
                    f"PDF uploaded to {PRODUCT_NAME}",
                )

            attachment_records, document_texts = await parse_chat_pdf_attachments(
                attachment_records,
                attachment_store=attachment_store,
                session_id=session_id,
                document_texts=document_texts,
                on_progress=_attachment_progress,
                request=str(payload.get("content") or ""),
                first_pages_do=not takes_passages,
            )
            for record in attachment_records:
                reads_on = opens_sources and rest_is_readable(session_id, record)
                if state := reading_state(record, reads_on=reads_on):
                    _attachment_progress(record["id"], *state)
            if reading_references:
                await read_chosen_pages(
                    reading_references,
                    session_id=session_id,
                    first_pages_do=not takes_passages,
                    on_progress=_attachment_progress,
                )

            # Immersive reading: the page the user is currently looking at
            # rides along as image attachments, so a vision model sees what
            # the question is about. A drawn page (vector diagram — common in
            # slide-exported PDFs) leads with a full-page render, since its
            # figures only exist as vectors and the embedded rasters alone
            # would be meaningless fragments; the page's embedded figures
            # follow. Total stays within READING_VIEWPORT_MAX_IMAGES (the
            # render takes one slot). Keyed on the resolved workspace mode —
            # the web composer sends capability "chat" with workspace_mode
            # "immersive_reading", and the mode resolver falls back to the
            # capability name for direct callers, so both shapes land here.
            if workspace_mode == "immersive_reading":
                # A regenerated question brings the pictures of its page along.
                attached_ids = {record["id"] for record in attachment_records}
                attachment_records.extend(
                    record
                    for record in _reading_viewport_image_attachments(
                        _reading_material_id(payload.get("reading_material_id")),
                        _reading_viewport(payload.get("reading_viewport")),
                    )
                    if record["id"] not in attached_ids
                )

            # Pictures of the open page arrive with base64 and no URL — host
            # them too so message previews survive the base64 pruning below.
            await _host_attachments(attachment_store, session_id, attachment_records)

            attachments = [
                Attachment(
                    type=r.get("type", "file"),
                    url=r.get("url", ""),
                    base64=r.get("base64", ""),
                    filename=r.get("filename", ""),
                    mime_type=r.get("mime_type", ""),
                    id=r.get("id", ""),
                    extracted_text=r.get("extracted_text", ""),
                )
                for r in attachment_records
            ]
            # DB persistence copy: drop base64 unconditionally now that the
            # original bytes live in the attachment store. Image attachments
            # used to keep base64 here (which bloated message rows); the URL
            # is now the stable source for previews.
            persisted_attachment_records = _saved_attachments(attachment_records)

            # Images attached in earlier turns of this conversation stay
            # readable (#1438): re-attach them (URL-only; the multimodal layer
            # resolves the bytes from the attachment store at request time) so
            # a vision model keeps seeing an image the learner attached before.
            # Text attachments are not repeated here — the source inventory's
            # historical walk already serves them. Selection tutoring is
            # deliberately isolated from conversation context.
            # Keep stored transcripts intact while ensuring an in-chat course
            # change cannot reattach the old topic's images, files or summary.
            history_store = self.store
            if workspace_mode == WORKSPACE_MODE_MASTERY:
                from integration.mastery_history import topic_history

                history_store = await topic_history(
                    self.store, session_id, history_leaf, _mastery_path_id(payload.get("mastery_path_id"))
                )
            prior_images = []
            if not selection_tutor_context:
                from deeptutor.services.session.source_inventory import (
                    collect_prior_image_attachments,
                )

                prior_images = await collect_prior_image_attachments(
                    history_store,
                    session_id=session_id,
                    leaf_message_id=history_leaf,
                    exclude_urls={
                        str(r.get("url") or "") for r in attachment_records if r.get("url")
                    },
                )

            sidebar_system_context = ""
            if selection_tutor_context:
                sidebar_system_context = _format_selection_tutor_context(
                    selection_tutor_context,
                    language=str(payload.get("language", "en") or "en"),
                )

            # Quiz follow-up context is part of the child session's durable
            # history and is inserted exactly once. Selection tutoring is
            # intentionally different: its source passage remains a per-turn
            # sidebar context and must not be copied into chat history.
            if followup_question_context:
                existing_messages = await self.store.get_messages_for_context(
                    session_id, leaf_message_id=history_leaf
                )
                if not existing_messages:
                    await self.store.add_message(
                        session_id=session_id,
                        role="system",
                        content=_format_followup_question_context(
                            followup_question_context,
                            language=str(payload.get("language", "en") or "en"),
                        ),
                        capability=capability_name or "chat",
                    )

            from deeptutor.services.model_selection.runtime import resolve_model_selection, resolved_model_snapshot
            from deeptutor.services.llm.config import set_scoped_llm_config
            frozen_config = getattr(execution, "frozen_llm_config", None)
            if frozen_config is not None:
                llm_config = frozen_config
                llm_scope_token = set_scoped_llm_config(llm_config)
            else:
                llm_config, concrete_selection, current_model = resolve_model_selection(
                    payload.get("_resolved_llm_selection") or payload.get("llm_selection"))
                saved_model = payload.get("_resolved_model") or {}
                if any(saved_model.get(key) != current_model.get(key) for key in
                       ("provider", "model", "reasoning_effort", "configuration_revision") if key in saved_model):
                    raise RuntimeError("The task's saved model configuration has changed. Select a model and restart the task.")
                llm_scope_token = set_scoped_llm_config(llm_config)
            resolved_model = payload.get("_resolved_model") or resolved_model_snapshot(llm_config, payload.get("llm_selection"))
            withheld_images = _withhold_document_images(attachments, attachment_records, resolved_model)
            if any(getattr(item, 'type', None) == 'image' for item in attachments):
                from integration.model_image_verification import require_verified_image_config
                try:
                    require_verified_image_config(llm_config, payload.get('language', 'en'))
                except ValueError as exc:
                    raise _ImageInputUnsupported(str(exc)) from exc
            # A model change must not make a text-only follow-up impossible
            # solely because an earlier message had an image. Preserve the
            # original records, and always validate newly selected images.
            skipped_images = _restore_prior_images(attachments, prior_images, resolved_model)
            # A picture that the engine does not take would end the turn, and every
            # later one of the conversation. The bytes in the store stay as sent.
            from integration.turn_images import readable_pictures

            attachments, unread_pictures, picture_notes = await asyncio.to_thread(
                readable_pictures, attachments
            )
            sent_ids = {item["id"] for item in attachment_records if not item.get("embedded")}
            for item, reason in unread_pictures:
                if item.id in sent_ids:
                    _attachment_progress(item.id, "failed", reason)
            # Only pictures the learner sent themselves are worth a notice.
            if skipped_images and any(not record.get("embedded") for record in prior_images):
                notice = (
                    "当前模型仅接收文本。本轮未重新发送历史图片，原图仍保留在会话中。"
                    if str(payload.get("language") or "").lower().startswith("zh")
                    else "Earlier images remain in this chat but were not sent to this text-only model."
                )
                await self._publish_live_event(execution, StreamEvent(
                    type=StreamEventType.PROGRESS, source="model", content=notice,
                    metadata={"prior_images_skipped": skipped_images},
                ))
            # In the reader most page pictures repeat the text of the page, so the
            # learner is told only about the documents they attached themselves.
            withheld_document_images = 0 if workspace_mode == "immersive_reading" else withheld_images
            if withheld_document_images:
                notice = (
                    "当前模型只能读文字。文件里的图片没有发给它，回答只依据文件中的文字。"
                    if str(payload.get("language") or "").lower().startswith("zh")
                    else "This model reads text only. The pictures in your files were not sent to it, so the answer uses the text alone."
                )
                await self._publish_live_event(execution, StreamEvent(
                    type=StreamEventType.PROGRESS, source="model", content=notice,
                    metadata={"document_images_withheld": withheld_document_images},
                ))
            await self._publish_live_event(execution, StreamEvent(
                type=StreamEventType.PROGRESS, source="model", content="",
                metadata={"resolved_model": resolved_model}))
            builder = self._create_context_builder()
            if history_store is not self.store:
                builder.store = history_store

            async def _emit_context_event(event: StreamEvent) -> None:
                if event.source in {"context", "context_builder"}:
                    # The summary itself is not for the learner. That the earlier
                    # conversation is being condensed is: it takes a while.
                    if event.type not in {StreamEventType.STAGE_START, StreamEventType.STAGE_END}:
                        return
                    running = event.type == StreamEventType.STAGE_START
                    event = StreamEvent(
                        type=StreamEventType.PROGRESS, source="model",
                        metadata={"trace_kind": "context_condensing",
                                  "call_state": "running" if running else "complete"},
                    )
                await self._publish_live_event(execution, event)

            # What decides in which of its sessions the model answers.
            answered_as = {
                "mastery_path_id": _mastery_path_id(payload.get("mastery_path_id")),
                "mastery_mode": workspace_mode == WORKSPACE_MODE_MASTERY,
                "reading_material_id": _reading_material_id(payload.get("reading_material_id")),
                "immersive_reading_mode": workspace_mode == WORKSPACE_MODE_READING,
            }
            from integration.harness_turn import ask_what_the_model_remembers

            history_result = await builder.build(
                session_id=session_id,
                llm_config=llm_config,
                language=payload.get("language", "en"),
                on_event=_emit_context_event,
                leaf_message_id=history_leaf,
                remembered=ask_what_the_model_remembers(
                    session_id,
                    payload.get("capability"),
                    payload.get("_content_workspace_id"),
                    {**(history_branch or {}), "turn": turn_id},
                    answered_as,
                ),
            )
            memory_store = get_memory_store()
            memory_context = memory_store.read_l3_concat() if memory_references else ""

            # One snapshot per turn; selected-text tutoring stays independent
            # of an unrelated mission from earlier conversations (#1407).
            learning_journal_context = ""
            if not selection_tutor_context:
                try:
                    learning_journal_context = get_learning_journal_store().injection_markdown()
                except (OSError, ValueError):
                    logger.exception("Unable to read the learning journal; preserving its file")

            # Persona: at most one behaviour preset per turn, eagerly
            # injected (a persona must shape the voice from the first
            # token). Resolution: the user's own workspace first, then
            # admin-authored presets for every role (personas carry no
            # privileged workflow, so no grant gate applies).
            from deeptutor.multi_user.context import get_current_user
            from deeptutor.services.persona import (
                get_persona_service,
                load_visible_for_context,
            )

            current_user = get_current_user()
            learner_profile_prompt = ""
            if not current_user.is_admin:
                from deeptutor.multi_user.identity import get_user_by_id
                from deeptutor.multi_user.learner_profile import prompt_block

                account = get_user_by_id(current_user.id)
                if account and str(account[1].get("preset") or "standard") == "learner":
                    learner_profile_prompt = prompt_block(account[1].get("learner_profile"))
            requested_persona = str(payload.get("persona") or "").strip()
            persona_context = (
                load_visible_for_context(
                    requested_persona,
                    workspace=get_persona_service(),
                )
                if requested_persona
                else ""
            )
            active_persona = requested_persona if persona_context else ""

            from deeptutor.services.skill.runtime import skill_manifest

            # Asks the Host whether there is a shell: a busy Host must not hold up the rest.
            skills_manifest = await asyncio.to_thread(skill_manifest)

            # Chat capability uses the lightweight manifest + read_source
            # affordance (no upstream LLM call, no wholesale-dump into the
            # user message). DeepSteam: a quiz and a report take passages from
            # the same inventory (ADR 0089). All other capabilities keep the
            # legacy concat path because their internal pipelines consume the
            # named blocks (``[Notebook Context]`` etc.) directly.
            source_manifest_text = ""
            source_index: dict[str, str] = {}
            source_names: dict[str, str] = {}
            source_rows: list[dict[str, Any]] = []

            if opens_sources:
                from deeptutor.services.session.source_inventory import (
                    build_inventory,
                    render_manifest,
                    source_entries,
                )

                resolved_notebook_records = (
                    get_notebook_manager().get_records_by_references(notebook_references)
                    if notebook_references
                    else []
                )
                # Current turn ordinal = (#user messages on this branch's
                # ancestor chain) + 1. ``_count_branch_user_turns`` walks
                # the same lineage the inventory builder uses, so we agree
                # on what "turn N" means for the historical labels.
                current_turn_ordinal = (
                    await _count_branch_user_turns(history_store, session_id, history_leaf) + 1
                )
                inventory = await build_inventory(
                    history_store,
                    session_id=session_id,
                    leaf_message_id=history_leaf,
                    current_turn_ordinal=current_turn_ordinal,
                    fresh_attachment_records=attachment_records,
                    fresh_notebook_records=resolved_notebook_records,
                    fresh_book_references=book_references,
                    # A quiz or a report about a page is about the page.
                    book_originals=is_chat_capability,
                    fresh_history_session_ids=history_references,
                    fresh_question_entry_ids=question_notebook_references,
                    fresh_partner_group_references=partner_group_references,
                    fresh_reading_references=reading_references,
                    language=str(payload.get("language", "en") or "en"),
                )
                source_manifest_text, source_index = render_manifest(inventory)
                source_names = {entry.sid: entry.label for entry in inventory.entries}
                source_rows = source_entries(inventory, current_turn_ordinal)
                effective_user_message = raw_user_content
            else:
                if notebook_references:
                    referenced_records = get_notebook_manager().get_records_by_references(
                        notebook_references
                    )
                    if referenced_records:
                        analysis_agent = NotebookAnalysisAgent(
                            language=str(payload.get("language", "en") or "en")
                        )
                        notebook_context = await analysis_agent.analyze(
                            user_question=raw_user_content,
                            records=referenced_records,
                            emit=_emit_context_event,
                        )

                if history_references:
                    from deeptutor.services.session.source_inventory import (
                        serialize_referenced_transcript,
                    )

                    history_records: list[dict[str, Any]] = []
                    for session_ref in history_references:
                        history_session_id = str(session_ref or "").strip()
                        if not history_session_id:
                            continue

                        history_session = await self.store.get_session(history_session_id)
                        if not history_session:
                            continue

                        history_messages = await self.store.get_messages_for_context(
                            history_session_id
                        )
                        transcript = serialize_referenced_transcript(
                            history_session,
                            history_messages,
                            language=str(payload.get("language", "en") or "en"),
                        )
                        if not transcript:
                            continue

                        history_records.append(
                            {
                                "id": history_session_id,
                                "notebook_id": "__history__",
                                "notebook_name": "History",
                                "title": str(
                                    history_session.get("title", "") or "Untitled session"
                                ),
                                "output": transcript,
                                "metadata": {
                                    "session_id": history_session_id,
                                    "source": "history",
                                },
                            }
                        )

                    if history_records:
                        analysis_agent = NotebookAnalysisAgent(
                            language=str(payload.get("language", "en") or "en")
                        )
                        history_context = await analysis_agent.analyze(
                            user_question=raw_user_content,
                            records=history_records,
                            emit=_emit_context_event,
                        )

                if question_notebook_references:
                    question_bank_context = await _build_question_bank_context(
                        self.store, question_notebook_references
                    )

                if book_references:
                    book_context_result = await asyncio.to_thread(
                        build_book_context, book_references
                    )
                    book_context = book_context_result.text

                effective_user_message = raw_user_content
                context_parts: list[str] = []
                if document_texts:
                    context_parts.append("[Attached Documents]\n" + "\n\n".join(document_texts))
                if book_context:
                    context_parts.append(f"[Book Context]\n{book_context}")
                if reading_references:
                    reading_context = await asyncio.to_thread(
                        _reading_sections_context,
                        reading_references,
                        str(payload.get("language", "en") or "en"),
                    )
                    if reading_context:
                        context_parts.append(f"[Reading Sections]\n{reading_context}")
                if notebook_context:
                    context_parts.append(f"[Notebook Context]\n{notebook_context}")
                if history_context:
                    context_parts.append(f"[History Context]\n{history_context}")
                if question_bank_context:
                    context_parts.append(f"[Question Bank Context]\n{question_bank_context}")
                if context_parts:
                    context_parts.append(f"[User Question]\n{raw_user_content}")
                    effective_user_message = "\n\n".join(context_parts)

            # A mastery topic carries materials the learner chose once, in the
            # create-topic wizard. They grounded the outline and were then never
            # seen again: the tutor taught the learner's own book from parametric
            # memory while its prompt claimed to teach *from* it.
            #
            # Deliberately NOT fed into ``source_index``: that key is what wakes
            # the explore_context pre-pass, which forces a bounded "read
            # everything relevant" investigation before the tutor's first LLM
            # call — the right posture for chat, wrong for tutoring, where the
            # model should decide for itself, turn by turn, whether a knowledge
            # point needs the source text at all. Mastery instead gets its own
            # index (``mastery_topic_source_index``) that only
            # ``MasteryLoopCapability`` wires to ``read_source``, so the manifest
            # (rendered into ``context.source_manifest`` below) is the only thing
            # every turn pays for; reading a material is the tutor's own call.
            #
            # Guarded on an empty chat-path index so materials the learner
            # attached to *this turn* (which took the chat path above) always win.
            #
            # Loaded beside what follows: a card answer shows right or wrong
            # while a long file is still being opened.
            mastery_topic_source_index: dict[str, str] = {}
            topic_materials = None
            if workspace_mode == WORKSPACE_MODE_MASTERY and (takes_passages or not source_index):
                topic_path_id = _mastery_path_id(payload.get("mastery_path_id"))
                if topic_path_id:
                    topic_materials = self._begin_topic_materials(
                        topic_path_id,
                        designing=payload.get("mastery_session_mode") == "outline",
                    )

            # A card answer rides in on this turn's message, because posing a
            # question ends its turn. Rule on it before the tutor starts: the
            # card is on screen showing only what the learner picked, and the
            # verdict it is waiting for is already server-side.
            mastery_card_grade: dict[str, Any] | None = None
            mastery_card_skip: dict[str, Any] | None = None
            mastery_drill_check: dict[str, Any] = {}
            card_answer: dict[str, Any] = {}
            if workspace_mode == WORKSPACE_MODE_MASTERY:
                card_answer = payload.get("mastery_answer") or {}
                # A message said again on Regenerate answered an earlier question,
                # not the one that is open now.
                if not (card_answer or payload.get("mastery_skip") or payload.get("regenerate")):
                    typed_path_id = _mastery_path_id(payload.get("mastery_path_id"))
                    card_answer = await self._typed_card_answer(
                        path_id=typed_path_id,
                        session_id=execution.session_id,
                        message=raw_user_content,
                    )
                    if not card_answer:
                        mastery_drill_check = await self._check_typed_drill(
                            path_id=typed_path_id, message=raw_user_content
                        )
                mastery_card_grade = await self._grade_submitted_card_answer(
                    execution,
                    path_id=_mastery_path_id(payload.get("mastery_path_id")),
                    answer=card_answer,
                    session_mode=str(payload.get("mastery_session_mode") or ""),
                )
                # And its counterpart: a question the learner declined instead
                # of answering. Dropped here for the same reason a card answer
                # is graded here — the path must already be clear of it when
                # the tutor reads its first mastery_status.
                mastery_card_skip = await self._skip_card_question(
                    execution,
                    path_id=_mastery_path_id(payload.get("mastery_path_id")),
                    skip=payload.get("mastery_skip") or {},
                    message="" if card_answer else raw_user_content,
                )
            if topic_materials is not None:
                (
                    source_manifest_text,
                    mastery_topic_source_index,
                ) = await self._finish_topic_materials(execution, topic_materials)

            # Agentic actions receive workspace behavior through loop
            # capabilities and tools. Standalone pipelines (Quiz, Research,
            # Visualize) cannot call those hooks, so give them a bounded,
            # explicit snapshot of the same workspace instead.
            workspace_context, mastery_objective = "", ""
            if not is_chat_capability and capability_name not in {
                "ask_questions",
                "deep_solve",
                "immersive_reading",
                "mastery_path",
                "course_study",
            }:
                if workspace_mode == WORKSPACE_MODE_READING:
                    workspace_context = await asyncio.to_thread(
                        _reading_action_context,
                        _reading_material_id(payload.get("reading_material_id")),
                        _reading_viewport(payload.get("reading_viewport")),
                        raw_user_content,
                    )
                elif workspace_mode == WORKSPACE_MODE_MASTERY:
                    workspace_context, mastery_objective = await asyncio.to_thread(
                        _mastery_action_context,
                        _mastery_path_id(payload.get("mastery_path_id")),
                        "" if takes_passages else source_manifest_text,
                        {} if takes_passages else mastery_topic_source_index,
                        raw_user_content,
                    )
                if workspace_context:
                    effective_user_message = (
                        f"[Workspace Context]\n{workspace_context}\n\n"
                        f"[User Question]\n{effective_user_message}"
                    )

            conversation_history = list(history_result.conversation_history)
            # DeepSteam: quiz, drawing and animation turns read this text instead
            # of the loop prompt, so the learner's instructions travel in it.
            from integration.learner_requirements import with_requirements

            learner_messages = getattr(history_result, "learner_messages", None)
            conversation_context_text = with_requirements(
                history_result.context_text, learner_messages
            )

            # SQLite returns integer rowids; PocketBase returns its string
            # record ids. Both are opaque to this layer — they only flow into
            # ``parent_message_id`` chaining and the DONE reconcile metadata.
            if persist_user_message:
                # Pass parent explicitly only when the FE pinned it (covers
                # both branched edits with a positive id and root edits
                # with explicit null). Otherwise let the store auto-append.
                parent_kwargs: dict[str, Any] = (
                    {"parent_message_id": branch_parent_id} if branch_parent_explicit else {}
                )
                await _insert_turn_message(
                    self.store, persisted_ids,
                    session_id=session_id,
                    role="user",
                    content=raw_user_content,
                    capability=capability_name,
                    attachments=persisted_attachment_records,
                    metadata={
                        **_request_snapshot_metadata(
                            payload=payload,
                            content=raw_user_content,
                            capability=capability_name,
                            config=request_config,
                            attachments=persisted_attachment_records,
                            notebook_references=notebook_references,
                            history_references=history_references,
                            partner_group_references=partner_group_references,
                            question_notebook_references=question_notebook_references,
                            book_references=book_references,
                            reading_references=reading_references,
                            persona=active_persona,
                            memory_references=memory_references,
                            llm_selection=payload.get("llm_selection"),
                        ),
                        # A recovered worker_lost turn may never have an
                        # assistant row. Keep its exact user-row association.
                        "turn_id": turn_id,
                    },
                    **parent_kwargs,
                )

            if not selection_tutor_context:
                from deeptutor.services.task_board import get_task_board_store
                from deeptutor.services.workspace.context import current_workspace_id

                task_context = await asyncio.to_thread(
                    get_task_board_store(migrate_legacy=False).context_text,
                    current_workspace_id(),
                    session_id,
                )
                source_manifest_text += task_context

            if skipped_images:
                effective_user_message = (
                    "[Earlier images are unavailable to this model. Do not infer their visual content.]\n\n"
                    + effective_user_message
                )
            if picture_notes:
                effective_user_message = "\n".join(picture_notes) + "\n\n" + effective_user_message
            if withheld_document_images:
                effective_user_message = (
                    f"[This model reads text only: {withheld_document_images} picture(s) from the "
                    "attached documents were not sent, even where their text says so. Do not describe "
                    "them; when the question needs one, say that you cannot see it.]\n\n"
                    + effective_user_message
                )
            context = UnifiedContext(
                session_id=session_id,
                user_message=effective_user_message,
                conversation_history=conversation_history,
                enabled_tools=payload.get("tools"),
                # Selected-text tutoring must stay isolated from global
                # memory and every other auto-mounted built-in.
                allowed_builtin_tools=[] if selection_tutor_context else None,
                active_capability=payload.get("capability"),
                knowledge_bases=payload.get("knowledge_bases", []),
                attachments=attachments,
                config_overrides=request_config,
                language=payload.get("language", "en"),
                memory_context=memory_context,
                learning_journal_context=learning_journal_context,
                persona_context=persona_context,
                sidebar_context=sidebar_system_context,
                skills_manifest=skills_manifest,
                source_manifest=source_manifest_text,
                runtime=TurnRuntimeContext(
                    model_history=getattr(history_result, "model_history", None),
                    previous_model_turn=getattr(history_result, "previous_model_turn", None),
                    turn_id=turn_id,
                    wait_for_user_reply=_wait_for_user_reply,
                    subagent_consult_budget=payload.get("subagent_consult_budget"),
                    consult_partner_id=payload.get("consult_partner_id"),
                    partner_discussion_group_id=payload.get("partner_discussion_group_id"),
                    asks_about_picture=any(item.type == "image" and item.id in sent_ids for item in attachments),
                    workspace=get_content_workspace_service().create_runtime_context(
                        capability=capability_name,
                        session_id=session_id,
                        turn_id=turn_id,
                        workspace_id=payload.get("_content_workspace_id"),
                    ),
                ),
                metadata={
                    "conversation_summary": history_result.conversation_summary,
                    "conversation_context_text": conversation_context_text,
                    "history_token_count": history_result.token_count,
                    "history_budget": history_result.budget,
                    "_harness_history_branch": history_branch,
                    "_history_leaf": history_leaf,
                    "_learner_messages": learner_messages,
                    "_summary_covers": getattr(history_result, "summary_covers", None),
                    "reply_language_fixed": bool(payload.get("_reply_language_fixed")),
                    "turn_id": turn_id,
                    "cron_job_id": str(payload.get("scheduled_task_id") or ""),
                    "question_followup_context": followup_question_context or {},
                    "selection_tutor_context": selection_tutor_context or {},
                    "notebook_references": notebook_references,
                    "history_references": history_references,
                    "partner_group_references": partner_group_references,
                    "question_notebook_references": question_notebook_references,
                    "book_references": book_references,
                    "course_id": str(payload.get("course_id") or ""),
                    "course_conventions": str(payload.get("course_conventions") or ""),
                    "reading_references": reading_references,
                    "learner_profile_prompt": learner_profile_prompt,
                    **answered_as,
                    # What this conversation is doing. It picks the tutor's
                    # prompt block and decides which tools will run, so it has
                    # to reach the turn context, not just the payload. Raw:
                    # "never recorded" is a distinct state from any mode.
                    "mastery_session_mode": payload.get("mastery_session_mode"),
                    # The ruling this turn opened with, when it opened with one.
                    # The tutor reads it as a seed rather than grading again.
                    "mastery_card_grade": mastery_card_grade or {},
                    # The learner's words alone. ``user_message`` can carry
                    # attached context, which is not something they said.
                    "learner_message": raw_user_content,
                    # The question this turn opened by dropping, if it did.
                    "mastery_card_skip": mastery_card_skip or {},
                    # The practice drill this message answered, already checked.
                    "mastery_drill_check": mastery_drill_check,
                    # Whether the message is a pick on the open card at all,
                    # graded or not: "A" is an answer, not something to search.
                    "mastery_card_answered": bool(card_answer),
                    "mastery_path_lease_managed": mastery_lease_managed,
                    # Immersive reading: the open material activates the reading
                    # capability and binds its tools; the viewport tells the
                    # model where the user is actually looking.
                    "reading_material_revision": _reading_material_revision(
                        payload.get("reading_material_revision")
                    ),
                    "reading_workspace_id": _reading_workspace_id(
                        payload.get("reading_workspace_id")
                    ),
                    "reading_viewport": _reading_viewport(payload.get("reading_viewport")),
                    "page_images_withheld": bool(withheld_images),
                    "book_context": book_context,
                    "book_context_warnings": book_context_result.warnings,
                    "memory_references": memory_references,
                    "question_bank_context": question_bank_context,
                    "memory_context": memory_context,
                    "active_persona": active_persona,
                    "llm_selection": payload.get("llm_selection") or {},
                    "_harness_web_search": payload.get("_harness_web_search"),
                    "_harness_workspace_access": payload.get("workspace_access"),
                    # DeepSteam: retain the admitted account even when two
                    # catalog profiles have identical public model metadata.
                    "_resolved_llm_selection": (
                        payload.get("_resolved_llm_selection") if frozen_config is not None
                        else concrete_selection
                    ) or {},
                    "llm_model": str(getattr(llm_config, "model", "") or ""),
                    "llm_provider": str(getattr(llm_config, "provider_name", "") or ""),
                    "llm_reasoning_effort": str(getattr(llm_config, "reasoning_effort", "") or ""),
                    "capability_route": payload.get("capability_route"),
                    # Per-turn full-text payload for read_source. Empty when
                    # the manifest is empty (non-chat capabilities, or chat
                    # turns with no attached sources). Consumed by the chat
                    # pipeline's tool kwargs injector, and — a non-empty value
                    # here specifically — by the explore_context pre-pass.
                    "source_index": source_index,
                    # What the page calls each of them while one is read.
                    "source_names": source_names,
                    # Where each comes from, for a quiz and a report.
                    "source_entries": source_rows,
                    "mastery_objective": mastery_objective,
                    "workspace_context": workspace_context,
                    # A mastery topic's materials, read on demand by the
                    # tutor's own read_source calls (see
                    # ``MasteryLoopCapability.augment_kwargs``). Kept separate
                    # from ``source_index`` so topic materials never trigger
                    # explore_context's forced pre-pass.
                    "mastery_topic_source_index": mastery_topic_source_index,
                },
            )

            async for event in self.turn_engine.execute(context):
                if event.type == StreamEventType.SESSION:
                    continue
                if event.type == StreamEventType.DONE:
                    pending_done_event = event
                    if event.metadata.get("usage_summary"):
                        assistant_events.append(event.to_dict())
                    capability_route = payload.get("capability_route")
                    if isinstance(capability_route, dict):
                        pending_done_event.metadata = {
                            **pending_done_event.metadata,
                            "capability_route": dict(capability_route),
                        }
                    continue
                if _is_reply_card(event):
                    event.metadata = {**event.metadata, "waiting_version": await _park_for_reply()}
                if event.type == StreamEventType.ERROR:
                    event = _learner_safe_terminal(
                        event,
                        str(payload.get("language", "en") or "en"),
                        partial=bool(_persisted_answer().strip()),
                    )
                payload_event = await self._publish_live_event(execution, event)
                if payload_event.get("type") not in {"done", "session"}:
                    # Cards and tool calls render between runs of answer
                    # text. Persist the exact boundary each one sat at so a
                    # reloaded turn lays the answer out the way it streamed,
                    # and so future context can replay assistant -> user ->
                    # assistant in order.
                    _stamp_content_offset(payload_event, _persisted_answer())
                    assistant_events.append(payload_event)
                if _should_capture_assistant_content(event):
                    call_id = (event.metadata or {}).get("call_id")
                    content_segments.append((str(call_id) if call_id else None, event.content))
                retracted_call_id = _retracted_round_call_id(event)
                if retracted_call_id:
                    retracted_call_ids.add(retracted_call_id)
                for attachment in artifact_attachments(event):
                    if attachment["url"] not in seen_artifact_urls:
                        seen_artifact_urls.add(attachment["url"])
                        generated_attachments.append(attachment)

            provider_response_state = normalize_provider_response_state(
                context.runtime.provider_response_state
            )
            assistant_provider_metadata = {
                "resolved_model": resolved_model,
                **(
                    {"provider_response_state": provider_response_state}
                    if provider_response_state
                    else {}
                ),
                **(
                    {"model_turn": context.runtime.model_turn} if context.runtime.model_turn else {}
                ),
            } or None
            usage_summary = (context.metadata or {}).get("usage_summary") or getattr(
                context.runtime, "usage_summary", None
            )
            if usage_summary and assistant_provider_metadata is not None:
                assistant_provider_metadata["usage_summary"] = usage_summary

            # Preserve the orchestrator's full accounting when available.
            # Some Harness hosts only report totals on the final task.
            usage_summary = _reported_usage()
            if isinstance(usage_summary, dict) and usage_summary and assistant_provider_metadata is not None:
                assistant_provider_metadata["usage_summary"] = usage_summary

            # A mastery turn may have changed which path it is on
            # (``mastery_switch`` / ``mastery_leave``). The conversation's
            # stored preference already followed it; tell the open client too,
            # so what it shows as "currently mastering" is not the path the
            # turn merely started on.
            await self._publish_mastery_path_change(
                execution,
                capability_name=capability_name,
                started_on=_mastery_path_id(payload.get("mastery_path_id")),
                ended_on=str(context.metadata.get("mastery_path_id") or ""),
                mastery_mode=mastery_lease_managed,
            )
            # …and it may have changed what the conversation is *doing*
            # (``mastery_mode``). Same reason as the path above: the stored
            # preference already followed it, the open client has not.
            await self._publish_mastery_mode_change(
                execution,
                started_in=str(payload.get("mastery_session_mode") or ""),
                ended_in=str(context.metadata.get("mastery_session_mode") or ""),
            )

            # Office binaries the browser cannot render need their text pulled
            # out now, while the files are still on disk, or their preview card
            # opens empty. Skipped on the cancelled path below: that one is
            # already unwinding and must not start new blocking work.
            await fill_preview_text(generated_attachments)

            # The persisted answer is the captured content minus any round a
            # capability retracted (that text stayed in the trace). Apply
            # the CJK Markdown repair only after every streamed segment has
            # arrived, so no incomplete response is ever rewritten.
            assistant_content = _repair_chinese_emphasis_for_persistence(
                _persisted_answer(),
                str(payload.get("language", "en") or "en"),
            )
            # A failed turn whose actions already ran (or whose answer is
            # partly shown) records that a client must not regenerate it by
            # itself; the row keeps it for a reload, the DONE for a reconnect.
            retry_flags: dict[str, Any] = {}
            if any(
                event.get("type") == StreamEventType.ERROR.value
                and (event.get("metadata") or {}).get("turn_terminal")
                and (event.get("metadata") or {}).get("status") != "cancelled"
                for event in assistant_events
            ):
                retry_flags = _terminal_retry_flags(
                    assistant_events, partial=bool(assistant_content.strip())
                )
            if retry_flags and assistant_provider_metadata is not None:
                assistant_provider_metadata.update(retry_flags)

            assistant_message_id = await _insert_turn_message(
                self.store, persisted_ids,
                session_id=session_id,
                role="assistant",
                content=assistant_content,
                capability=capability_name,
                events=[],
                attachments=generated_attachments or None,
                metadata=assistant_provider_metadata,
                **_assistant_parent(),
            )
            await self.store.link_turn_message(turn_id, assistant_message_id)
            turn_status, turn_error = _resolve_turn_outcome(
                assistant_events,
                pending_done_event,
            )
            failure_code, retryable = _resolve_turn_failure_metadata(assistant_events)
            if pending_done_event is None:
                pending_done_event = StreamEvent(
                    type=StreamEventType.DONE,
                    source=capability_name,
                    metadata={"status": turn_status},
                )
            else:
                pending_done_event.metadata = {
                    **pending_done_event.metadata,
                    "status": turn_status,
                }
            if failure_code:
                pending_done_event.metadata["error_code"] = failure_code
            pending_done_event.metadata["resolved_model"] = resolved_model
            if isinstance(usage_summary, dict) and usage_summary:
                pending_done_event.metadata["usage_summary"] = usage_summary
            if turn_status == "failed":
                # A failed turn always says explicitly whether Retry can help,
                # and which named cause (if any) ended it.
                terminal = _terminal_metadata(turn_status, failure_code, retryable)
                retryable = bool(terminal["retryable"])
                pending_done_event.metadata["retryable"] = retryable
                if "cause_code" in terminal:
                    pending_done_event.metadata["cause_code"] = terminal["cause_code"]
                pending_done_event.metadata.update(retry_flags)
            elif retryable:
                pending_done_event.metadata["retryable"] = True
            # Commit all non-terminal events and the terminal row before DONE
            # becomes visible. The DONE envelope itself is then appended and
            # synchronously flushed, so a reconnect can never observe a
            # terminal row with a missing durable event prefix.
            await self._flush_buffered_events(execution)
            transitioned = await self._transition_execution(
                execution,
                turn_status,
                turn_error,
                failure_code=failure_code,
                retryable=retryable,
            )
            if not transitioned:
                execution.lease_lost = True
                raise asyncio.CancelledError
            terminal_committed = True
            # Attach the persisted row ids so the frontend can reconcile its
            # optimistic (negative) message ids with a targeted in-place swap
            # instead of refetching and re-rendering the whole session.
            pending_done_event.metadata.update(await self._answer_rows(execution, persisted_ids))
            await self._publish_live_event(execution, pending_done_event)
            await self._flush_buffered_events(execution)
            if turn_status == "completed":
                # After DONE, so that the composer and the duration clock stop
                # as soon as the answer is saved. The page keeps its socket
                # open for a while to receive what comes of it.
                await self._follow_up_answer(
                    execution,
                    pending_done_event,
                    language=str(payload.get("language", "en") or "en"),
                    name_session=not is_regenerate,
                    read=context.runtime.second_reading,
                )
            # Flush once every terminal/post-turn event (DONE, and what came
            # after the answer) has been published, not before: a
            # client that reconnects after this task's ``finally`` pops
            # ``execution`` from ``_executions`` falls back entirely to this
            # persisted backlog, and ``subscribe_turn`` synthesises an
            # id-less DONE when it finds none there -- permanently orphaning
            # the just-persisted assistant reply from that client's
            # reconcile path (it can still see the message after a full
            # session reload, since the row itself is fine; only the
            # targeted in-place swap is unreachable).
            await self._flush_buffered_events(execution)
        except asyncio.CancelledError:
            if terminal_committed:
                # A late Stop during DONE delivery or title generation cannot
                # change a committed answer into a cancellation.
                with contextlib.suppress(Exception):
                    await self._flush_buffered_events(execution)
                raise
            if execution.lease_lost:
                # The owner can no longer prove it holds the fencing token.
                # Do not publish or persist anything else; leader recovery
                # preserves the shared stream and writes worker_lost.
                raise
            terminal_status = "failed" if execution.shutdown_requested else "cancelled"
            if execution.shutdown_requested:
                from deeptutor.services.llm.turn_recovery import learner_message

                terminal_error = learner_message(
                    "shutdown", str(payload.get("language", "en") or "en")
                )
            else:
                terminal_error = "Turn cancelled"
            failure_code = "server_shutdown" if execution.shutdown_requested else ""
            retryable = execution.shutdown_requested
            # Best-effort: persist what the turn already produced (streamed
            # answer text, trace events, generated files) so cancelling a
            # turn does not erase visible work — files the model created are
            # on disk either way and must stay reachable. Shielded because
            # we are already unwinding a cancellation. Every step is
            # suppressed separately so the status update below always runs —
            # a turn left "running" gets mislabelled as a restart orphan.
            with contextlib.suppress(Exception):
                await asyncio.shield(_save_question_if_missing())
            partial_content = _persisted_answer()
            usage_summary = _reported_usage()
            assistant_message_id = persisted_ids.get("assistant_message_id")
            if assistant_message_id is None and (partial_content or generated_attachments or assistant_events):
                with contextlib.suppress(Exception):
                    assistant_message_id = await asyncio.shield(
                        self.store.add_message(
                            session_id=session_id,
                            role="assistant",
                            content=partial_content,
                            capability=capability_name,
                            events=[],
                            attachments=generated_attachments or None,
                            metadata=(
                                {
                                    **({"resolved_model": resolved_model} if resolved_model else {}),
                                    **({"usage_summary": usage_summary} if usage_summary else {}),
                                    **(
                                        {"provider_response_state": provider_response_state}
                                        if provider_response_state
                                        else {}
                                    ),
                                    **(
                                        {"model_turn": context.runtime.model_turn}
                                        if context and context.runtime.model_turn
                                        else {}
                                    ),
                                }
                                or None
                            ),
                            **_assistant_parent(),
                        )
                    )
            if assistant_message_id is not None:
                persisted_ids["assistant_message_id"] = assistant_message_id
                with contextlib.suppress(Exception):
                    await asyncio.shield(
                        self.store.link_turn_message(turn_id, assistant_message_id)
                    )
            try:
                await self._finish_interrupted_turn(
                    execution,
                    status=terminal_status,
                    error=terminal_error,
                    failure_code=failure_code,
                    retryable=retryable,
                    persisted_ids=persisted_ids,
                    usage_summary=usage_summary,
                    retry_flags=_terminal_retry_flags(
                        assistant_events, partial=bool(partial_content.strip()), code=failure_code
                    ),
                )
            except Exception:
                logger.exception("Cannot commit cancellation for turn %s", turn_id)
            raise
        except Exception as exc:
            if terminal_committed:
                logger.error(
                    "Post-stream persistence for turn %s failed: %s",
                    turn_id,
                    exc,
                    exc_info=True,
                )
                with contextlib.suppress(Exception):
                    await self._flush_buffered_events(execution)
            elif execution.lease_lost:
                # Same rule as the cancellation path: an owner that can no
                # longer prove its fencing token writes nothing (no question,
                # no answer row, no link). Leader recovery owns the outcome.
                logger.error(
                    "Turn %s failed after its lease was lost; leaving it to recovery: %s",
                    turn_id,
                    exc,
                    exc_info=True,
                )
            else:
                # Full diagnostic for the server log; the learner gets calm,
                # retryable copy and keeps whatever answer already streamed.
                logger.error("Turn %s failed: %s", turn_id, exc, exc_info=True)
                with contextlib.suppress(Exception):
                    await asyncio.shield(_save_question_if_missing())
                partial_content = ""
                with contextlib.suppress(Exception):
                    partial_content = _persisted_answer()
                learner_error, failure_code = _learner_failure(
                    exc,
                    str(payload.get("language", "en") or "en"),
                    partial=bool(partial_content.strip()),
                )
                from deeptutor.services.llm.turn_recovery import terminal_retryable
                usage_summary = None
                with contextlib.suppress(Exception):
                    usage_summary = _reported_usage()
                if persisted_ids.get("assistant_message_id") is None and (
                    partial_content or generated_attachments
                ):
                    with contextlib.suppress(Exception):
                        message_id = await asyncio.shield(
                            self.store.add_message(
                                session_id=session_id,
                                role="assistant",
                                content=partial_content,
                                capability=capability_name,
                                events=[],
                                attachments=generated_attachments or None,
                                metadata=(
                                    {
                                        **({"resolved_model": resolved_model} if resolved_model else {}),
                                        **({"usage_summary": usage_summary} if usage_summary else {}),
                                    }
                                    or None
                                ),
                                **_assistant_parent(),
                            )
                        )
                        persisted_ids["assistant_message_id"] = message_id
                        with contextlib.suppress(Exception):
                            await asyncio.shield(self.store.link_turn_message(turn_id, message_id))
                try:
                    await self._finish_interrupted_turn(
                        execution,
                        status="failed",
                        error=learner_error,
                        failure_code=failure_code,
                        retryable=terminal_retryable(failure_code),
                        persisted_ids=persisted_ids,
                        usage_summary=usage_summary,
                        retry_flags=_terminal_retry_flags(
                            assistant_events, partial=bool(partial_content.strip()), code=failure_code
                        ),
                    )
                except Exception:
                    logger.exception("Cannot commit failure for turn %s", turn_id)
        finally:
            resource_scope.close()
            if llm_scope_token is not None and reset_active_llm_selection is not None:
                reset_active_llm_selection(llm_scope_token)
            # Drop the reply queue first — any in-flight ``submit_user_reply``
            # that finds the queue gone will return ``False`` rather than
            # accumulating on a dead turn.
            self._reply_queues.pop(turn_id, None)
            if bool(payload.get("mastery_path_lease_managed")):
                from deeptutor.learning.storage import LearningStore

                # By turn, not by the path the turn started on: mastery_switch
                # can move a turn onto a different path mid-flight, and freeing
                # the original id would release someone else's lease while
                # leaking the one this turn actually holds.
                with contextlib.suppress(Exception):
                    await asyncio.shield(
                        asyncio.to_thread(LearningStore().release_leases_for_turn, turn_id)
                    )
            async with self._lock:
                current = self._executions.get(turn_id)
                if current is not None:
                    for subscriber in current.subscribers:
                        with contextlib.suppress(asyncio.QueueFull):
                            subscriber.queue.put_nowait(None)
                    self._executions.pop(turn_id, None)
            coordination_task = execution.coordination_task
            if (
                coordination_task is not None
                and coordination_task is not asyncio.current_task()
                and not coordination_task.done()
            ):
                coordination_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await coordination_task
            if execution.lease is not None and self.coordinator is not None:
                with contextlib.suppress(Exception):
                    await self.coordinator.release_turn(execution.lease)
            # A turn may have parsed large attachments or built substantial
            # temporary prompts/results. Reclaim after this coroutine returns,
            # outside the user-visible streaming path.
            from deeptutor.runtime.memory_reclaim import schedule_memory_reclaim

            schedule_memory_reclaim()
