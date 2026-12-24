"""
Chat Orchestrator
=================

Unified entry point that routes user messages to the appropriate capability.
All consumers (CLI, WebSocket, SDK) call the orchestrator.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import re
from typing import Any, AsyncIterator
import uuid

from deeptutor.capabilities.protocol import AGENT_OUTPUT, EVENT_METADATA
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEvent, StreamEventType
from deeptutor.events.event_bus import Event, EventType, get_event_bus
from deeptutor.runtime.registry.capability_registry import get_capability_registry
from deeptutor.runtime.registry.tool_registry import get_tool_registry
from deeptutor.runtime.stream_bus import StreamBus, register_bus, unregister_bus

logger = logging.getLogger(__name__)


def completion_event_fields(context: UnifiedContext, cap_name: str) -> tuple[str, dict[str, Any]]:
    """Build CAPABILITY_COMPLETE ``agent_output`` + metadata.

    Capabilities publish through ``context.capability_output``. The two legacy
    metadata keys remain readable for one major version.
    ``capability``, ``session_id`` and ``turn_id`` always win so consumers can
    rely on those keys.

    Only that explicit sub-dict is forwarded, never ``context.metadata`` whole.
    Only the explicit output dict is forwarded, never compatibility metadata.
    """
    meta = context.metadata or {}
    agent_output = str(context.capability_output.agent_output or meta.get(AGENT_OUTPUT) or "")
    published = context.capability_output.event_metadata or meta.get(EVENT_METADATA)
    extras = dict(published) if isinstance(published, dict) else {}
    return agent_output, {
        **extras,
        "capability": cap_name,
        "session_id": context.session_id,
        "turn_id": str(meta.get("turn_id") or ""),
    }


_MASTERY_SIDE_EFFECT_KEYS = (
    "card_posted",
    "card_tool_used",
    "quiz_awaiting_grade",
    "grade_graded",
    "assessed_turn",
)
_ANSWER_CALL_KINDS = frozenset({"llm_final_response", "agent_loop_round"})
#: Terminal metadata copied from a turn's terminal ERROR onto its DONE.
_TERMINAL_KEYS = (
    "error_code",
    "cause_code",
    "retryable",
    "partial_response",
    # ``auto_retry: False`` tells a client not to regenerate the turn by
    # itself (an action already happened or the learner reads part of the
    # answer); ``side_effects`` says whether an action already happened.
    "auto_retry",
    "side_effects",
)
#: Host codes that only restate the task status; a specific code wins.
_GENERIC_HOST_CODES = frozenset({"", "failed", "harness_failed", "error", "pi_ai_error"})


def _mastery_side_effects(context: Any) -> bool:
    """A graded card or posted question must never be produced twice."""
    try:
        state = context.extension("mastery")
    except Exception:
        return True
    return any(state.get(key) for key in _MASTERY_SIDE_EFFECT_KEYS)


def should_retry_provider(exc: Exception, context: Any, attempts: int) -> bool:
    """Would the first failed attempt be resent unchanged (transient retry)?

    A rejected request is never resent unchanged; ``_run_with_recovery``
    repairs it first, which this compatibility probe does not report.
    """
    from deeptutor.services.llm import turn_recovery as recovery

    if attempts != 1:
        return False
    plan = recovery.plan_recovery(
        recovery.classify_failure(exc),
        recovery.RecoveryBudget(attempts=attempts),
        visible_output=bool(getattr(exc, "partial_response", False)),
        side_effects=_mastery_side_effects(context),
        resumable=False,
    )
    return plan is not None and not plan.repair


def _reached_the_limit(event: StreamEvent) -> bool:
    """Whether the attempt ended because its last message got too long. What it wrote stands."""
    from deeptutor.services.llm import turn_recovery as recovery

    return recovery.normalize_cause((event.metadata or {}).get("error_code")) == recovery.OUTPUT_LIMIT


def _is_answer_content(event: StreamEvent) -> bool:
    if event.type != StreamEventType.CONTENT:
        return False
    metadata = event.metadata or {}
    return not metadata.get("call_id") or metadata.get("call_kind") in _ANSWER_CALL_KINDS


class _ContinuationFilter:
    """Keep a retried attempt from repeating answer text the learner already saw.

    A retry starts either from the beginning of the answer or, when the Host
    resumes a task, from the message that the failure cut off. Text that
    reproduces one of these is swallowed until it passes what is shown; only
    the new tail is shown. A retry that diverges starts on a new paragraph
    instead of being spliced into the middle of a sentence.
    """

    def __init__(self, *shown: str) -> None:
        self._shown = [text for text in shown if text]
        self.pending = ""
        self.matching = bool(self._shown)
        self.diverged = False

    def feed(self, text: str) -> str:
        if not self.matching or not text:
            return text
        self.pending += text
        if any(len(self.pending) < len(shown) and shown.startswith(self.pending)
               for shown in self._shown):
            return ""
        self.matching = False
        reached = [shown for shown in self._shown if self.pending.startswith(shown)]
        if reached:
            return self.pending[len(max(reached, key=len)) :]
        self.diverged = True
        return self.pending


#: Fewer letters than this (a Chinese character counts twice) can be the same by chance.
_TELLING = 8


def _weight(text: str) -> int:
    return sum(2 if character > "\u2e7f" else 1 for character in text)


def _tells(text: str) -> bool:
    """Whether the same words a second time are a repetition, and not a row of dashes or zeros."""
    return _weight(text) >= _TELLING and len(set(text)) > 2


_NUMBERED_ITEM = re.compile(r"^ {0,3}(\d{1,3})([.)]) ")


def _open_fence(shown: str) -> str:
    """Return the opening line of a fenced block still being written."""
    marker = opening = ""
    for match in re.finditer(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)", shown, re.MULTILINE):
        fence, info = match.groups()
        if not marker:
            marker, opening = fence, match[0]
        elif fence.startswith(marker) and not info.strip():
            marker = opening = ""
    return opening


class _DirectContinuation(_ContinuationFilter):
    """Join output-limit continuations at the character where the Host stopped."""

    def __init__(self, shown: str) -> None:
        super().__init__(shown)
        self._line = shown.rpartition("\n")[2]
        opening = _open_fence(shown)
        self._opener = opening if opening.strip("`~ \t") else ""
        self._literal = bool(opening) or any(
            mark in self._line for mark in ("|", "$", "`", r"\(", r"\[")
        )
        # A complete sentence or line may intentionally occur twice. Only
        # unfinished prose can supply last words for a continuation to echo.
        self._repeats: list[str] = []
        if not self._literal and self._line[-1:].isalnum():
            ending = self._line[-600:]
            suffixes = (ending[at:] for at in range(len(ending)))
            self._repeats = [suffix for suffix in suffixes if _tells(suffix)]
            if len(self._line) > len(ending) and _tells(self._line):
                self._repeats.append(self._line)

    def feed(self, text: str) -> str:
        if not self.matching or not text:
            return text
        self.pending += text
        if self._opener:
            for newline in ("\n", "\r\n"):
                prefix = self._opener + newline
                if prefix.startswith(self.pending):
                    return ""
                if self.pending.startswith(prefix):
                    self.matching = False
                    return self.pending[len(prefix) :]
        if self._literal:
            self.matching = False
            return self.pending
        # Wait for a complete block marker, or for characters *beyond*
        # a matching suffix. A prefix alone does not prove a replay.
        if len(self.pending) < _TELLING and _weight(self.pending) < _TELLING:
            return ""
        if any(known.startswith(self.pending) for known in self._repeats):
            return ""
        self.matching = False
        repeated = [len(known) for known in self._repeats if self.pending.startswith(known)]
        return self.pending[max(repeated) :] if repeated else self._joined(self.pending)

    def _joined(self, text: str) -> str:
        if self._literal or not self._line.endswith(tuple(".!?。！？…")):
            return text
        if re.match(r"#{1,6} |```|~~~", text):
            return "\n\n" + text
        # Pipes and arithmetic signs also occur in the middle of a row
        # or formula. A numbered list gives us evidence on both sides.
        previous = _NUMBERED_ITEM.match(self._line)
        following = _NUMBERED_ITEM.match(text)
        if (
            previous and following
            and previous[2] == following[2]
            and int(following[1]) == int(previous[1]) + 1
        ):
            return "\n" + text
        return text

    def rest(self) -> str:
        """Keep unresolved text, even if the next output limit arrived mid-match."""
        self.matching = False
        return self._joined(self.pending)


class _RecoveringBus(StreamBus):
    """Stream bus that holds a failed attempt's terminal error for recovery.

    While an attempt is guarded, a capability's terminal ERROR and anything it
    emits afterwards (its RESULT) are held back. The orchestrator then either
    discards them and retries the attempt, or replaces them with a calm,
    retryable terminal error. Everything else streams through unchanged.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._guarded = False
        self.held_terminal: StreamEvent | None = None
        self.held_tail: list[StreamEvent] = []
        #: Answer text on screen, by the call that wrote it.
        self._answer: list[tuple[str, str]] = []
        self._retracted: set[str] = set()
        #: Messages a failure cut off, and those that a retry went on with.
        self._unfinished: set[str] = set()
        self._continues: dict[str, set[str]] = {}
        self._new_run = False
        self._goes_on = False
        self._swallowed: StreamEvent | None = None
        self.attempt_visible = False
        self.attempt_side_effects = False
        #: Any attempt of this turn produced a tool call/result or a question.
        self.turn_side_effects = False
        #: A terminal ERROR already reached the stream.
        self.terminal_emitted = False
        self._filter: _ContinuationFilter | None = None

    @property
    def answer_text(self) -> str:
        return "".join(text for call_id, text in self._answer if call_id not in self._retracted)

    def expect_rewrite(self, call_ids: Any, *, new_run: bool, goes_on: bool = False) -> None:
        """Name the messages a failure cut off; the next attempt writes them again.

        ``new_run`` is False when the next attempt may reattach to the same
        Host run, which goes on writing the same messages. ``goes_on`` is True
        when the next attempt only writes the rest of the last message.
        """
        # An attempt that wrote nothing changes nothing about the message before it.
        self._goes_on = goes_on or (self._goes_on and not self.attempt_visible)
        # A message that an earlier retry only continued is still the same one.
        names = {str(call_id) for call_id in call_ids or ()}
        for call_id in list(names):
            names |= self._continues.get(call_id, set())
        self._unfinished |= names
        self._new_run = new_run

    def begin_attempt(self) -> None:
        self._guarded = True
        self.held_terminal = None
        self.held_tail = []
        self.attempt_visible = False
        self.attempt_side_effects = False
        self._swallowed = None
        self._compare_from_start()

    def _compare_from_start(self) -> None:
        shown = self.answer_text
        if self._goes_on and shown:
            self._filter = _DirectContinuation(shown)
            return
        self._unfinished = {
            call_id for call_id, _ in self._answer if call_id in self._unfinished
        } - self._retracted
        unfinished = "".join(text for call_id, text in self._answer if call_id in self._unfinished)
        self._filter = _ContinuationFilter(shown, unfinished.lstrip()) if shown else None

    def _retract(self, call_id: str) -> None:
        """The running attempt took one of its own messages back and writes it again."""
        self._retracted.add(call_id)
        self._unfinished |= self._continues.pop(call_id, set())
        self._swallowed = None
        if self._filter is not None:
            self._compare_from_start()

    async def _retract_unfinished(self) -> None:
        """Take the cut-off message back out once the retry really writes its own.

        Until then it stays on screen: a retry that fails too must leave the
        learner with what they had already read.
        """
        unfinished, self._unfinished = self._unfinished, set()
        for call_id in sorted(unfinished):
            self._retracted.add(call_id)
            await super().emit(
                StreamEvent(
                    type=StreamEventType.PROGRESS,
                    source="chat",
                    stage="responding",
                    metadata={
                        "call_id": call_id,
                        "call_kind": "agent_loop_round",
                        "trace_role": "response",
                        "trace_kind": "call_status",
                        "call_state": "complete",
                        "call_role": "narration",
                        "answer_visible": False,
                    },
                )
            )

    async def _emit_answer(self, event: StreamEvent, *, paragraph: bool = False) -> None:
        text = event.content or ""
        if paragraph and (shown := self.answer_text):
            text = ("" if shown.endswith("\n\n") else "\n\n") + text.lstrip("\n")
        if text:
            event.content = text
            self.attempt_visible = True
            self._answer.append((str((event.metadata or {}).get("call_id") or ""), text))
            await super().emit(event)

    async def _feed_answer(self, event: StreamEvent) -> None:
        """Show the part of an attempt's text that is new to the learner."""
        text_filter = self._filter
        if text_filter is None or not text_filter.matching:
            await self._emit_answer(event)
            return
        event.content = text_filter.feed(event.content or "")
        self._swallowed = event if text_filter.matching else None
        if text_filter.matching:
            return
        call_id = str((event.metadata or {}).get("call_id") or "")
        if not text_filter.diverged:
            self._continues.setdefault(call_id, set()).update(self._unfinished)
            self._unfinished = set()
        elif call_id not in self._unfinished:
            await self._retract_unfinished()
        await self._emit_answer(event, paragraph=text_filter.diverged)

    async def settle_rewrite(self) -> None:
        """The new run moved on, so its shorter version of the message stands."""
        text_filter, event = self._filter, self._swallowed
        if isinstance(text_filter, _DirectContinuation):
            self._filter = self._swallowed = None
            if event:
                event.content = text_filter.rest()
                await self._emit_answer(event)
            return
        if not (self._new_run and self._unfinished and text_filter and event):
            return
        self._filter = self._swallowed = None
        await self._retract_unfinished()
        event.content = text_filter.pending
        await self._emit_answer(event, paragraph=True)

    def end_attempt(self) -> tuple[StreamEvent | None, list[StreamEvent]]:
        self._guarded = False
        self._filter = None
        held, tail = self.held_terminal, self.held_tail
        self.held_terminal, self.held_tail = None, []
        return held, tail

    async def emit(self, event: StreamEvent) -> None:
        if not self._guarded:
            if event.type == StreamEventType.ERROR and (event.metadata or {}).get("turn_terminal"):
                self.terminal_emitted = True
            await super().emit(event)
            return
        if self.held_terminal is not None:
            self.held_tail.append(event)
            return
        metadata = event.metadata or {}
        if event.type == StreamEventType.ERROR and metadata.get("turn_terminal"):
            self.held_terminal = event
            return
        if event.type == StreamEventType.CONTENT:
            if _is_answer_content(event):
                await self._feed_answer(event)
                return
            if event.content:
                self.attempt_visible = True
        elif event.type in (
            StreamEventType.TOOL_CALL,
            StreamEventType.TOOL_RESULT,
            StreamEventType.WAIT_FOR_INPUT,
        ):
            await self.settle_rewrite()
            self.attempt_side_effects = True
            self.turn_side_effects = True
        elif metadata.get("trace_kind") == "call_status" and metadata.get("answer_visible") is False:
            # The attempt took one of its own messages back; a later retry must
            # not be compared with words that are no longer on screen.
            if metadata.get("call_id"):
                self._retract(str(metadata["call_id"]))
        await super().emit(event)


def _repair_context_for_retry(context: Any, error_text: str) -> list[str]:
    """Degrade a rejected request to its safest equivalent for one retry."""
    from deeptutor.services.llm import turn_recovery as recovery

    hints = recovery.request_hints(error_text)
    changes: list[str] = []
    runtime = getattr(context, "runtime", None)
    if runtime is not None:
        if getattr(runtime, "provider_response_state", None):
            runtime.provider_response_state = None
            changes.append("reset_provider_response_state")
        if getattr(runtime, "model_history", None) is not None:
            # Fall back to the plain user/assistant transcript: replayed tool
            # exchanges are the usual cause of an invalid-request rejection.
            runtime.model_history = None
            changes.append("replay_plain_transcript")
        if getattr(runtime, "previous_model_turn", None):
            runtime.previous_model_turn = None
            changes.append("reset_tool_order")
    history = getattr(context, "conversation_history", None)
    if isinstance(history, list) and history:
        stripped = []
        for item in history:
            if isinstance(item, dict) and "_provider_response_state" in item:
                item = {k: v for k, v in item.items() if k != "_provider_response_state"}
                changes.append("dropped_response_state")
            stripped.append(item)
        max_chars = None
        if "context" in hints:
            max_chars = max(4000, recovery.total_chars(stripped) // 2)
        repaired, repaired_changes = recovery.repair_messages(
            stripped, drop_images="image" in hints, max_chars=max_chars
        )
        context.conversation_history = repaired
        changes.extend(repaired_changes)
    if "image" in hints and getattr(context, "attachments", None):
        kept = [item for item in context.attachments if getattr(item, "type", "") != "image"]
        if len(kept) != len(context.attachments):
            context.attachments = kept
            changes.append("dropped_image_attachments")
    return list(dict.fromkeys(changes))


class ChatOrchestrator:
    """
    Routes a ``UnifiedContext`` to the correct capability, manages
    the ``StreamBus`` lifecycle, and publishes completion events.
    """

    def __init__(self, capability_registry=None) -> None:  # noqa: ANN001
        self._cap_registry = capability_registry or get_capability_registry()
        self._tool_registry = get_tool_registry()

    async def handle(self, context: UnifiedContext) -> AsyncIterator[StreamEvent]:
        """
        Execute a single user turn and yield streaming events.

        If ``context.active_capability`` is set, the corresponding capability
        handles the turn. Otherwise, the default ``chat`` capability is used.
        """
        if not context.session_id:
            context.session_id = str(uuid.uuid4())

        try:
            from deeptutor.services.rag.pipelines.pageindex import (
                validate_pageindex_oss_selection,
            )

            validate_pageindex_oss_selection(context.knowledge_bases)
        except ValueError as exc:
            bus = StreamBus()
            await bus.error(
                str(exc),
                source="orchestrator",
                metadata={"turn_terminal": True, "status": "failed"},
            )
            await bus.emit(
                StreamEvent(
                    type=StreamEventType.DONE,
                    source="orchestrator",
                    metadata={"status": "failed", "attempts": 1},
                )
            )
            await bus.close()
            async for event in bus.subscribe():
                yield event
            return

        cap_name = context.active_capability or "chat"
        capability = self._cap_registry.get(cap_name)

        if capability is None:
            bus = StreamBus()
            await bus.error(
                f"Unknown capability: {cap_name}. "
                f"Available: {self._cap_registry.list_capabilities()}",
                source="orchestrator",
                metadata={"turn_terminal": True, "status": "failed"},
            )
            await bus.emit(
                StreamEvent(
                    type=StreamEventType.DONE,
                    source="orchestrator",
                    metadata={"status": "failed", "attempts": 1},
                )
            )
            await bus.close()
            async for event in bus.subscribe():
                yield event
            return

        yield StreamEvent(
            type=StreamEventType.SESSION,
            source="orchestrator",
            metadata={
                "session_id": context.session_id,
                "turn_id": str(context.metadata.get("turn_id", "")),
            },
        )

        bus = _RecoveringBus()
        _turn_id = str(context.metadata.get("turn_id") or "")
        if _turn_id:
            register_bus(_turn_id, bus)

        async def _run() -> None:
            from deeptutor.services.llm.metrics import TurnUsage, current_usage

            turn_usage = TurnUsage(session_id=context.session_id, turn_id=_turn_id, source=cap_name)
            usage_token = current_usage.set(turn_usage)
            status = "completed"
            attempts = 1
            terminal_error_metadata: dict[str, Any] = {}
            try:
                status, attempts, terminal_error_metadata = await self._run_with_recovery(
                    capability, context, bus, cap_name
                )
            except asyncio.CancelledError:
                status = "cancelled"
                raise
            except Exception:  # noqa: BLE001 - the turn still ends with one calm terminal
                logger.exception("Recovery for capability %s failed", cap_name)
                status = "failed"
                terminal_error_metadata = await self._emit_calm_failure(context, bus, cap_name)
            finally:
                await bus.emit(
                    StreamEvent(
                        type=StreamEventType.DONE,
                        source=cap_name,
                        metadata={
                            "status": status,
                            "attempts": attempts,
                            **terminal_error_metadata,
                            **({"usage_summary": turn_usage.summary()} if turn_usage.calls else {}),
                        },
                    )
                )
                current_usage.reset(usage_token)
                await bus.close()
                if _turn_id:
                    unregister_bus(_turn_id)

        stream = bus.subscribe()
        terminal = {}
        task = asyncio.create_task(_run())
        try:
            async for event in stream:
                # Harness can publish a terminal error without raising. Keep
                # the SDK/CLI DONE in sync with the status saved by the Web UI.
                if event.type == StreamEventType.ERROR and event.metadata.get("turn_terminal"):
                    terminal = {
                        key: event.metadata[key]
                        for key in _TERMINAL_KEYS
                        if key in event.metadata
                    }
                    terminal["status"] = (
                        "cancelled" if event.metadata.get("status") == "cancelled" else "failed"
                    )
                elif event.type == StreamEventType.DONE and terminal:
                    event.metadata = {**event.metadata, **terminal}
                yield event
            await task
        finally:
            # The capability runs in its own task, so a consumer that stops
            # reading — a cancelled turn, or a stream closed early — does not
            # stop it. Left running, it keeps calling the model and tools for a
            # turn already reported as stopped; left parked on ``ask_user``, it
            # is collected mid-await and ``_run`` never unregisters the bus.
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

        if not terminal:
            await self._publish_completion(context, cap_name)

    async def _emit_calm_failure(
        self, context: UnifiedContext, bus: _RecoveringBus, cap_name: str
    ) -> dict[str, Any]:
        """End a turn whose recovery itself failed: one calm, retryable error."""
        from deeptutor.services.llm import turn_recovery as recovery

        with contextlib.suppress(Exception):
            bus.end_attempt()
        partial = bool(bus.answer_text)
        public = recovery.public_failure(
            recovery.OTHER, getattr(context, "language", "en"), partial=partial
        )
        message = public.pop("message")
        metadata: dict[str, Any] = {
            "turn_terminal": True,
            "status": "failed",
            **public,
            **recovery.auto_retry_flags(
                side_effects=bus.turn_side_effects or _mastery_side_effects(context),
                visible_output=partial,
            ),
        }
        if not bus.terminal_emitted:
            with contextlib.suppress(Exception):
                await bus.error(message, source=cap_name, metadata=metadata)
        return {key: metadata[key] for key in _TERMINAL_KEYS if key in metadata}

    async def _run_with_recovery(
        self,
        capability: Any,
        context: UnifiedContext,
        bus: _RecoveringBus,
        cap_name: str,
    ) -> tuple[str, int, dict[str, Any]]:
        """Run the capability, recovering provider failures inside the turn.

        Returns ``(status, attempts, terminal_metadata)``. A failure the
        recovery plan cannot absorb ends as one calm, retryable terminal error;
        the full diagnostic stays in the server log.
        """
        from deeptutor.services.llm import turn_recovery as recovery
        from deeptutor.services.llm.patience import show_wait, tell_model_waits

        budget = recovery.RecoveryBudget(attempts=1)
        partial_seen = False
        loop = asyncio.get_running_loop()
        deadline = recovery.retry_deadline_seconds()
        # Time the learner has waited with nothing to show: failed attempts
        # that produced no output and no action, plus the backoff between them.
        idle_retry_seconds = 0.0
        while True:
            bus.begin_attempt()
            attempt_started = loop.time()
            failure: Exception | None = None
            try:
                if budget.attempts == 1:
                    # DeepSteam: only before the turn, never in the middle (ADR 0101).
                    from deeptutor.services.llm.spending_limit import check_spending_for_turn

                    await asyncio.to_thread(check_spending_for_turn)
                with tell_model_waits(functools.partial(show_wait, bus)):
                    await capability.run(context, bus)
            except asyncio.CancelledError:
                bus.end_attempt()
                raise
            except Exception as exc:  # noqa: BLE001 - every failure is recovered or reported
                failure = exc
            if failure is None and (bus.held_terminal is None or _reached_the_limit(bus.held_terminal)):
                await bus.settle_rewrite()
            held, tail = bus.end_attempt()
            if failure is None and held is None:
                for event in tail:
                    await bus.emit(event)
                return "completed", budget.attempts, {}

            held_meta = dict((held.metadata or {}) if held is not None else {})
            if held is not None and failure is None and held_meta.get("status") == "cancelled":
                await bus.emit(held)
                for event in tail:
                    await bus.emit(event)
                return "cancelled", budget.attempts, {
                    key: held_meta[key] for key in _TERMINAL_KEYS if key in held_meta
                }

            if failure is not None:
                kind = recovery.classify_failure(failure)
                diagnostic = recovery.failure_text(failure)
                partial = bool(getattr(failure, "partial_response", False))
                failure_code = next(
                    (
                        value
                        for item in recovery.exception_chain(failure)
                        for value in (getattr(item, "error_code", None), getattr(item, "code", None))
                        if isinstance(value, str) and value
                    ),
                    "",
                )
                cause = recovery.cause_of(failure)
            else:
                execution_error = held_meta.get("execution_error")
                execution_error = execution_error if isinstance(execution_error, dict) else {}
                diagnostic = str(held.content or execution_error.get("message") or "")
                failure_code = str(held_meta.get("error_code") or execution_error.get("code") or "")
                kind = recovery.classify_failure(text=diagnostic, code=failure_code)
                cause = recovery.normalize_cause(held_meta.get("cause_code")) or recovery.cause_of(
                    code=failure_code,
                    text=" ".join([diagnostic, str(execution_error.get("code") or "")]),
                )
                partial = bool(held_meta.get("partial_response"))
            if cause == recovery.IMAGE_UNSUPPORTED_CODE:
                with contextlib.suppress(Exception):
                    from integration.model_image_verification import note_refused_picture

                    note_refused_picture()
                if not context.runtime.asks_about_picture and not budget.repair_retries:
                    # An earlier picture of the conversation, or one of the open
                    # page: the question goes again without it.
                    cause, kind = "", recovery.REJECTED
            visible = bus.attempt_visible or partial
            partial_seen = partial_seen or visible
            if not visible and not bus.attempt_side_effects:
                idle_retry_seconds += loop.time() - attempt_started
            # A Host follow-up round (continuation/correction) failed. Any rerun
            # starts the turn again from round 0 and replays the completed
            # round's cards, usage and checks: neither resumed nor retried.
            resumable = (
                failure is None
                and bool(held_meta.get("task_id"))
                and not held_meta.get("follow_up_round")
            )
            # A Host code names what failed (for example an operation whose
            # outcome is unknown); keep it instead of a generic provider code.
            host_code = (
                recovery.normalize_failure_code(failure_code) if failure is None else ""
            )
            if host_code in _GENERIC_HOST_CODES:
                host_code = ""
            # The answer is only longer than one message of the model.
            cut = cause == recovery.OUTPUT_LIMIT
            limited = recovery.is_rate_limited(text=diagnostic, code=failure_code)
            asked = recovery.asked_wait(failure, diagnostic)
            plan = (
                None
                if recovery.cause_blocks_retry(cause, failure_code)
                or recovery.code_blocks_auto_retry(failure_code)
                or getattr(failure, "retries_spent", False)
                or held_meta.get("follow_up_round")
                else recovery.plan_recovery(
                    kind,
                    budget,
                    visible_output=visible,
                    side_effects=bus.attempt_side_effects or _mastery_side_effects(context),
                    resumable=resumable,
                    rate_limited=limited,
                    asked=asked,
                    goes_on=cut and (visible or bus.attempt_side_effects),
                )
            )
            logger.warning(
                "Capability %s attempt %d failed kind=%s cause=%s resumable=%s visible=%s retry=%s: %s",
                cap_name,
                budget.attempts,
                kind,
                cause or "-",
                resumable,
                visible,
                plan.reason if plan else "no",
                diagnostic[:2000],
                exc_info=failure,
            )
            if plan is not None and idle_retry_seconds + plan.delay >= deadline:
                logger.warning(
                    "Capability %s stops recovering after %.0fs without progress (limit %.0fs)",
                    cap_name,
                    idle_retry_seconds,
                    deadline,
                )
                plan = None
            if plan is not None:
                idle_retry_seconds += plan.delay
                bus.expect_rewrite(
                    held_meta.get("uncommitted_call_ids"),
                    new_run=not held_meta.get("same_run_possible"),
                    goes_on=cut,
                )
                if plan.repair:
                    changes = _repair_context_for_retry(context, diagnostic)
                    logger.info("Repaired request for %s retry: %s", cap_name, changes or "none")
                recovery.consume(budget, plan)
                await show_wait(bus, plan.delay, limited=limited)
                await asyncio.sleep(plan.delay)
                continue

            if kind == recovery.REJECTED and not cause and recovery.is_oversized_request(diagnostic):
                cause = recovery.CONTENT_TOO_LONG
            if kind == recovery.TRANSIENT and not cause and limited and idle_retry_seconds + asked >= deadline:
                cause = recovery.MODEL_LIMITED
            explicit_code = getattr(failure, "error_code", None) if failure is not None else None
            code = explicit_code if isinstance(explicit_code, str) and explicit_code else host_code
            shown = partial_seen or bool(bus.answer_text)
            public = recovery.public_failure(
                kind,
                getattr(context, "language", "en"),
                partial=shown,
                code=code,
                cause=cause,
            )
            message = public.pop("message")
            metadata: dict[str, Any] = {
                "turn_terminal": True,
                "status": "failed",
                **public,
                # Retry stays available to the learner, but a client must not
                # regenerate by itself once an action happened or text shows.
                **recovery.auto_retry_flags(
                    side_effects=bus.turn_side_effects or _mastery_side_effects(context),
                    visible_output=shown,
                    code=code or failure_code,
                ),
            }
            if held is not None:
                for key in ("task_id",):
                    if key in held_meta:
                        metadata[key] = held_meta[key]
                execution_error = held_meta.get("execution_error")
                if isinstance(execution_error, dict):
                    # Keep the correlation fields; the raw text stays in the log.
                    metadata["execution_error"] = {
                        key: execution_error[key]
                        for key in ("code", "phase", "trace_id")
                        if key in execution_error
                    }
            await bus.error(message, source=cap_name, metadata=metadata)
            raw = str(held.content or "") if held is not None else ""
            for event in tail:
                if event.type == StreamEventType.RESULT and raw:
                    event_meta = event.metadata or {}
                    if event_meta.get("response") == raw:
                        event.metadata = {**event_meta, "response": message}
                await bus.emit(event)
            return "failed", budget.attempts, {
                key: metadata[key] for key in _TERMINAL_KEYS if key in metadata
            }

    async def _publish_completion(self, context: UnifiedContext, cap_name: str) -> None:
        """Publish CAPABILITY_COMPLETE to the global EventBus."""
        try:
            bus = get_event_bus()
            agent_output, metadata = completion_event_fields(context, cap_name)
            await bus.publish(
                Event(
                    type=EventType.CAPABILITY_COMPLETE,
                    task_id=str(context.metadata.get("turn_id") or context.session_id),
                    user_input=context.user_message,
                    agent_output=agent_output,
                    metadata=metadata,
                )
            )
        except Exception:
            logger.debug("EventBus publish failed (may not be running)", exc_info=True)

    def list_tools(self) -> list[str]:
        return self._tool_registry.list_tools()

    def list_capabilities(self) -> list[str]:
        return self._cap_registry.list_capabilities()

    def get_capability_manifests(self) -> list[dict[str, Any]]:
        return self._cap_registry.get_manifests()

    def get_tool_schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        return self._tool_registry.build_openai_schemas(names)
