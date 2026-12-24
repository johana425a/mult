"""Offline checks: a provider failure never costs the learner their turn.

No network, model or packaged runtime is needed. Heavy package initialisers
(``deeptutor.services``) are replaced by path-only namespace stubs so the real
modules under test load from source; nothing else is mocked unless named.

Run:  python -m pytest tests/test_turn_recovery.py -q
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
import errno
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DT = ROOT / "upstream" / "DeepTutor"
PKG = DT / "deeptutor"


def _namespace(name: str, path: Path | None = None) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = [str(path)] if path is not None else []
    return module


def _load(name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _AnyModule(types.ModuleType):
    """Stub module whose every attribute is an identity callable."""

    def __getattr__(self, item):  # noqa: D401
        if item.startswith("__"):
            raise AttributeError(item)

        def anything(*args, **kwargs):
            return args[0] if args else None

        return anything


_STACK = ExitStack()


def setUpModule():
    _STACK.enter_context(patch.object(sys, "path", [str(DT), str(ROOT), *sys.path]))
    saved = {k: v for k, v in sys.modules.items() if k == "deeptutor" or k.startswith("deeptutor.")}
    # ExitStack unwinds in reverse: drop every stub first, then restore.
    _STACK.callback(sys.modules.update, saved)
    _STACK.callback(lambda: [sys.modules.pop(k) for k in list(sys.modules) if k.startswith("deeptutor")])
    sys.modules["deeptutor.services"] = _namespace("deeptutor.services", PKG / "services")
    sys.modules["deeptutor.services.llm"] = _namespace("deeptutor.services.llm", PKG / "services" / "llm")
    for name in ("deeptutor.services.rag", "deeptutor.services.rag.pipelines"):
        sys.modules[name] = _namespace(name)
    pageindex = types.ModuleType("deeptutor.services.rag.pipelines.pageindex")
    pageindex.validate_pageindex_oss_selection = lambda _kbs: None
    sys.modules[pageindex.__name__] = pageindex
    global recovery
    recovery = _load("deeptutor.services.llm.turn_recovery", PKG / "services" / "llm" / "turn_recovery.py")
    # Instant backoff keeps the suite fast; the schedule itself is tested below.
    global real_backoff_delay
    real_backoff_delay = recovery.backoff_delay
    _STACK.enter_context(patch.object(recovery, "backoff_delay", lambda *_a, **_k: 0.0))


def tearDownModule():
    _STACK.close()


recovery = None  # set in setUpModule


# ---------------------------------------------------------------------------
# Classification and copy
# ---------------------------------------------------------------------------


class _HTTPError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


class ClassificationTests(unittest.TestCase):
    def test_transient_failures(self):
        for exc in (
            ConnectionError("connection reset by peer"),
            TimeoutError(),
            _HTTPError("Bad gateway", 502),
            _HTTPError("Too Many Requests: rate limit", 429),
            RuntimeError("Error calling LLM: stream stalled"),
            RuntimeError("Codex connection failed [ConnectError]"),
        ):
            with self.subTest(exc=exc):
                self.assertEqual(recovery.classify_failure(exc), recovery.TRANSIENT)

    def test_invalid_request_inside_502_is_rejected_not_transient(self):
        exc = RuntimeError("InternalServerError: Error code: 502 - {'code': 'INVALID_REQUEST'}")
        self.assertEqual(recovery.classify_failure(exc), recovery.REJECTED)
        self.assertEqual(recovery.classify_failure(_HTTPError("bad tool", 400)), recovery.REJECTED)

    def test_auth_quota_and_codes(self):
        self.assertEqual(recovery.classify_failure(_HTTPError("nope", 401)), recovery.AUTH)
        self.assertEqual(recovery.classify_failure(text="Insufficient Balance", status=402), recovery.QUOTA)
        self.assertEqual(recovery.classify_failure(text="HTTP 429 quota exceeded"), recovery.QUOTA)
        self.assertEqual(recovery.classify_failure(code="ACCOUNT_SIGN_IN_REQUIRED"), recovery.AUTH)
        self.assertEqual(recovery.classify_failure(code="ECONNRESET"), recovery.TRANSIENT)
        self.assertEqual(recovery.classify_failure(asyncio.CancelledError()), recovery.CANCELLED)
        self.assertEqual(recovery.classify_failure(ValueError("bug")), recovery.OTHER)

    def test_learner_copy_is_calm_localized_and_retryable(self):
        raw = "Error code: 502 - {'error': {'code': 'INVALID_REQUEST', 'message': 'sk-secret'}}"
        for language in ("en", "zh-CN", "ja"):
            failure = recovery.public_failure(recovery.classify_failure(text=raw), language)
            self.assertTrue(failure["retryable"])
            self.assertNotIn("INVALID", failure["message"])
            self.assertNotIn("502", failure["message"])
            self.assertTrue(recovery.is_learner_safe(failure["message"]))
        self.assertIn("重试", recovery.learner_message(recovery.TRANSIENT, "zh"))
        self.assertIn("Retry", recovery.learner_message(recovery.TRANSIENT, "en"))
        self.assertNotEqual(
            recovery.learner_message(recovery.TRANSIENT, "en", partial=True),
            recovery.learner_message(recovery.TRANSIENT, "en"),
        )

    def test_sanitize_terminal_error_strips_raw_text(self):
        content, meta, changed = recovery.sanitize_terminal_error(
            "HTTP 400 invalid_request_error: tool_call_id call_9 missing",
            {
                "turn_terminal": True,
                "status": "failed",
                "error_code": "SERVER",
                "retryable": False,
                "execution_error": {"code": "SERVER", "message": "raw", "trace_id": "t"},
            },
            "zh",
        )
        self.assertTrue(changed)
        self.assertTrue(recovery.is_learner_safe(content))
        self.assertEqual(meta["retryable"], True)
        self.assertEqual(meta["execution_error"], {"code": "SERVER", "trace_id": "t"})
        # Idempotent, and a cancellation is untouched.
        again = recovery.sanitize_terminal_error(content, meta, "zh")
        self.assertFalse(again[2])
        stopped = recovery.sanitize_terminal_error("Turn cancelled", {"status": "cancelled"}, "en")
        self.assertEqual(stopped[0], "Turn cancelled")

    def test_account_problems_reach_the_client_with_one_code(self):
        # The Host and every provider name them differently; the web app knows these two.
        for code, kind, expected in (
            ("AUTH", recovery.AUTH, "account_sign_in_required"),
            ("INVALID_CREDENTIAL", recovery.AUTH, "account_sign_in_required"),
            ("QUOTA", recovery.QUOTA, "model_rate_or_quota_limit"),
        ):
            self.assertEqual(recovery.public_failure(kind, "zh", code=code)["error_code"], expected)
        self.assertEqual(recovery.classify_failure(code="AUTH"), recovery.AUTH)
        self.assertEqual(recovery.classify_failure(text="invalid x-api-key"), recovery.AUTH)
        # Other codes say what failed and stay.
        self.assertEqual(recovery.public_failure(recovery.OTHER, code="process_timeout")["error_code"], "process_timeout")
        _, meta, _ = recovery.sanitize_terminal_error("Insufficient Balance", {"error_code": "QUOTA"}, "en")
        self.assertEqual(meta["error_code"], "model_rate_or_quota_limit")

    def test_a_missing_model_and_a_too_long_message_have_their_own_guidance(self):
        for code, expected, retryable in (
            ("CONTEXT_WINDOW_EXCEEDED", recovery.CONTENT_TOO_LONG, False),
            ("model_not_found", recovery.MODEL_NOT_FOUND, True),
            ("model_selection_unavailable", recovery.MODEL_REQUIRED, True),
            ("model_not_allowed", recovery.MODEL_REQUIRED, True),
            ("model_tools_unsupported", recovery.TOOLS_UNSUPPORTED, True),
            ("model_vision_unsupported", recovery.IMAGE_UNSUPPORTED_CODE, True),
        ):
            cause = recovery.cause_of(code=code)
            self.assertEqual(cause, expected)
            for language in ("en", "zh", "ja"):
                failure = recovery.public_failure(recovery.OTHER, language, cause=cause)
                self.assertEqual((failure["cause_code"], failure["retryable"]), (expected, retryable))
        for text in ("The model `x-1.5` does not exist or you do not have access to it.", "Model Not Exist",
                     "模型不存在，请检查模型代码。", "models/x is not found for API version v1"):
            self.assertTrue(recovery.is_missing_model(text) or "models/" in text, text)
        self.assertFalse(recovery.is_missing_model("tool_use ids were found without tool_result blocks"))
        self.assertTrue(recovery.is_oversized_request("maximum context length is 8192 tokens"))
        self.assertFalse(recovery.is_oversized_request("image too large"))

    def test_a_full_disk_is_known_by_every_name_it_has(self):
        def failure(kind, **marks):
            exc = kind("unable to write")
            for name, value in marks.items():
                setattr(exc, name, value)
            return exc

        for exc in (failure(OSError, errno=errno.ENOSPC), failure(OSError, winerror=112), failure(OSError, winerror=39),
                    failure(sqlite3.OperationalError, sqlite_errorname="SQLITE_FULL"),
                    # In WAL mode already a read fails like this.
                    failure(sqlite3.OperationalError, sqlite_errorname="SQLITE_IOERR_SHMSIZE")):
            self.assertEqual(recovery.cause_of(exc), "disk_full")
        # The Host names it like Node does.
        self.assertEqual(recovery.cause_of(text="ENOSPC: no space left on device, write"), "disk_full")
        for exc in (failure(OSError, errno=errno.EACCES), failure(sqlite3.OperationalError, sqlite_errorname="SQLITE_IOERR_READ"),
                    failure(sqlite3.OperationalError, sqlite_errorname="SQLITE_BUSY")):
            self.assertEqual(recovery.cause_of(exc), "")

    def test_a_refused_request_rate_waits_longer(self):
        for text in ("HTTP 429", "Too Many Requests", "The model service is busy. Wait a moment and try again."):
            self.assertTrue(recovery.is_rate_limited(text=text), text)
        self.assertFalse(recovery.is_rate_limited(text="connection reset"))
        waits = range(recovery.MAX_TRANSIENT_RETRIES)
        # A limit per minute is over before the last attempt, also when it was met at its start.
        self.assertGreaterEqual(sum(real_backoff_delay(n, rate_limited=True) for n in waits), 60)
        # A network that comes back after sleep, or a service that was overloaded for a moment.
        self.assertTrue(12 <= sum(real_backoff_delay(n) for n in waits) <= 20)

    def test_recovery_plan_is_bounded(self):
        budget = recovery.RecoveryBudget()
        seen = []
        while True:
            plan = recovery.plan_recovery(
                recovery.TRANSIENT, budget, visible_output=False, side_effects=False, resumable=False
            )
            if plan is None:
                break
            seen.append(plan.reason)
            recovery.consume(budget, plan)
        self.assertEqual(seen, ["transient"] * 3)
        self.assertIsNone(
            recovery.plan_recovery(
                recovery.TRANSIENT,
                recovery.RecoveryBudget(),
                visible_output=True,
                side_effects=False,
                resumable=False,
            )
        )
        self.assertTrue(
            recovery.plan_recovery(
                recovery.REJECTED,
                recovery.RecoveryBudget(),
                visible_output=False,
                side_effects=False,
                resumable=False,
            ).repair
        )
        self.assertIsNone(
            recovery.plan_recovery(
                recovery.AUTH, recovery.RecoveryBudget(), visible_output=False, side_effects=False, resumable=True
            )
        )


class RepairTests(unittest.TestCase):
    def test_orphan_and_unanswered_tool_calls_are_removed(self):
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "tool", "tool_call_id": "lost", "content": "orphan"},
            {"role": "user", "content": "q1"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "a", "type": "function", "function": {"name": "read", "arguments": "{bad"}},
                    {"id": "b", "type": "function", "function": {"name": "read", "arguments": "{}"}},
                ],
            },
            {"role": "tool", "tool_call_id": "a", "content": ""},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": ""},
            {"role": "user", "content": "q2"},
        ]
        repaired, changes = recovery.repair_messages(messages)
        roles = [m["role"] for m in repaired]
        self.assertEqual(roles, ["system", "user", "assistant", "tool", "assistant", "user"])
        self.assertEqual([c["id"] for c in repaired[2]["tool_calls"]], ["a"])
        self.assertEqual(repaired[2]["tool_calls"][0]["function"]["arguments"], "{}")
        self.assertEqual(repaired[3]["content"], "(no output)")
        self.assertEqual(repaired[-1]["content"], "q2")
        for change in (
            "dropped_orphan_tool_result",
            "dropped_unanswered_tool_call",
            "repaired_tool_arguments",
            "dropped_empty_message",
        ):
            self.assertIn(change, changes)
        # The caller's list is never mutated.
        self.assertEqual(messages[1]["role"], "tool")

    def test_successive_users_merge_and_images_drop_on_request(self):
        messages = [
            {"role": "user", "content": [{"type": "text", "text": "see"}, {"type": "image_url", "image_url": {"url": "x"}}]},
            {"role": "user", "content": "and this"},
        ]
        repaired, changes = recovery.repair_messages(messages, drop_images=True)
        self.assertEqual(len(repaired), 1)
        self.assertNotIn("image_url", json.dumps(repaired))
        self.assertIn("dropped_images", changes)
        self.assertIn("merged_successive_messages", changes)

    def test_history_trim_starts_at_a_user_turn(self):
        messages = [{"role": "system", "content": "s"}]
        for index in range(30):
            messages.append({"role": "user", "content": f"u{index} " + "x" * 200})
            messages.append(
                {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{index}", "function": {"name": "f", "arguments": "{}"}}]}
            )
            messages.append({"role": "tool", "tool_call_id": f"c{index}", "content": "r" * 200})
        repaired, changes = recovery.repair_messages(messages, max_chars=2000)
        self.assertIn("trimmed_history", changes)
        self.assertEqual(repaired[0]["role"], "system")
        self.assertEqual(repaired[1]["role"], "user")
        self.assertLess(recovery.total_chars(repaired), recovery.total_chars(messages))

    def test_repair_request_drops_reasoning_only_when_named(self):
        kwargs = {
            "messages": [{"role": "user", "content": "hi"}],
            "reasoning_effort": "high",
            "extra_body": {"thinking": {"type": "enabled"}, "keep": 1},
        }
        same, changes = recovery.repair_request(kwargs, "HTTP 400 bad request")
        self.assertEqual(changes, [])
        self.assertEqual(same["reasoning_effort"], "high")
        fixed, changes = recovery.repair_request(kwargs, "400: reasoning_effort is not supported")
        self.assertIn("dropped_reasoning_params", changes)
        self.assertIsNone(fixed["reasoning_effort"])
        self.assertEqual(fixed["extra_body"], {"keep": 1})


# ---------------------------------------------------------------------------
# Orchestrator: recovery inside the turn
# ---------------------------------------------------------------------------


class _Registry:
    def __init__(self, capability):
        self.capability = capability

    def get(self, name):
        return self.capability

    def list_capabilities(self):
        return ["chat"]

    def get_manifests(self):
        return []


class _Capability:
    """Runs one scripted step per attempt."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = 0

    async def run(self, context, bus):
        step = self.steps[min(self.calls, len(self.steps) - 1)]
        self.calls += 1
        await step(context, bus)


async def _answer(text):
    async def step(context, bus):
        await bus.content(text, source="chat")

    return step


def _raise(exc):
    async def step(context, bus):
        raise exc

    return step


def _say(text):
    async def step(context, bus):
        await bus.content(text, source="chat")

    return step


def _host_failure(raw, *, before="", status="failed", code="SERVER"):
    async def step(context, bus):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        if before:
            await bus.content(before, source="chat")
        await bus.emit(
            StreamEvent(
                type=StreamEventType.ERROR,
                source="chat",
                content=raw,
                metadata={
                    "turn_terminal": True,
                    "status": status,
                    "error_code": code,
                    "retryable": False,
                    "task_id": "task-1",
                    "execution_error": {"code": code, "message": raw, "trace_id": "tr"},
                },
            )
        )
        await bus.result({"response": raw, "completed": False}, source="chat")

    return step


class OrchestratorRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, capability, **context_fields):
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.orchestrator import ChatOrchestrator

        context = UnifiedContext(session_id="s", user_message="q", **context_fields)
        context.metadata["turn_id"] = "turn-1"
        orchestrator = ChatOrchestrator(capability_registry=_Registry(capability))
        events = [event async for event in orchestrator.handle(context)]
        return context, events

    @staticmethod
    def _of(events, kind):
        return [event for event in events if event.type.value == kind]

    async def test_transient_failure_retries_invisibly(self):
        capability = _Capability(_raise(ConnectionError("connection reset")), _say("Hello"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 2)
        self.assertEqual(self._of(events, "error"), [])
        self.assertEqual("".join(e.content for e in self._of(events, "content")), "Hello")
        done = self._of(events, "done")[-1]
        self.assertEqual((done.metadata["status"], done.metadata["attempts"]), ("completed", 2))

    async def test_transient_retries_are_bounded_then_calm_and_retryable(self):
        capability = _Capability(_raise(ConnectionError("Bearer sk-secretvalue123456 reset")))
        _, events = await self._run(capability, language="zh")
        self.assertEqual(capability.calls, 4)
        errors = self._of(events, "error")
        self.assertEqual(len(errors), 1)
        self.assertTrue(recovery.is_learner_safe(errors[0].content))
        self.assertIn("重试", errors[0].content)
        self.assertNotIn("sk-", json.dumps([e.to_dict() for e in events], default=str))
        done = self._of(events, "done")[-1]
        self.assertEqual(done.metadata["status"], "failed")
        self.assertTrue(done.metadata["retryable"])
        self.assertEqual(done.metadata["error_code"], "provider_unavailable")

    async def test_provider_rejected_repairs_request_once_then_stays_retryable(self):
        raw = "InternalServerError: Error code: 502 - {'code': 'INVALID_REQUEST', 'message': 'tool_call_id'}"
        capability = _Capability(_raise(RuntimeError(raw)))
        history = [
            {"role": "tool", "tool_call_id": "x", "content": "orphan"},
            {"role": "user", "content": "q0", "_provider_response_state": {"id": "r"}},
            {"role": "assistant", "content": "a0"},
        ]
        context, events = await self._run(capability, conversation_history=history, language="en")
        self.assertEqual(capability.calls, 2)  # one repaired retry, no loop
        self.assertIsNone(context.runtime.model_history)
        self.assertEqual([m["role"] for m in context.conversation_history], ["user", "assistant"])
        self.assertNotIn("_provider_response_state", context.conversation_history[0])
        error = self._of(events, "error")[-1]
        self.assertTrue(recovery.is_learner_safe(error.content))
        self.assertTrue(error.metadata["retryable"])
        self.assertEqual(error.metadata["error_code"], "provider_rejected")
        self.assertNotIn("INVALID_REQUEST", error.content)

    async def test_rejected_then_repaired_request_succeeds(self):
        capability = _Capability(_raise(_HTTPError("messages: tool_call_id not found", 400)), _say("fixed"))
        _, events = await self._run(capability, conversation_history=[{"role": "user", "content": "q"}])
        self.assertEqual(self._of(events, "error"), [])
        self.assertEqual("".join(e.content for e in self._of(events, "content")), "fixed")

    async def test_host_terminal_error_is_held_and_resumed(self):
        capability = _Capability(_host_failure("HTTP 502 Bad Gateway"), _say("done"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 2)
        self.assertEqual(self._of(events, "error"), [])
        # The failed attempt's RESULT carrying raw text never reached the stream.
        self.assertFalse(any("Bad Gateway" in json.dumps(e.metadata, default=str) for e in events))

    async def test_resumed_host_attempt_does_not_repeat_visible_text(self):
        async def continuation(context, bus):
            for chunk in ("The answer", " is", " 42."):
                await bus.content(chunk, source="chat")

        capability = _Capability(_host_failure("socket hang up", before="The answer is"), continuation)
        _, events = await self._run(capability)
        self.assertEqual("".join(e.content for e in self._of(events, "content")), "The answer is 42.")
        self.assertEqual(self._of(events, "error"), [])

    @staticmethod
    def _round(call_id, *chunks, then=None, same_run=False):
        """One Host message, streamed in chunks; ``then`` names a tool or a failure."""
        async def step(context, bus):
            meta = {"call_id": call_id, "call_kind": "agent_loop_round"}
            for chunk in chunks:
                await bus.content(chunk, source="chat", metadata=dict(meta))
            if then == "tool":
                await bus.tool_call("read", {}, source="chat")
            elif then == "fail":
                from deeptutor.core.stream import StreamEvent, StreamEventType

                await bus.emit(StreamEvent(
                    type=StreamEventType.ERROR, source="chat", content="HTTP 502",
                    metadata={"turn_terminal": True, "status": "failed", "error_code": "SERVER",
                              "task_id": "task-1", "uncommitted_call_ids": [call_id] if chunks else [],
                              "same_run_possible": same_run}))

        return step

    @staticmethod
    def _sequence(*steps):
        async def run(context, bus):
            for step in steps:
                await step(context, bus)

        return run

    def _shown(self, events):
        """The reply by the renderer's and the store's rule for retracted calls."""
        retracted = {e.metadata.get("call_id") for e in events if e.type.value == "progress"
                     and e.metadata.get("trace_kind") == "call_status"
                     and e.metadata.get("answer_visible") is False}
        return "".join(e.content for e in self._of(events, "content")
                       if e.metadata.get("call_id") not in retracted)

    async def test_a_resumed_task_replaces_the_message_the_failure_cut_off(self):
        # The Host resumes after its last saved step, so the model writes the
        # interrupted message again, usually in other words.
        lead = self._round("s1", "Let me read your notes.", then="tool")
        cases = {
            "same words": (["Km is ", "the half-saturation constant."],
                           "Let me read your notes.\nKm is the half-saturation constant."),
            "other words": (["Km", " means half of Vmax."],
                            "Let me read your notes.\n\nKm means half of Vmax."),
            "shorter": (["Km is"], "Let me read your notes.\n\nKm is"),
        }
        for name, (chunks, expected) in cases.items():
            with self.subTest(name):
                capability = _Capability(
                    self._sequence(lead, self._round("s2", "\nKm is the", then="fail")),
                    self._round("s3", *chunks))
                _, events = await self._run(capability)
                self.assertEqual(self._shown(events), expected)
                self.assertEqual(self._of(events, "error"), [])

    async def test_a_message_cut_off_twice_is_shown_once(self):
        capability = _Capability(
            self._round("a", "Km is the", then="fail"),
            self._round("b", "Km is the half", then="fail"),
            self._round("c", "Half of Vmax defines Km."))
        _, events = await self._run(capability)
        self.assertEqual(self._shown(events), "Half of Vmax defines Km.")

    async def test_a_retry_without_text_leaves_what_was_already_read(self):
        capability = _Capability(self._round("a", "Km is the", then="fail"), self._round("b", then="fail"))
        _, events = await self._run(capability)
        self.assertEqual(self._shown(events), "Km is the")
        self.assertTrue(self._of(events, "error")[-1].metadata["partial_response"])
        # ... and the last attempt can still replace it.
        capability = _Capability(self._round("a", "Km is the", then="fail"), self._round("b", then="fail"),
                                 self._round("c", "It equals 2 mM."))
        _, events = await self._run(capability)
        self.assertEqual(self._shown(events), "It equals 2 mM.")

    async def test_reattaching_to_the_same_run_keeps_its_messages(self):
        first = self._sequence(self._round("s1", "Let me read.", then="tool"),
                               self._round("s2", "\nKm is the", then="fail", same_run=True))
        again = self._sequence(self._round("s1", "Let me read.", then="tool"),
                               self._round("s2", "\nKm is the", " half-saturation constant."))
        _, events = await self._run(_Capability(first, again))
        self.assertEqual(self._shown(events), "Let me read.\nKm is the half-saturation constant.")

    async def test_a_message_the_attempt_took_back_is_not_compared_with_the_retry(self):
        async def retract(context, bus):
            await bus.progress("", source="chat", metadata={
                "call_id": "a", "trace_kind": "call_status", "call_state": "complete", "answer_visible": False})

        capability = _Capability(
            self._sequence(self._round("a", "Km was wr"), retract, self._round("b", "Km is the", then="fail")),
            self._round("c", "Km is the constant."))
        _, events = await self._run(capability)
        self.assertEqual(self._shown(events), "Km is the constant.")

    async def test_an_earlier_picture_does_not_stop_a_model_that_cannot_see_it(self):
        from deeptutor.core.context import Attachment, TurnRuntimeContext

        refused = _host_failure("MODEL_VISION_UNSUPPORTED: The selected model does not read pictures.", code="PI_AI_ERROR")
        for own in (False, True):
            with self.subTest(own=own):
                seen = []

                async def answer(context, bus):
                    seen.append([item.id for item in context.attachments])
                    await _say("Hello")(context, bus)

                capability = _Capability(refused, answer)
                with patch("integration.model_image_verification.note_refused_picture") as noted:
                    _, events = await self._run(
                        capability,
                        language="zh",
                        attachments=[Attachment(type="image", id="photo"), Attachment(type="file", id="notes")],
                        runtime=TurnRuntimeContext(asks_about_picture=own),
                    )
                noted.assert_called_once_with()
                if own:
                    # The learner asks about this very picture: say what is wrong.
                    self.assertEqual((capability.calls, seen), (1, []))
                    error = self._of(events, "error")[-1]
                    self.assertEqual(error.metadata["error_code"], "image_input_unsupported")
                    self.assertIn("图片", error.content)
                else:
                    self.assertEqual(seen, [["notes"]])
                    self.assertEqual(self._of(events, "error"), [])

    async def test_a_model_that_calls_no_tools_is_named(self):
        capability = _Capability(_host_failure("MODEL_TOOLS_UNSUPPORTED: The selected model does not support tools, which a conversation needs.", code="PI_AI_ERROR"))
        _, events = await self._run(capability, language="zh")
        self.assertEqual(capability.calls, 1)
        error = self._of(events, "error")[-1]
        self.assertEqual(error.metadata["error_code"], "model_tools_unsupported")
        self.assertIn("工具", error.content)

    async def test_partial_native_answer_is_kept_not_duplicated(self):
        class Interrupted(Exception):
            partial_response = True
            error_code = "provider_transport"
            retryable = True

        async def partial(context, bus):
            await bus.content("Half an ans", source="chat")
            raise Interrupted("stream cut")

        capability = _Capability(partial, _say("SHOULD NOT RUN"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        self.assertEqual("".join(e.content for e in self._of(events, "content")), "Half an ans")
        error = self._of(events, "error")[-1]
        self.assertEqual(error.content, recovery.learner_message(recovery.TRANSIENT, "en", partial=True))
        self.assertTrue(error.metadata["retryable"])
        self.assertTrue(error.metadata["partial_response"])

    async def test_mastery_side_effects_block_replay(self):
        from deeptutor.core.context import UnifiedContext

        capability = _Capability(_raise(ConnectionError("reset")), _say("again"))
        context = UnifiedContext(session_id="s", user_message="q")
        context.metadata["turn_id"] = "turn-2"
        context.extension("mastery")["card_posted"] = True
        from deeptutor.runtime.orchestrator import ChatOrchestrator

        events = [e async for e in ChatOrchestrator(capability_registry=_Registry(capability)).handle(context)]
        self.assertEqual(capability.calls, 1)
        self.assertTrue(self._of(events, "error")[-1].metadata["retryable"])

    async def test_cancelled_host_task_is_not_retried(self):
        capability = _Capability(_host_failure("Execution stopped.", status="cancelled", code="cancelled"), _say("x"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        done = self._of(events, "done")[-1]
        self.assertEqual(done.metadata["status"], "cancelled")

    async def test_auth_failure_asks_to_reconnect_without_retrying(self):
        capability = _Capability(_raise(_HTTPError("Unauthorized", 401)), _say("x"))
        _, events = await self._run(capability, language="zh")
        self.assertEqual(capability.calls, 1)
        error = self._of(events, "error")[-1]
        self.assertEqual(error.content, recovery.learner_message(recovery.AUTH, "zh"))
        self.assertTrue(error.metadata["retryable"])

    # -- a regenerate must never repeat an action --------------------------

    def _assert_no_auto_retry(self, events, *, side_effects):
        error = self._of(events, "error")[-1]
        done = self._of(events, "done")[-1]
        for meta in (error.metadata, done.metadata):
            self.assertIs(meta["retryable"], True, meta)  # the learner may still press Retry
            self.assertIs(meta["auto_retry"], False, meta)
            self.assertIs(meta["side_effects"], side_effects, meta)
        self.assertEqual(done.metadata["status"], "failed")
        return error, done

    async def test_a_message_the_model_cannot_read_says_so(self):
        capability = _Capability(_host_failure("prompt is too long: 250000 tokens > 131072 maximum", code="INVALID_REQUEST"))
        _, events = await self._run(capability, language="zh")
        error = self._of(events, "error")[-1]
        self.assertEqual((error.metadata["cause_code"], error.metadata["retryable"]), (recovery.CONTENT_TOO_LONG, False))
        self.assertIn("分成几段", error.content)

    async def test_a_generic_adapter_code_is_not_shown_to_the_client(self):
        capability = _Capability(_host_failure("The model service is busy. Wait a moment and try again.", code="PI_AI_ERROR"))
        slept = []

        async def sleep(seconds):
            slept.append(seconds)

        with patch.object(recovery, "backoff_delay", real_backoff_delay), \
                patch("deeptutor.runtime.orchestrator.asyncio.sleep", sleep):
            _, events = await self._run(capability)
        self.assertEqual(self._of(events, "error")[-1].metadata["error_code"], "provider_unavailable")
        self.assertGreaterEqual(sum(slept), 30)

    async def test_tool_side_effect_blocks_retry_and_marks_no_auto_retry(self):
        async def write_then_drop(context, bus):
            await bus.tool_call("shell", {"cmd": "touch notes.md"}, source="chat")
            await bus.tool_result("shell", "ok", source="chat")
            raise ConnectionError("connection reset")

        capability = _Capability(write_then_drop, _say("SHOULD NOT RUN"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        self.assertEqual(len(self._of(events, "tool_call")), 1)
        error, _ = self._assert_no_auto_retry(events, side_effects=True)
        self.assertEqual(error.metadata["error_code"], "provider_unavailable")

    async def test_visible_text_blocks_auto_retry_without_claiming_an_action(self):
        async def partial(context, bus):
            await bus.content("Half an answer", source="chat")
            raise ConnectionError("connection reset")

        capability = _Capability(partial, _say("SHOULD NOT RUN"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        self._assert_no_auto_retry(events, side_effects=False)

    async def test_mastery_card_side_effect_marks_no_auto_retry(self):
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.orchestrator import ChatOrchestrator

        capability = _Capability(_raise(ConnectionError("reset")), _say("again"))
        context = UnifiedContext(session_id="s", user_message="q")
        context.metadata["turn_id"] = "turn-3"
        context.extension("mastery")["card_posted"] = True
        events = [e async for e in ChatOrchestrator(capability_registry=_Registry(capability)).handle(context)]
        self._assert_no_auto_retry(events, side_effects=True)

    async def test_clean_failure_keeps_auto_retry_unset(self):
        capability = _Capability(_raise(ConnectionError("reset")))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 4)
        done = self._of(events, "done")[-1]
        self.assertNotIn("auto_retry", done.metadata)
        self.assertNotIn("auto_retry", self._of(events, "error")[-1].metadata)

    async def test_host_operation_outcome_uncertain_keeps_its_code_and_is_not_resumed(self):
        capability = _Capability(
            _host_failure(
                "This operation may have changed files before execution stopped.",
                code="OPERATION_OUTCOME_UNCERTAIN",
            ),
            _say("SHOULD NOT RUN"),
        )
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        error, done = self._assert_no_auto_retry(events, side_effects=True)
        self.assertEqual(error.metadata["error_code"], "operation_outcome_uncertain")
        self.assertEqual(done.metadata["error_code"], "operation_outcome_uncertain")
        self.assertTrue(recovery.is_learner_safe(error.content))

    @staticmethod
    def _cut(text):
        return _host_failure("too long", before=text, code="MODEL_OUTPUT_LIMIT")

    async def _answer(self, *steps):
        capability = _Capability(*steps)
        _, events = await self._run(capability)
        return "".join(event.content for event in self._of(events, "content")), capability.calls, events

    async def test_an_answer_longer_than_one_message_has_no_seam(self):
        async def check(whole, *steps):
            answer, calls, events = await self._answer(*steps)
            self.assertEqual(answer, whole)
            self.assertEqual((calls, self._of(events, "error")), (len(steps), []))
            self.assertEqual([event.metadata["status"] for event in self._of(events, "done")], ["completed"])

        code = "看代码：\n\n```python\ndef f(x):\n    return"
        for pieces, whole in (
            (["线粒体的内膜上有", "电子传递链，它产生 ATP。"], "线粒体的内膜上有电子传递链，它产生 ATP。"),
            # The model repeats its last words, or opens the block a second time.
            (["线粒体的内膜上有许多", "内膜上有许多折叠，叫作嵴。"], "线粒体的内膜上有许多折叠，叫作嵴。"),
            # The same few letters, or a row of zeros, are no repetition.
            (["它有许多", "许多小的折叠，叫作嵴。"], "它有许多许多小的折叠，叫作嵴。"),
            (["答案是 1000000000", "0000000000，后面没有了。"], "答案是 10000000000000000000，后面没有了。"),
            (["线粒体是能量工厂，内膜上有许多", "能量工厂，内膜上有许多折叠，叫作嵴。"], "线粒体是能量工厂，内膜上有许多折叠，叫作嵴。"),
            ([code, "```python\n x + 1\n```\n\n就是这样。"], code + " x + 1\n```\n\n就是这样。"),
            ([code, " x\n```\n\n就是这样。"], code + " x\n```\n\n就是这样。"),
            # A new part keeps its own line, and a short last piece is not lost.
            (["第一部分讲完了。", "## 第二部分\n\n合成 ATP。"], "第一部分讲完了。\n\n## 第二部分\n\n合成 ATP。"),
            (["1. 膜。", "2. 核糖体，它合成蛋白质。"], "1. 膜。\n2. 核糖体，它合成蛋白质。"),
            (["一共有 1", "2. 接着讲核糖体。"], "一共有 12. 接着讲核糖体。"),
            (["它", "它是一个细胞器，合成蛋白质。"], "它它是一个细胞器，合成蛋白质。"),
            (["一，二，三，", "四，", "五，", "六。"], "一，二，三，四，五，六。"),
        ):
            await check(whole, *map(self._cut, pieces[:-1]), _say(pieces[-1]))

        # The last fragment occurs earlier in the answer, not at the cut.
        # Completed sentences and identical lines are part of the transcript.
        for left, right in (
            ("出発地は青い森駅の北口。到着地は", "青い森駅"),
            ("全名是海风观测站南门。简称是", "海风观测"),
            ("Old title: Bluebird Chronicles. New title: ", "Bluebird"),
            ("太鼓を鳴らそう。", "太鼓を鳴らそう。これで二回。"),
            ("报数两遍。风从东来。", "风从东来。结束。"),
            ("```python\nprint(37)\n", "print(37)\n```"),
            ("| 色 | 数 |\n| --- | --- |\n| 黄 | 3 |\n", "| 黄 | 3 |\n| 青 | 6 |"),
            ("温度记录为 ", "- 5 ℃，请保留符号。"),
            ("符号表示 ", "> 1 的值。"),
        ):
            with self.subTest(left=left, right=right):
                await check(left + right, self._cut(left), _say(right))

        async def station_at_limit(context, bus):
            for fragment in ("青", "い森", "駅"):
                await bus.content(fragment, source="chat")
            await self._cut("")(context, bus)

        first = "甲便の到着地は青い森駅北口。乙便の到着地は"
        await check(first + "青い森駅南口。", self._cut(first), station_at_limit, _say("南口。"))

        # Vary only where the model reaches the limit in each original.
        for whole in (
            "| 色 | 数量 |\n| --- | --- |\n| 青 | 12 |\n| 黄 | 13 |",
            "绝对值 $|a - b| + 2$ 非负。",
            '```py\nprint("A")\nprint("A")\n```',
        ):
            for at in range(1, len(whole)):
                with self.subTest(whole=whole, at=at):
                    await check(whole, self._cut(whole[:at]), _say(whole[at:]))

    async def test_an_answer_without_end_stops_with_what_to_do(self):
        answer, calls, events = await self._answer(*(self._cut(f"第{number}段很长的内容。") for number in range(9)))
        self.assertEqual((calls, answer), (4, "".join(f"第{number}段很长的内容。" for number in range(4))))
        error, _ = self._assert_no_auto_retry(events, side_effects=False)
        self.assertEqual((error.metadata["cause_code"], error.metadata["retryable"]), ("model_output_limit", True))

    async def test_a_dropped_connection_between_two_pieces_leaves_no_seam(self):
        answer, calls, _ = await self._answer(
            self._cut("线粒体的内膜上有"), _raise(ConnectionError("reset")), _say("电子传递链，它产生 ATP。"))
        self.assertEqual((answer, calls), ("线粒体的内膜上有电子传递链，它产生 ATP。", 3))

    async def test_a_model_that_sends_nothing_is_asked_again_and_then_named(self):
        _, calls, events = await self._answer(*[_host_failure("no content", code="EMPTY_RESPONSE")] * 4)
        self.assertEqual((calls, self._of(events, "error")[-1].metadata["cause_code"]), (4, "empty_response"))
        answer, _, _ = await self._answer(_host_failure("no content", code="EMPTY_RESPONSE"), _say("ATP"))
        self.assertEqual(answer, "ATP")

    async def test_specific_host_code_survives_a_spent_resume(self):
        capability = _Capability(
            _host_failure("worker exited", code="MODEL_OUTPUT_LIMIT"),
            _host_failure("worker exited", code="MODEL_OUTPUT_LIMIT"),
        )
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 2)  # one resume of the durable task
        self.assertEqual(self._of(events, "error")[-1].metadata["error_code"], "model_output_limit")

    async def test_failed_follow_up_round_is_never_rerun(self):
        async def follow_up_failure(context, bus):
            from deeptutor.core.stream import StreamEvent, StreamEventType

            await bus.emit(StreamEvent(
                type=StreamEventType.ERROR, source="chat", content="socket hang up",
                metadata={"turn_terminal": True, "status": "failed", "error_code": "SERVER",
                          "retryable": False, "task_id": "task-2", "harness_round": 1,
                          "follow_up_round": True},
            ))

        # Rerunning the capability would start again from round 0 and replay it.
        capability = _Capability(follow_up_failure, _say("REPLAYED ROUND 0"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        self.assertNotIn("REPLAYED", "".join(e.content for e in self._of(events, "content")))
        error = self._of(events, "error")[-1]
        self.assertTrue(recovery.is_learner_safe(error.content))
        self.assertTrue(error.metadata["retryable"])

    async def test_failed_follow_up_round_after_round_zero_tools_ends_without_replay(self):
        async def round_zero_tools_then_follow_up_failure(context, bus):
            from deeptutor.core.stream import StreamEvent, StreamEventType

            await bus.tool_call("read", {"path": "a.md"}, source="chat")
            await bus.tool_result("read", "ok", source="chat")
            await bus.emit(StreamEvent(
                type=StreamEventType.ERROR, source="chat", content="socket hang up",
                metadata={"turn_terminal": True, "status": "failed", "error_code": "SERVER",
                          "retryable": False, "task_id": "task-2", "follow_up_round": True},
            ))

        capability = _Capability(round_zero_tools_then_follow_up_failure, _say("REPLAYED"))
        _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        self.assertEqual(len(self._of(events, "tool_call")), 1)
        self._assert_no_auto_retry(events, side_effects=True)

    async def test_recovery_bug_still_ends_failed_with_one_calm_error(self):
        from deeptutor.runtime import orchestrator as orchestrator_module

        def broken_repair(*_a, **_k):
            raise RuntimeError("repair exploded: sk-secret")

        capability = _Capability(_raise(_HTTPError("messages: tool_call_id not found", 400)), _say("x"))
        with patch.object(orchestrator_module, "_repair_context_for_retry", broken_repair):
            _, events = await self._run(capability)
        errors = [e for e in self._of(events, "error") if e.metadata.get("turn_terminal")]
        self.assertEqual(len(errors), 1)
        self.assertTrue(recovery.is_learner_safe(errors[0].content))
        self.assertTrue(errors[0].metadata["retryable"])
        done = self._of(events, "done")[-1]
        self.assertEqual(done.metadata["status"], "failed")
        self.assertTrue(done.metadata["retryable"])
        self.assertNotIn("sk-", json.dumps([e.to_dict() for e in events], default=str))

    async def test_the_learner_hears_how_long_a_wait_takes(self):
        def waits(events):
            return [(e.metadata["seconds"], e.metadata["limited"]) for e in self._of(events, "progress")
                    if e.metadata.get("trace_kind") == "service_wait"]

        slept = []

        async def sleep(seconds, *_):
            slept.append(seconds)

        async def a_tool_that_waits(context, bus):
            from deeptutor.services.llm.patience import say_wait
            await say_wait(12, limited=True)
            await say_wait(0.6, limited=False)  # Over before anybody has read it.
            await _say("Hello")(context, bus)

        limit = "The model service is busy. Try again in 45s."
        with patch("deeptutor.runtime.orchestrator.asyncio.sleep", sleep):
            # In a header, in the words of the Host, and none at all.
            refused = _HTTPError("HTTP 429", 429)
            refused.retry_after = "31"
            capability = _Capability(_raise(refused), _host_failure(limit), _raise(ConnectionError("connection reset")), _say("Hello"))
            _, events = await self._run(capability)
            self.assertEqual((capability.calls, slept), (4, [31.0, 45.0, 0.0]))
            self.assertEqual(waits(events), [(31.0, True), (45.0, True)])
            # Longer than a turn waits: the learner hears it at once.
            slept.clear()
            capability = _Capability(_host_failure("The model service is busy. Try again in 600s."), _say("never"))
            _, events = await self._run(capability)
            self.assertEqual((capability.calls, slept, waits(events)), (1, [], []))
            self.assertEqual(self._of(events, "done")[-1].metadata["cause_code"], "model_limited_for_minutes")
            self.assertIn("several minutes", self._of(events, "error")[0].content)
            _, events = await self._run(_Capability(a_tool_that_waits))
            self.assertEqual(waits(events), [(12, True)])

    async def test_retry_deadline_stops_further_attempts(self):
        async def slow_failure(context, bus):
            await asyncio.sleep(0.08)
            raise ConnectionError("connection reset")

        capability = _Capability(slow_failure)
        with patch.object(recovery, "retry_deadline_seconds", lambda: 0.05):
            _, events = await self._run(capability)
        self.assertEqual(capability.calls, 1)
        done = self._of(events, "done")[-1]
        self.assertEqual(done.metadata["status"], "failed")
        self.assertTrue(done.metadata["retryable"])

    async def test_retry_deadline_does_not_count_productive_attempts(self):
        async def productive_then_host_drop(context, bus):
            await asyncio.sleep(0.08)
            await _host_failure("socket hang up", before="Part one")(context, bus)

        capability = _Capability(productive_then_host_drop, _say("Part one, then two."))
        with patch.object(recovery, "retry_deadline_seconds", lambda: 0.05):
            _, events = await self._run(capability)
        self.assertEqual(capability.calls, 2)  # the durable task is still resumed
        self.assertEqual(self._of(events, "error"), [])

    def test_retry_deadline_is_configurable(self):
        with patch.dict("os.environ", {recovery.RETRY_DEADLINE_ENV: ""}):
            self.assertEqual(recovery.retry_deadline_seconds(), recovery.DEFAULT_RETRY_DEADLINE_SECONDS)
        with patch.dict("os.environ", {recovery.RETRY_DEADLINE_ENV: "nope"}):
            self.assertEqual(recovery.retry_deadline_seconds(), recovery.DEFAULT_RETRY_DEADLINE_SECONDS)
        with patch.dict("os.environ", {recovery.RETRY_DEADLINE_ENV: "30"}):
            self.assertEqual(recovery.retry_deadline_seconds(), 30.0)


class RetryGateCompatibilityTests(unittest.TestCase):
    """Mirrors tests/r11/test_control_plane.py::test_provider_retry_gate_requires_no_side_effects."""

    def test_gate(self):
        from types import SimpleNamespace
        from deeptutor.runtime.orchestrator import should_retry_provider

        class InternalServerError(Exception):
            pass

        state = {}
        context = SimpleNamespace(extension=lambda name: state)
        self.assertFalse(should_retry_provider(InternalServerError("Error code: 502 - INVALID_REQUEST"), context, 1))
        transient = InternalServerError("Error code: 502 - upstream reset")
        self.assertTrue(should_retry_provider(transient, context, 1))
        self.assertFalse(should_retry_provider(transient, context, 2))
        transient.partial_response = True
        self.assertFalse(should_retry_provider(transient, context, 1))
        transient.partial_response = False
        for key in ("card_posted", "card_tool_used", "quiz_awaiting_grade", "grade_graded", "assessed_turn"):
            state = {key: True}
            context = SimpleNamespace(extension=lambda name: state)
            self.assertFalse(should_retry_provider(transient, context, 1), key)

        def broken(name):
            raise RuntimeError("no extension")

        self.assertFalse(should_retry_provider(transient, SimpleNamespace(extension=broken), 1))


# ---------------------------------------------------------------------------
# Transport layers
# ---------------------------------------------------------------------------


class InstrumentedClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejected_create_is_repaired_once(self):
        metrics = _load("deeptutor.services.llm.metrics", PKG / "services" / "llm" / "metrics.py")
        calls = []

        async def create(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise _HTTPError("Messages with role 'tool' must follow tool_calls", 400)
            return "ok"

        messages = [{"role": "tool", "tool_call_id": "z", "content": "x"}, {"role": "user", "content": "q"}]
        self.assertEqual(await metrics.create_with_request_repair(create, {"messages": messages}), "ok")
        self.assertEqual([m["role"] for m in calls[1]["messages"]], ["user"])

    async def test_unrepairable_or_transient_errors_are_not_resent(self):
        metrics = _load("deeptutor.services.llm.metrics", PKG / "services" / "llm" / "metrics.py")
        for exc in (_HTTPError("bad request", 400), ConnectionError("reset")):
            calls = []

            async def create(**kwargs):
                calls.append(kwargs)
                raise exc

            with self.assertRaises(type(exc)):
                await metrics.create_with_request_repair(create, {"messages": [{"role": "user", "content": "q"}]})
            self.assertEqual(len(calls), 1)


class ProviderBaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        loguru = types.ModuleType("loguru")

        class _Logger:
            def __getattr__(self, _name):
                return lambda *a, **k: None

        loguru.logger = _Logger()
        stack.enter_context(patch.dict(sys.modules, {"loguru": loguru}))
        sys.modules["deeptutor.services.llm.provider_core"] = _namespace(
            "deeptutor.services.llm.provider_core", PKG / "services" / "llm" / "provider_core"
        )
        metrics = types.ModuleType("deeptutor.services.llm.metrics")

        async def measure_provider_call(call, provider="", **kwargs):
            return await call(**kwargs)

        metrics.measure_provider_call = measure_provider_call
        multimodal = types.ModuleType("deeptutor.services.llm.multimodal")
        multimodal.has_image_parts = lambda messages: False
        multimodal.strip_image_parts = lambda messages: messages
        multimodal.strip_image_parts_inplace = lambda messages: None
        stack.enter_context(
            patch.dict(
                sys.modules,
                {"deeptutor.services.llm.metrics": metrics, "deeptutor.services.llm.multimodal": multimodal},
            )
        )
        self.base = _load(
            "deeptutor.services.llm.provider_core.base", PKG / "services" / "llm" / "provider_core" / "base.py"
        )

    def _provider(self, behaviour):
        base = self.base

        class Fake(base.LLMProvider):
            calls = []

            async def chat(self, **kwargs):
                return await self.chat_stream(**kwargs)

            async def chat_stream(self, **kwargs):
                Fake.calls.append(kwargs)
                return await behaviour(len(Fake.calls), **kwargs)

            def get_default_model(self):
                return "m"

        Fake.calls = []
        return Fake()

    async def test_rejection_is_repaired_once(self):
        base = self.base

        async def behaviour(n, **kwargs):
            if n == 1:
                raise _HTTPError("400 invalid_request_error: tool_call_id orphan", 400)
            return base.LLMResponse(content="ok")

        provider = self._provider(behaviour)
        messages = [{"role": "tool", "tool_call_id": "q", "content": "x"}, {"role": "user", "content": "hi"}]
        response = await provider.chat_stream_with_retry(messages=messages, retry_delays=())
        self.assertEqual(response.content, "ok")
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual([m["role"] for m in provider.calls[1]["messages"]], ["user"])

    async def test_an_oversized_request_is_not_cut_when_the_caller_keeps_the_history(self):
        async def behaviour(n, **kwargs):
            raise _HTTPError("maximum context length is 1000 tokens", 400)

        messages = [{"role": role, "content": "x" * 4000} for role in ("user", "assistant", "user", "assistant", "user")]
        for allowed, calls in ((True, 2), (False, 1)):
            provider = self._provider(behaviour)
            response = await provider.chat_stream_with_retry(
                messages=list(messages), retry_delays=(), allow_history_trim=allowed)
            self.assertEqual((response.finish_reason, len(provider.calls)), ("error", calls))
            self.assertNotIn("allow_history_trim", provider.calls[0])

    async def test_a_stream_may_think_for_minutes_but_not_stop_midway(self):
        from types import SimpleNamespace as NS

        limits = []

        async def wait_for(awaitable, timeout):
            limits.append(timeout)
            return await awaitable

        async def stream():
            for kind in ("created", "output_text.delta", "output_text.delta", "output_item.done"):
                yield NS(type=kind)

        with patch.object(self.base.asyncio, "wait_for", wait_for):
            items = [item async for item in self.base.until_silent(stream(), self.base.is_delta_event)]
        self.assertEqual(len(items), 4)
        first, idle = self.base.FIRST_OUTPUT_TIMEOUT_S, self.base.STREAM_IDLE_TIMEOUT_S
        # After a finished piece the model may think again before the next one.
        self.assertEqual(limits, [first, first, idle, idle, first])
        self.assertGreaterEqual(first, 600)  # how long DeepSeek keeps a queued request

        async def silent():
            await asyncio.Event().wait()
            yield

        with patch.object(self.base, "FIRST_OUTPUT_TIMEOUT_S", 0.01), self.assertRaises(TimeoutError):
            async for _ in self.base.until_silent(silent(), self.base.is_delta_event):
                pass

    async def test_a_failure_after_a_long_wait_is_not_repeated(self):
        async def behaviour(n, **kwargs):
            return self.base.LLMResponse(content="Error calling LLM: stream stalled", finish_reason="error")

        provider = self._provider(behaviour)
        with patch.object(self.base, "RETRY_WINDOW_S", -1):
            await provider.chat_stream_with_retry(messages=[{"role": "user", "content": "hi"}], retry_delays=(0.01,))
        self.assertEqual(len(provider.calls), 1)

    async def test_no_resend_after_visible_delta(self):
        base = self.base
        seen = []

        async def on_content(value):
            seen.append(value)

        async def behaviour(n, **kwargs):
            await kwargs["on_content_delta"]("Hel")
            raise ConnectionError("connection reset")

        provider = self._provider(behaviour)
        response = await provider.chat_stream_with_retry(
            messages=[{"role": "user", "content": "hi"}], on_content_delta=on_content, retry_delays=(0.01,)
        )
        self.assertEqual(response.finish_reason, "error")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(seen, ["Hel"])

    async def test_transient_before_output_still_retries(self):
        base = self.base

        async def behaviour(n, **kwargs):
            if n == 1:
                raise ConnectionError("connection reset")
            return base.LLMResponse(content="ok")

        provider = self._provider(behaviour)
        response = await provider.chat_stream_with_retry(
            messages=[{"role": "user", "content": "hi"}], retry_delays=(0.01,)
        )
        self.assertEqual((response.content, len(provider.calls)), ("ok", 2))


class ModelAdapterFailureTests(ProviderBaseTests):
    """integration/model_failures.py: the loopback adapter Harness calls."""

    def setUp(self):
        super().setUp()
        fastapi = types.ModuleType("fastapi")

        class HTTPException(Exception):
            def __init__(self, status_code, detail=None):
                super().__init__(detail)
                self.status_code = status_code

        fastapi.HTTPException = HTTPException
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(sys.modules, {"fastapi": fastapi}))
        sys.modules.pop("integration.model_failures", None)
        self.failures = _load("integration.model_failures", ROOT / "integration" / "model_failures.py")

    async def test_rate_limit_retries_but_quota_and_rejection_do_not(self):
        from types import SimpleNamespace as NS

        for message, expected_calls in (
            ("HTTP 429 Too Many Requests: rate limit", 2),
            ("HTTP 429 quota", 1),
            ("Error code: 502 - INVALID_REQUEST", 1),
        ):
            count = 0

            async def request(_content, _reasoning):
                nonlocal count
                count += 1
                if count == 1:
                    return NS(finish_reason="error", content=message)
                return NS(finish_reason="stop", content="ok")

            with self.subTest(message=message):
                if expected_calls == 2:
                    result = await self.failures.invoke_with_recovery(request, delays=(0, 0))
                    self.assertEqual(result.content, "ok")
                else:
                    with self.assertRaises(self.failures.ModelExecutionFailure) as ctx:
                        await self.failures.invoke_with_recovery(request, delays=(0, 0))
                    self.assertNotIn("HTTP", ctx.exception.details["message"])
                self.assertEqual(count, expected_calls)

    async def test_retry_after_is_honoured_within_a_bound(self):
        from types import SimpleNamespace as NS

        class RateLimited(RuntimeError):
            def __init__(self, retry_after):
                super().__init__("HTTP 429 Too Many Requests: rate limit")
                self.retry_after = retry_after

        for retry_after, expected_calls, expected_sleep in ((1.5, 2, 1.5), ("2", 2, 2.0), (90, 1, None)):
            count = 0
            slept = []

            async def request(_content, _reasoning):
                nonlocal count
                count += 1
                if count == 1:
                    raise RateLimited(retry_after)
                return NS(finish_reason="stop", content="ok")

            async def sleep(seconds):
                slept.append(seconds)

            with self.subTest(retry_after=retry_after), patch.object(self.failures.asyncio, "sleep", sleep):
                if expected_calls == 2:
                    result = await self.failures.invoke_with_recovery(request, delays=(0.1, 0.1))
                    self.assertEqual(result.content, "ok")
                    self.assertEqual(slept, [expected_sleep])
                else:
                    # A provider asking for minutes ends the attempt calmly;
                    # the learner is not kept waiting behind a long sleep.
                    with self.assertRaises(self.failures.ModelExecutionFailure):
                        await self.failures.invoke_with_recovery(request, delays=(0.1, 0.1))
                    self.assertEqual(slept, [])
                self.assertEqual(count, expected_calls)

    def test_the_message_alone_still_says_what_failed(self):
        # The Host passes on the adapter's message but not its code.
        for error, code, kind, cause in (
            (_HTTPError("Incorrect API key provided", 401), "model_authentication_required", recovery.AUTH, ""),
            (_HTTPError("Your account is not active", 403), "model_authentication_required", recovery.AUTH, ""),
            (_HTTPError("Payment Required", 402), "model_rate_or_quota_limit", recovery.QUOTA, ""),
            (_HTTPError("Insufficient Balance", 402), "model_rate_or_quota_limit", recovery.QUOTA, ""),
            (_HTTPError("Rate limit reached", 429), "model_rate_or_quota_limit", recovery.TRANSIENT, ""),
            (_HTTPError("not found", 404), "model_not_found", None, recovery.MODEL_NOT_FOUND),
            (_HTTPError("Model Not Exist", 400), "model_not_found", None, recovery.MODEL_NOT_FOUND),
            (_HTTPError("maximum context length is 8192 tokens", 400), "model_window_too_small", recovery.REJECTED, recovery.WINDOW_TOO_SMALL),
            (_HTTPError("bad tool", 400), "model_request_rejected", recovery.REJECTED, ""),
            (_HTTPError("Bad gateway", 502), "model_connection_interrupted", recovery.TRANSIENT, ""),
            (_HTTPError("web server is returning an unknown error", 520), "model_connection_interrupted", recovery.TRANSIENT, ""),
            # The provider answered and says that it is busy; the network is fine.
            (_HTTPError("Service Unavailable", 503), "model_overloaded", recovery.TRANSIENT, ""),
            (_HTTPError("overloaded_error", 529), "model_overloaded", recovery.TRANSIENT, ""),
            (RuntimeError("The server is overloaded"), "model_overloaded", recovery.TRANSIENT, ""),
            # Inside a stream that has begun, an error has words but no status.
            (RuntimeError("server_error: The server had an error processing your request."), "model_overloaded", recovery.TRANSIENT, ""),
            (RuntimeError("{'type': 'api_error', 'message': 'Internal server error'}"), "model_overloaded", recovery.TRANSIENT, ""),
        ):
            with self.subTest(error=error):
                details = self.failures.failure_details(error)
                self.assertEqual(details["code"], code)
                if code in ("model_overloaded", "model_connection_interrupted"):
                    self.assertTrue(details["retryable"])
                if kind:
                    self.assertEqual(recovery.classify_failure(text=details["message"], code="PI_AI_ERROR"), kind)
                self.assertEqual(recovery.cause_of(code="PI_AI_ERROR", text=details["message"]), cause)
        # The Host shortens the conversation when it reads exactly this phrase.
        self.assertIn("exceeds the context window", self.failures.failure_details(
            _HTTPError("prompt is too long", 400))["message"])
        self.assertEqual(self.failures.failure_details(
            _HTTPError("Request exceeds the maximum size", 413))["code"], "model_context_exceeded")

    def test_the_host_learns_the_window_size_that_a_provider_names(self):
        for text, limit in (
            ("This model's maximum context length is 131072 tokens. However, you requested 140000 tokens "
             "(135904 in the messages, 4096 in the completion).", 131072),
            ("'max_tokens' or 'max_completion_tokens' is too large: 4096. This model's maximum context length "
             "is 8192 tokens and your request has 5000 input tokens (4096 > 8192 - 5000).", 8192),
            ("Input length (265330) exceeds model's maximum context length (262144).", 262144),
            ("prompt is too long: 213462 tokens > 200000 maximum", 200000),
            ("The input token count (1196265) exceeds the maximum number of tokens allowed (1048575). Too long.", 1048575),
            ("This model's maximum prompt length is 131072 but the request contains 537812 tokens. Too long.", 131072),
            ("The input (9000 tokens) is longer than the model's context length (8192 tokens).", 8192),
            ("the request exceeds the available context size (4096 tokens), too long", 4096),
            ('{"message":"exceeds the available context window","n_prompt_tokens":20345,"n_ctx":16384}', 16384),
            ("too long: Range of input length should be [1, 129024]", 129024),
            ("Prompt contains 40000 tokens, too large for model with 32768 maximum context length", 32768),
            ("length of prompt_tokens (48322) must be less than max_seq_len (32768).", 32768),
            ("request->getInputTokenNum() must be smaller than max_model_seq_len_, 40000 vs 32768", 32768),
            ("The decoder prompt (length 40000) is longer than the maximum model length of 32768.", 32768),
            ("input length and `max_tokens` exceed context limit: 190000 + 21333 > 200000", 200000),
            ("Total tokens of image and text exceed max message tokens.", None),
            ("Your input exceeds the context window of this model.", None),
            ("prompt too long; exceeded max context length by 500 tokens", None),
        ):
            with self.subTest(text=text):
                message = self.failures.failure_details(_HTTPError(text, 400))["message"]
                self.assertIn("exceeds the context window", message)
                self.assertEqual(recovery.stated_context_limit(message), limit)
                self.assertEqual(recovery.classify_failure(text=message, code="PI_AI_ERROR"), recovery.REJECTED)

    async def test_a_long_wait_is_not_repeated(self):
        count = 0

        async def request(_content, _reasoning):
            nonlocal count
            count += 1
            raise TimeoutError("stream stalled")

        with patch.object(self.base, "RETRY_WINDOW_S", -1), self.assertRaises(self.failures.ModelExecutionFailure):
            await self.failures.invoke_with_recovery(request, delays=(0, 0))
        self.assertEqual(count, 1)

    async def test_rejection_inside_502_is_labelled_a_request_problem(self):
        details = self.failures.failure_details(RuntimeError("Error code: 502 - {'code': 'INVALID_REQUEST'}"))
        self.assertEqual((details["code"], details["retryable"]), ("model_request_rejected", False))


# ---------------------------------------------------------------------------
# Persisted / replayed failures
# ---------------------------------------------------------------------------


class _Stub(_AnyModule):
    pass


class LifecycleReplayTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        shared = types.ModuleType("deeptutor.services.session._turn_runtime_shared")

        def _coerce_bool(value, default):
            return value if isinstance(value, bool) else bool(value) if value in (0, 1) else default

        shared._coerce_bool = _coerce_bool
        shared._LiveSubscriber = object
        shared._TurnExecution = object
        stubs = {
            "deeptutor.services.session": _namespace("deeptutor.services.session", PKG / "services" / "session"),
            "deeptutor.services.session.turns": _namespace(
                "deeptutor.services.session.turns", PKG / "services" / "session" / "turns"
            ),
            "deeptutor.services.session.protocol": _Stub("deeptutor.services.session.protocol"),
            "deeptutor.services.session.scope": _Stub("deeptutor.services.session.scope"),
            "deeptutor.services.session._turn_runtime_shared": shared,
        }
        stack.enter_context(patch.dict(sys.modules, stubs))
        self.lifecycle = _load(
            "deeptutor.services.session.turns.lifecycle",
            PKG / "services" / "session" / "turns" / "lifecycle.py",
        )

    def test_legacy_raw_failure_replays_calm_and_retryable(self):
        mixin = next(
            value
            for value in vars(self.lifecycle).values()
            if isinstance(value, type) and hasattr(value, "_synthesize_error_event")
        )
        turn = {
            "status": "failed",
            "error": "Error code: 502 - {'code': 'INVALID_REQUEST'}",
            "failure_code": "provider_rejected",
            "retryable": 0,
            "session_id": "s",
        }
        error = mixin._synthesize_error_event("t", turn, seq=3)
        done = mixin._synthesize_done_event("t", turn, seq=4)
        self.assertTrue(recovery.is_learner_safe(error["content"]))
        self.assertTrue(error["metadata"]["retryable"])
        self.assertTrue(done["metadata"]["retryable"])
        self.assertTrue(recovery.is_learner_safe(done["metadata"]["error"]))

    def _mixin(self):
        return next(
            value
            for value in vars(self.lifecycle).values()
            if isinstance(value, type) and hasattr(value, "_synthesize_error_event")
        )

    def _manager(self, *, store, coordinator=None):
        manager = object.__new__(self._mixin())
        manager._lock = asyncio.Lock()
        manager._executions = {}
        manager.store = store
        manager.coordinator = coordinator
        return manager

    def test_replayed_failure_keeps_no_auto_retry_after_side_effects(self):
        journal = [
            {"type": "tool_call", "metadata": {}},
            {"type": "tool_result", "metadata": {}},
            {"type": "content", "content": "x", "metadata": {}},
        ]

        class Store:
            async def get_turn_events(self, turn_id, after_seq=0):
                return journal

        manager = self._manager(store=Store())
        turn = {"status": "failed", "failure_code": "provider_unavailable", "retryable": 1}
        flags = asyncio.run(manager._replay_retry_flags("t", turn, {}))
        self.assertEqual(flags, {"auto_retry": False, "side_effects": True})
        # What the subscriber already saw on the terminal error wins.
        seen = {"auto_retry": False, "side_effects": False}
        self.assertEqual(asyncio.run(manager._replay_retry_flags("t", turn, seen)), seen)
        # A completed or clean failed turn carries no flag.
        self.assertEqual(asyncio.run(manager._replay_retry_flags("t", {"status": "completed"}, {})), {})
        journal[:] = [{"type": "content", "content": "x", "metadata": {}}]
        self.assertEqual(asyncio.run(manager._replay_retry_flags("t", turn, {})), {})
        # The row's code alone is enough for an operation of unknown outcome.
        uncertain = {**turn, "failure_code": "operation_outcome_uncertain"}
        self.assertEqual(
            asyncio.run(manager._replay_retry_flags("t", uncertain, {})),
            {"auto_retry": False, "side_effects": True},
        )
        error = self._mixin()._synthesize_error_event(
            "t", {**uncertain, "error": recovery.learner_message(recovery.REJECTED, "en")}, seq=1
        )
        self.assertIs(error["metadata"]["auto_retry"], False)
        self.assertTrue(error["metadata"]["retryable"])

    def test_cancel_without_local_owner_never_writes_under_a_coordinator(self):
        writes = []

        class Store:
            async def get_turn(self, turn_id):
                return {"id": turn_id, "status": "running"}

            async def transition_turn(self, *args, **kwargs):
                writes.append((args, kwargs))
                return True

        class Coordinator:
            def __init__(self, lease):
                self.lease = lease
                self.commands = []

            async def get_lease(self, turn_id):
                return self.lease

            async def submit_command(self, turn_id, kind, payload=None, *, command_id=None):
                self.commands.append((turn_id, kind))

        owned = Coordinator(lease=object())
        self.assertTrue(asyncio.run(self._manager(store=Store(), coordinator=owned).cancel_turn("t")))
        self.assertEqual(owned.commands, [("t", "cancel")])
        unowned = Coordinator(lease=None)
        self.assertFalse(asyncio.run(self._manager(store=Store(), coordinator=unowned).cancel_turn("t")))
        self.assertEqual(writes, [], "no unfenced write while a coordinator owns liveness")
        # Without a coordinator this process is the only owner: the row is reaped.
        self.assertTrue(asyncio.run(self._manager(store=Store()).cancel_turn("t")))
        self.assertEqual(len(writes), 1)


class ExecutorHelperTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        names = [
            "deeptutor.services.session",
            "deeptutor.services.session.turns",
            "deeptutor.services.session.artifact_attachments",
            "deeptutor.services.session.provider_response_state",
            "deeptutor.services.session.workspace_preferences",
            "deeptutor.services.session._turn_runtime_shared",
            "deeptutor.services.workspace",
            "deeptutor.services.workspace.activity",
        ]
        stubs = {name: _Stub(name) for name in names}
        stubs["deeptutor.services.session"].__path__ = [str(PKG / "services" / "session")]
        stubs["deeptutor.services.session.turns"].__path__ = [str(PKG / "services" / "session" / "turns")]
        stack.enter_context(patch.dict(sys.modules, stubs))
        self.executor = _load(
            "deeptutor.services.session.turns.executor",
            PKG / "services" / "session" / "turns" / "executor.py",
        )

    def test_terminal_events_are_rewritten_before_publish(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        raw = StreamEvent(
            type=StreamEventType.ERROR,
            content="HTTP 400 invalid_request_error",
            metadata={"turn_terminal": True, "status": "failed", "retryable": False},
        )
        event = self.executor._learner_safe_terminal(raw, "zh", partial=True)
        self.assertEqual(event.content, recovery.learner_message(recovery.REJECTED, "zh", partial=True))
        self.assertTrue(event.metadata["retryable"])
        trace = StreamEvent(type=StreamEventType.ERROR, content="tool failed", metadata={})
        self.assertEqual(self.executor._learner_safe_terminal(trace, "en", partial=False).content, "tool failed")

    def test_escaped_exception_gets_calm_copy_and_code(self):
        text, code = self.executor._learner_failure(ConnectionError("reset"), "en", partial=False)
        self.assertEqual((text, code), (recovery.learner_message(recovery.TRANSIENT, "en"), "provider_unavailable"))
        text, code = self.executor._learner_failure(_HTTPError("bad", 400), "ja", partial=False)
        self.assertEqual(code, "provider_rejected")
        self.assertTrue(recovery.is_learner_safe(text))

    def test_terminal_retry_flags(self):
        flags = self.executor._terminal_retry_flags
        explicit = {"type": "error", "metadata": {"turn_terminal": True, "auto_retry": False,
                                                  "side_effects": False, "retryable": True}}
        self.assertEqual(flags([explicit]), {"auto_retry": False, "side_effects": False})
        tool = {"type": "tool_result", "metadata": {}}
        plain_error = {"type": "error", "metadata": {"turn_terminal": True, "error_code": "x"}}
        self.assertEqual(flags([tool, plain_error]), {"auto_retry": False, "side_effects": True})
        self.assertEqual(flags([plain_error]), {})
        self.assertEqual(flags([plain_error], partial=True), {"auto_retry": False, "side_effects": False})
        self.assertEqual(flags([], code="operation_outcome_uncertain"),
                         {"auto_retry": False, "side_effects": True})
        # Bookkeeping can never stop a terminal write; unknown means unsafe.
        self.assertEqual(flags(None), {"auto_retry": False, "side_effects": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
