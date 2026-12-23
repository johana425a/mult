"""Backend user journeys: no learner action or failure may break a chat.

Drives the REAL turn runtime end to end, offline:

* ``TurnApplicationService`` (what the WebSocket router calls),
* ``TurnRuntimeManager`` (request preparer, executor, lifecycle),
* ``SQLiteSessionStore`` on a temporary database,
* ``MemoryCoordinator`` leases/journal and ``TurnRecoveryService``,
* the real ``TurnEngine`` -> ``ChatOrchestrator`` recovery loop,

with only the capability (a scripted fake "provider") and the environment
lookups (workspace, model catalog, settings) replaced. Every scenario checks
the same invariants:

1. the turn reaches a terminal state and nothing is left running/queued;
2. the next message in the same conversation works;
3. nothing emitted or persisted for the learner contains raw exception
   text, stack traces, HTTP codes, UPPER_SNAKE codes, English provider text
   in a zh conversation, or i18n keys;
4. already-streamed text is kept and never duplicated;
5. ``retryable`` (and ``cause_code``) are correct.

Heavy third-party packages that are not installed here are stubbed only when
genuinely missing (the pattern of tests/r11/test_agent_loop_finish_settlement.py),
and every stub and imported module is removed again in ``tearDownModule``.

Run:  python -m pytest tests/test_user_journeys_backend.py -q
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import ExitStack, closing, nullcontext
from dataclasses import replace
import gc
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
DT = ROOT / "upstream" / "DeepTutor"
PKG = DT / "deeptutor"


# ---------------------------------------------------------------------------
# Import stubs (only for packages that are genuinely missing)
# ---------------------------------------------------------------------------


class _Stub(types.ModuleType):
    """Same contract as the agent-loop test's stub: any attribute is a class."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name == "logger":
            value = NS(**{level: (lambda *a, **k: None) for level in (
                "debug", "info", "warning", "error", "exception", "critical", "trace", "success",
            )})
        else:
            value = type(name, (Exception,), {})
        setattr(self, name, value)
        return value


def _fastapi_shim() -> types.ModuleType:
    """fastapi is not installed: keep HTTPException's real shape for the code under test."""
    module = types.ModuleType("fastapi")

    class HTTPException(Exception):
        def __init__(self, status_code, detail=None, headers=None):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class WebSocketDisconnect(Exception):
        pass

    class APIRouter:
        def __getattr__(self, _name):
            return lambda *a, **k: (lambda fn: fn)

    module.HTTPException = HTTPException
    module.WebSocketDisconnect = WebSocketDisconnect
    module.WebSocket = object
    module.APIRouter = APIRouter
    module.__path__ = []
    return module


_MAYBE_MISSING = (
    "httpx", "litellm", "openai", "json_repair", "tiktoken", "anthropic", "aiohttp", "tenacity",
    "loguru", "fastapi",
)


class _MissingFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, roots):
        self.roots = set(roots)

    def find_spec(self, fullname, path, target=None):
        if fullname.split(".")[0] in self.roots:
            return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
        return None

    def create_module(self, spec):
        if spec.name == "fastapi":
            return _fastapi_shim()
        module = _Stub(spec.name)
        module.__path__ = []
        return module

    def exec_module(self, module):
        return None


_STACK = ExitStack()
recovery = None  # deeptutor.services.llm.turn_recovery, set in setUpModule


def setUpModule():
    global recovery
    saved = {
        key: value
        for key, value in sys.modules.items()
        if key.split(".")[0] in {"deeptutor", "integration", "pydantic_settings", *_MAYBE_MISSING}
    }
    _STACK.callback(sys.modules.update, saved)
    _STACK.callback(
        lambda: [
            sys.modules.pop(key)
            for key in list(sys.modules)
            if key.split(".")[0] in {"deeptutor", "integration", "pydantic_settings", *_MAYBE_MISSING}
        ]
    )
    missing = [name for name in _MAYBE_MISSING if importlib.util.find_spec(name) is None]
    finder = _MissingFinder(missing)
    sys.meta_path.append(finder)
    _STACK.callback(lambda: sys.meta_path.remove(finder))
    if importlib.util.find_spec("pydantic_settings") is None:
        import pydantic

        shim = types.ModuleType("pydantic_settings")

        class BaseSettings(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="ignore")

        shim.BaseSettings = BaseSettings
        shim.SettingsConfigDict = lambda **_: pydantic.ConfigDict(extra="ignore")
        sys.modules["pydantic_settings"] = shim

    home = _STACK.enter_context(tempfile.TemporaryDirectory())
    _STACK.enter_context(patch.dict(os.environ, {
        name: home for name in (
            "DEEPTUTOR_HOME", "DEEPTUTOR_WORKSPACE_ROOT", "DEEPSTEAM_STATE_ROOT",
            "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
        )
    }))
    _STACK.enter_context(patch.object(sys, "path", [str(DT), str(ROOT), *sys.path]))
    _STACK.callback(os.chdir, Path.cwd())
    os.chdir(home)

    def stub(path, value):
        _STACK.enter_context(patch("deeptutor." + path, return_value=value))

    binding = NS(workspace_id="general")
    stub("services.workspace.activity.acquire_activity", NS(close=lambda: None))
    stub("services.workspace.context.get_workspace_scope", None)
    stub("multi_user.context.get_current_user", NS(id="fixture", is_admin=True))
    stub("multi_user.learning_access.current_learning_policy", None)
    stub("services.workspace.get_content_workspace_service", NS(
        session_binding=lambda _: binding,
        general_binding=lambda: binding,
        validate_chat_binding=lambda *_a, **_k: binding,
        create_runtime_context=lambda **_: None,
    ))
    stub("services.model_selection.runtime.resolve_model_selection",
         (NS(model="offline"), None, {"model_id": "offline"}))
    stub("services.config.runtime_settings.load_system_settings", {})
    stub("services.settings.interface_settings.get_enabled_optional_tools", [])
    stub("multi_user.tool_access.allowed_optional_tools", None)
    stub("services.storage.get_attachment_store", NS())
    stub("services.skill.runtime.skill_manifest", "")
    _STACK.enter_context(patch("deeptutor.services.workspace.activity.data_activity", nullcontext))
    _STACK.enter_context(patch("deeptutor.runtime.memory_reclaim.schedule_memory_reclaim"))
    from deeptutor.services.llm import turn_recovery

    recovery = turn_recovery
    # Instant backoff: the schedule itself is covered by test_turn_recovery.
    _STACK.enter_context(patch.object(turn_recovery, "backoff_delay", lambda *_a, **_k: 0.0))
    _STACK.enter_context(patch.object(turn_recovery, "MAX_ATTEMPTS", turn_recovery.MAX_ATTEMPTS))


def tearDownModule():
    _STACK.close()


# ---------------------------------------------------------------------------
# The scripted fake provider
# ---------------------------------------------------------------------------


class _HTTPError(Exception):
    """Shape of an SDK HTTP error (openai/httpx style)."""

    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


def say(*chunks, delay=0.0):
    async def step(context, bus):
        for chunk in chunks:
            if delay:
                await asyncio.sleep(delay)
            await bus.content(chunk, source="chat")

    return step


def fail(exc, *, after=()):
    async def step(context, bus):
        for chunk in after:
            await bus.content(chunk, source="chat")
        raise exc

    return step


def disk_full_error():
    """What SQLite itself raises when a database can grow no further."""
    small = sqlite3.connect(":memory:")
    small.execute("PRAGMA max_page_count = 2")
    small.execute("CREATE TABLE t (a)")
    try:
        small.execute("INSERT INTO t VALUES (?)", ("x" * 100_000,))
    except sqlite3.OperationalError as exc:
        return exc
    finally:
        small.close()


def hang(*chunks, gate=None):
    """Stream ``chunks`` then block until cancelled (or ``gate`` is set)."""

    async def step(context, bus):
        for chunk in chunks:
            await bus.content(chunk, source="chat")
        await (gate.wait() if gate is not None else asyncio.Event().wait())

    return step


def card_then_answer(intro="请选择：", question_id="q1"):
    """Ask on a card, wait for the learner, then answer."""

    async def step(context, bus):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        if intro:
            await bus.content(intro, source="chat")
        await bus.emit(StreamEvent(
            type=StreamEventType.TOOL_RESULT, source="chat", content="",
            metadata={"tool": "ask_user", "call_id": "card-1", "tool_call_id": "card-1",
                      "tool_metadata": {"ask_user": {"questions": [
                          {"id": question_id, "prompt": "A/B?",
                           "options": [{"label": "A"}, {"label": "B"}]}]}}},
        ))
        reply = await context.runtime.wait_for_user_reply()
        await bus.content(f"你选了{(reply or {}).get('text')}。", source="chat")

    return step


class ScriptedCapability:
    """A fake provider: one scripted step per attempt, then ``fallback``."""

    def __init__(self):
        self.steps: list = []
        self.fallback = say("好的，", "我们继续。")
        self.contexts: list = []
        self.calls = 0

    def script(self, *steps):
        self.steps = list(steps)
        self.calls = 0

    async def run(self, context, bus):
        self.contexts.append(context)
        self.calls += 1
        step = self.steps.pop(0) if self.steps else self.fallback
        await step(context, bus)


class _Registry:
    def __init__(self, capability):
        self.capability = capability

    def get(self, name):
        return self.capability

    def list_capabilities(self):
        return ["chat"]

    def get_manifests(self):
        return []


# ---------------------------------------------------------------------------
# Learner-visible text checks
# ---------------------------------------------------------------------------

_RAW_PATTERNS = (
    re.compile(r"Traceback|File \"|Exception|Error:|error code", re.IGNORECASE),
    re.compile(r"\bHTTP\b|\b[1-5]\d\d\b"),
    re.compile(r"\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b"),                       # UPPER_SNAKE
    re.compile(r"\b[a-z]+(?:_[a-z]+)*\.[a-z]+_[a-z_]+\b"),              # i18n keys
    re.compile(r"\b[a-z]+_[a-z_]+\b"),                                  # snake codes
    re.compile(r"sk-[A-Za-z0-9]|Bearer\s", re.IGNORECASE),
    re.compile(r"worker|regenerate to retry|invalid_request|tool_call_id", re.IGNORECASE),
)
_ENGLISH_SENTENCE = re.compile(r"[A-Za-z]{3,}[ ,.;:]+[A-Za-z]{3,}")


def waits_in(task):
    """The awaits a task stands in, from the outermost to the innermost."""
    steps, step = [], task.get_coro()
    while step is not None:
        frame = getattr(step, "cr_frame", None) or getattr(step, "gi_frame", None)
        if frame is not None:
            steps.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno} {frame.f_code.co_name}")
        step = getattr(step, "cr_await", None) or getattr(step, "gi_yieldfrom", None)
    return " > ".join(steps)


def learner_text_problems(text: str, language: str) -> list[str]:
    problems = [p.pattern for p in _RAW_PATTERNS if p.search(text or "")]
    if language.startswith("zh") and text and _ENGLISH_SENTENCE.search(text):
        problems.append("english-in-zh")
    return problems


#: Seconds until a wait counts as a hang. The disk of a test machine can be slow
#: for a minute; a turn waited more than 10 s for its last writes then.
PATIENCE = 45.0


class Journey:
    """One desktop app instance: store, coordinator, runtime and service."""

    def __init__(self, db_path: Path, capability: ScriptedCapability, *, quick_renewal: bool = False):
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        from deeptutor.runtime.turn_engine import TurnEngine
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from deeptutor.services.session.turn_runtime import TurnRuntimeManager

        self.store = SQLiteSessionStore(db_path)
        self.coordinator = MemoryCoordinator()
        if quick_renewal:
            # The worker renews after a third of this value, so it notices a lost
            # lease within a fraction of a second. The leases themselves keep their
            # full length: only expire_lease ends one, never a slow test machine.
            full_length = self.coordinator.lease_ttl_seconds
            self.coordinator.lease_ttl_seconds = 0.75
            self.coordinator._expires_at = lambda: self.coordinator._now() + full_length
        self.runtime = TurnRuntimeManager(
            store=self.store,
            coordinator=self.coordinator,
            owner_id="desktop",
            turn_engine=TurnEngine(_Registry(capability)),
        )
        history = NS(conversation_history=[], conversation_summary="", context_text="",
                     token_count=0, budget=100)
        self.runtime._create_context_builder = lambda: NS(build=AsyncMock(return_value=history))
        self.runtime._maybe_generate_session_title = AsyncMock()
        self.service = TurnApplicationService(
            NS(get=lambda: self.store), NS(get=lambda _store: self.runtime), self.coordinator
        )

    async def send(self, content, *, session_id="s", language="zh", **extra):
        _, turn = await self.service.start_turn({
            "session_id": session_id, "language": language, "content": content,
            "capability": "chat", "auto_route": False, **extra,
        })
        return turn

    async def regenerate(self, session_id="s", **overrides):
        _, turn = await self.service.regenerate_last_turn(session_id, overrides or None)
        return turn

    async def stream(self, turn_id, after_seq=0, timeout=PATIENCE):
        async def collect():
            return [event async for event in self.service.subscribe_turn(turn_id, after_seq)]

        return await asyncio.wait_for(collect(), timeout)

    async def settle(self, turn_id, timeout=PATIENCE):
        execution = self.runtime._executions.get(turn_id)
        if execution is not None and execution.task is not None:
            _done, waiting = await asyncio.wait({execution.task}, timeout=timeout)
            if waiting:
                steps = {waits_in(task) for task in asyncio.all_tasks() - {asyncio.current_task()}}
                raise AssertionError(f"Turn {turn_id} did not finish within {timeout:g} s. It waits in:\n"
                                     + "\n".join(sorted(filter(None, steps))))
        return await self.store.get_turn(turn_id)

    async def lease_after_end(self, turn_id, timeout=PATIENCE):
        """The lease that a finished turn kept. Its worker gives it back as its last
        step, after everybody who waits for the answer has heard of the end."""
        deadline = time.monotonic() + timeout
        while (lease := await self.coordinator.get_lease(turn_id)) is not None:
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.01)
        return lease

    def expire_lease(self, turn_id):
        """End the turn's lease, unless the stopping worker already gave it back."""
        leases = self.coordinator._turn_leases
        if turn_id in leases:
            leases[turn_id] = replace(leases[turn_id], expires_at=0.0)

    async def close(self):
        await self.runtime.close(drain_timeout_seconds=2.0)


# One white pixel. The engine opens every picture, so a stand-in must be a real one.
PIXEL = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwAB"
         "AQEAsTj2FAAAAABJRU5ErkJggg==")
# The page shows the state of an attached file in the learner's language.
FILE_STATES = json.loads((Path(__file__).resolve().parents[1]
                          / "upstream/DeepTutor/web/locales/zh/standalone.json").read_text(encoding="utf-8"))


class JourneyCase(unittest.IsolatedAsyncioTestCase):
    language = "zh"

    async def asyncSetUp(self):
        # The learner's account setting. A regenerated answer follows it.
        account = patch(
            "deeptutor.services.settings.interface_settings.get_response_language",
            return_value="zh",
        )
        account.start()
        self.addCleanup(account.stop)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.dir = Path(tempfile.mkdtemp(dir=Path.cwd()))
        self.db = self.dir / "session.db"
        self.cap = ScriptedCapability()
        self.app = Journey(self.db, self.cap)
        await self.app.store.create_session(session_id="s")
        await self.app.store.update_session_preferences("s", {"language": self.language})

    async def asyncTearDown(self):
        await self.app.close()

    async def question_to_the_host(self, send):
        """What is asked about the model's session before the next answer (ADR 0036), or None.

        It has to be the session in which run_pipeline then has the answer written.
        """
        from deeptutor.services.workspace import get_content_workspace_service
        from integration import harness_execution, harness_turn

        host = AsyncMock(return_value={"remembers": True})
        plain = self.app.runtime._create_context_builder

        async def build(**kw):
            if kw["remembered"] is not None:
                self.assertTrue(await kw["remembered"](3))
            return await plain().build(**kw)

        with (patch.object(self.app.runtime, "_create_context_builder", lambda: NS(build=build)),
              patch.object(get_content_workspace_service(), "create_runtime_context",
                           lambda *, workspace_id, **_: NS(workspace_id=workspace_id)),
              patch.object(harness_turn, "enabled", return_value=True),
              patch.object(harness_execution, "HarnessTransport", lambda _root: NS(host=host))):
            turn = await send()
            await self.assertJourneyHealthy(turn["id"], status="completed")
        if host.await_args is None:
            return None
        context, question = self.cap.contexts[-1], host.await_args.args[2]
        surface, path = harness_turn._surface(context.active_capability, context.metadata)
        self.assertEqual(question, {
            "owner": question["owner"], "native_workspace_id": context.runtime.workspace.workspace_id,
            "conversation_id": context.session_id, "surface": surface, "summarised": 3,
            "interaction": {"native_branch": {**context.metadata["_harness_history_branch"], "turn": turn["id"]},
                            "binding_identity": {"mastery_path": path}}})
        return question

    # -- invariants ---------------------------------------------------------

    def assertLearnerSafe(self, text, where, language=None):
        problems = learner_text_problems(str(text or ""), language or self.language)
        self.assertEqual([], problems, f"{where}: {text!r}")

    def visible_texts(self, events):
        for event in events:
            kind = event.get("type")
            metadata = event.get("metadata") or {}
            if kind == "error" and metadata.get("status") == "cancelled":
                # The chat renders a stopped turn as its own "Stopped" state;
                # the event text is a protocol marker, not shown.
                continue
            if kind == "error" or (kind == "progress" and (event.get("content") or "").strip()):
                text = event.get("content")
                yield f"{kind} event", (
                    FILE_STATES.get(text, text) if event.get("source") == "attachment_parsing" else text)
            if kind == "done" and metadata.get("error"):
                yield "done.error", metadata["error"]

    @staticmethod
    def answer_of(events):
        return "".join(e.get("content") or "" for e in events if e.get("type") == "content")

    async def wait_until(self, reached, what, timeout=PATIENCE):
        deadline = time.monotonic() + timeout
        while not await reached():
            if time.monotonic() > deadline:
                self.fail(f"not reached within {timeout:g} s: {what}")
            await asyncio.sleep(0.01)

    async def streamed(self, turn_id, text):
        async def reached():
            return self.answer_of(await self.app.coordinator.read_events(turn_id)) == text

        await self.wait_until(reached, f"the learner sees {text!r}")

    async def waiting(self, turn_id):
        """The turn's row once it waits for the learner's answer."""
        async def reached():
            return (await self.app.store.get_turn(turn_id))["status"] == "waiting_input"

        await self.wait_until(reached, "the card parks the turn")
        return await self.app.store.get_turn(turn_id)

    async def worker_stopped(self):
        async def reached():
            return not await self.app.runtime.has_live_executions()

        await self.wait_until(reached, "the worker stops after losing its lease")

    async def assertJourneyHealthy(
        self, turn_id, *, status, retryable=None, cause=None, answer=None, session_id="s",
        events=None,
    ):
        app = self.app
        turn = await app.settle(turn_id)
        self.assertIsNotNone(turn, turn_id)
        self.assertEqual(status, turn["status"], turn)
        self.assertIsNone(await app.store.get_active_turn(session_id))
        self.assertFalse(await app.runtime.has_live_executions())
        self.assertIsNone(await app.lease_after_end(turn_id))
        if events is None:
            events = await app.stream(turn_id)
        dones = [e for e in events if e.get("type") == "done"]
        self.assertEqual(1, len(dones), [e.get("type") for e in events])
        done = dones[0]
        self.assertEqual(status, (done.get("metadata") or {}).get("status"), done)
        for where, text in self.visible_texts(events):
            self.assertLearnerSafe(text, where)
        terminal_errors = [
            e for e in events if e.get("type") == "error" and (e.get("metadata") or {}).get("turn_terminal")
        ]
        if status == "failed":
            self.assertTrue(terminal_errors, "a failed turn shows one calm terminal message")
            for event in terminal_errors:
                self.assertIs(retryable, event["metadata"].get("retryable"), event)
            self.assertIs(retryable, done["metadata"].get("retryable"), done)
            self.assertIs(retryable, bool(turn["retryable"]), turn)
            self.assertLearnerSafe(turn["error"], "turns.error")
            if cause is not None:
                self.assertEqual(cause, terminal_errors[-1]["metadata"].get("cause_code"))
                self.assertEqual(cause, done["metadata"].get("cause_code"))
        elif status == "completed":
            self.assertEqual([], terminal_errors)
        streamed = self.answer_of(events)
        if answer is not None:
            self.assertEqual(answer, streamed)
        if turn.get("assistant_message_id") is not None:
            messages = await app.store.get_messages(session_id)
            saved = next(m for m in messages if m["id"] == turn["assistant_message_id"])
            # Already-streamed text is kept, exactly once.
            self.assertEqual(streamed, saved["content"])
        elif streamed:
            self.fail(f"streamed text {streamed!r} was not saved")
        return turn, events

    async def assertNextSendWorks(self, session_id="s"):
        self.cap.script(say("下一条", "回答。"))
        turn = await self.app.send("下一个问题", session_id=session_id)
        await self.assertJourneyHealthy(
            turn["id"], status="completed", answer="下一条回答。", session_id=session_id
        )


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


class SettleTests(JourneyCase):
    async def test_a_turn_that_hangs_fails_with_the_step_it_waits_in(self):
        gate = asyncio.Event()
        self.cap.script(hang("一半", gate=gate))
        turn = await self.app.send("你好")
        await self.streamed(turn["id"], "一半")
        with self.assertRaisesRegex(AssertionError, r"did not finish within 0\.2 s(.|\n)* _run_turn(.|\n)* > .* step"):
            await self.app.settle(turn["id"], timeout=0.2)
        gate.set()
        self.assertEqual("completed", (await self.app.settle(turn["id"]))["status"])


class SendingTests(JourneyCase):
    async def test_a_busy_host_holds_up_only_the_question_that_starts(self):
        # The list of skills asks the Host whether there is a shell, for up to a second.
        asked = []
        with patch("deeptutor.services.skill.runtime.skill_manifest",
                   lambda: asked.append(threading.current_thread()) or ""):
            turn = await self.app.send("你好")
            await self.assertJourneyHealthy(turn["id"], status="completed")
        self.assertTrue(asked)
        self.assertNotIn(threading.main_thread(), asked)

    async def test_happy_path(self):
        self.cap.script(say("你好，", "这是回答。"))
        turn = await self.app.send("你好")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="你好，这是回答。")
        await self.assertNextSendWorks()

    async def test_double_send_with_same_submission_id_is_one_turn(self):
        gate = asyncio.Event()
        self.cap.script(hang("一次", gate=gate))
        payload = {"client_submission_id": "sub-1"}
        first, second = await asyncio.gather(
            self.app.send("同一条", **payload), self.app.send("同一条", **payload),
            return_exceptions=True,
        )
        # Neither is refused: the page would call a message unsent that is
        # being answered.
        turns = [first, second]
        self.assertTrue(all(isinstance(turn, dict) for turn in turns), turns)
        self.assertEqual(first["id"], second["id"])
        gate.set()
        await self.assertJourneyHealthy(turns[0]["id"], status="completed", answer="一次")
        users = [m for m in await self.app.store.get_messages("s") if m["role"] == "user"]
        self.assertEqual(1, len(users))
        # A third resend of the same id after completion replays, never re-runs.
        again = await self.app.send("同一条", **payload)
        self.assertEqual(turns[0]["id"], again["id"])
        self.assertEqual(1, self.cap.calls)
        await self.assertNextSendWorks()

    def _rejection_text(self, exc, action="start"):
        from deeptutor.services.session.turn_rejection import describe_rejection

        described = describe_rejection(exc, language=self.language, action=action)
        return described["content"]

    async def test_new_message_while_answering_is_refused_calmly(self):
        gate = asyncio.Event()
        self.cap.script(hang("第一条", gate=gate))
        first = await self.app.send("第一条问题")
        await asyncio.sleep(0.05)
        with self.assertRaises(Exception) as caught:
            await self.app.send("第二条问题")
        from deeptutor.services.session.turn_rejection import describe_rejection

        described = describe_rejection(caught.exception, language="zh")
        self.assertEqual("turn_in_progress", described["metadata"]["reason"])
        self.assertTrue(described["metadata"]["retryable"])
        self.assertLearnerSafe(described["content"], "busy rejection")
        gate.set()
        await self.assertJourneyHealthy(first["id"], status="completed", answer="第一条")
        users = [m["content"] for m in await self.app.store.get_messages("s") if m["role"] == "user"]
        self.assertEqual(["第一条问题"], users)
        await self.assertNextSendWorks()

    def no_room(self):
        """The disk is full until the returned function is called."""
        store = self.app.store
        connect = store._connect

        def full(*_args):
            raise disk_full_error()

        store._connect = full
        return lambda: setattr(store, "_connect", connect)

    async def test_a_full_disk_is_named_when_a_question_cannot_be_saved(self):
        from deeptutor.services.llm import turn_recovery as recovery
        from deeptutor.services.session.turn_rejection import describe_rejection

        self.cap.script(say("第一条"))
        await self.assertJourneyHealthy((await self.app.send("第一条问题"))["id"], status="completed", answer="第一条")
        make_room = self.no_room()
        with self.assertRaises(Exception) as caught:
            await self.app.send("第二条问题")
        described = describe_rejection(caught.exception, language="zh")
        self.assertEqual(recovery.cause_message("disk_full", "zh"), described["content"])
        self.assertEqual(("disk_full", True), (described["metadata"]["cause_code"], described["metadata"]["retryable"]))
        make_room()
        await self.assertNextSendWorks()

    async def test_a_disk_that_fills_up_during_an_answer_does_not_leave_the_page_waiting(self):
        gate = asyncio.Event()
        self.cap.script(hang("半句", gate=gate))
        turn = await self.app.send("问题")

        async def until_an_error():
            async for event in self.app.runtime.subscribe_turn(turn["id"]):
                if event["type"] == "error":
                    return event

        page = asyncio.create_task(until_an_error())
        await self.streamed(turn["id"], "半句")
        make_room = self.no_room()
        gate.set()
        told = await asyncio.wait_for(page, PATIENCE)
        make_room()
        self.assertEqual(("disk_full", "disk_full", "failed", True), tuple(
            told["metadata"][name] for name in ("error_code", "cause_code", "status", "turn_terminal")))
        self.assertLearnerSafe(told["content"], "full disk")

    async def test_admission_failure_after_the_turn_row_exists(self):
        store = self.app.store
        original = store.update_session_preferences
        calls = 0

        async def flaky(session_id, update):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("MASTERY_BINDING_CHANGED: topic moved during admission")
            return await original(session_id, update)

        store.update_session_preferences = flaky
        with self.assertRaises(RuntimeError) as caught:
            await self.app.send("问题")
        from deeptutor.services.session.turn_rejection import describe_rejection

        described = describe_rejection(caught.exception, language="zh")
        self.assertEqual("mastery_binding_changed", described["metadata"]["cause_code"])
        self.assertTrue(described["metadata"]["retryable"])
        self.assertIsNone(await store.get_active_turn("s"))
        failed = await store.list_orphaned_failed_turns("s")
        self.assertEqual(1, len(failed))
        for row in failed:
            self.assertLearnerSafe(row["error"], "admission row")
            events = [e async for e in self.app.runtime.subscribe_turn(row["id"])]
            done = [e for e in events if e["type"] == "done"][-1]
            self.assertEqual("mastery_binding_changed", done["metadata"].get("cause_code"))
        await self.assertNextSendWorks()

    async def test_a_started_turn_is_not_refused_when_its_references_are_not_saved(self):
        store = self.app.store
        original = store.update_session_preferences

        async def locked(session_id, update):
            if "workspace_dependencies" in update:
                raise sqlite3.OperationalError("database is locked")
            return await original(session_id, update)

        with patch.object(store, "update_session_preferences", locked):
            turn = await self.app.send("问题")
            await self.assertJourneyHealthy(turn["id"], status="completed")
        # A damaged entry of an older version does not stop later messages.
        await original("s", {"workspace_dependencies": None, "knowledge_bases": None})
        second = await self.app.send("第二个问题", knowledge_bases=["细胞"])
        await self.app.settle(second["id"])
        preferences = (await store.get_session("s"))["preferences"]
        self.assertEqual(["细胞"], preferences["workspace_dependencies"]["knowledge_bases"])

    async def test_empty_and_whitespace_messages_are_refused_without_a_turn(self):
        from deeptutor.services.session.turn_rejection import describe_rejection

        for content in ("", "   \n\t  "):
            with self.subTest(content=content):
                with self.assertRaises(Exception) as caught:
                    await self.app.send(content)
                described = describe_rejection(caught.exception, language="zh")
                self.assertEqual("input_required", described["metadata"]["cause_code"])
                self.assertFalse(described["metadata"]["retryable"])
                self.assertLearnerSafe(described["content"], "empty rejection")
                self.assertIsNone(await self.app.store.get_active_turn("s"))
        self.assertEqual([], await self.app.store.get_messages("s"))
        self.assertEqual(0, self.cap.calls)
        await self.assertNextSendWorks()

    async def test_new_chat_without_a_model_says_so_and_leaves_nothing_behind(self):
        from deeptutor.services.session.turn_rejection import describe_rejection

        resolve = "deeptutor.services.model_selection.runtime.resolve_model_selection"
        before = [row["id"] for row in await self.app.store.list_sessions()]
        for refusal in (ValueError("Select a default model first."),
                        PermissionError("This model is not assigned to your account.")):
            for submission in ({"client_submission_id": "sub-model"}, {}):
                with self.subTest(refusal=str(refusal), submission=submission):
                    with patch(resolve, side_effect=refusal), self.assertRaises(RuntimeError) as caught:
                        await self.app.send("第一条问题", session_id=None, **submission)
                    described = describe_rejection(caught.exception, language="zh")
                    self.assertEqual("model_selection_required", described["metadata"]["cause_code"])
                    self.assertIn("模型", described["content"])
                    self.assertLearnerSafe(described["content"], "model rejection")
                    rows = [row["id"] for row in await self.app.store.list_sessions()]
                    self.assertEqual(before, rows)
        # The same message goes out once a model was chosen, under its own id.
        self.cap.script(say("好的"))
        turn = await self.app.send("第一条问题", session_id=None, client_submission_id="sub-model",
                                   llm_selection={"profile_id": "p", "model_id": "m"})
        await self.app.settle(turn["id"])
        self.assertEqual("completed", (await self.app.store.get_turn(turn["id"]))["status"])
        self.assertEqual(len(before) + 1, len(await self.app.store.list_sessions()))

    async def test_refused_repeat_does_not_undo_the_start_it_repeats(self):
        gate, entered = asyncio.Event(), asyncio.Event()
        original = self.app.runtime.start_turn
        calls = 0

        async def start_turn(payload):
            nonlocal calls
            calls += 1
            if calls > 1:
                raise RuntimeError("Session already has an active or recovering turn")
            entered.set()
            await gate.wait()
            return await original(payload)

        self.app.runtime.start_turn = start_turn
        self.cap.script(say("一次"))
        send = lambda: self.app.send("同一条", session_id=None, client_submission_id="sub-2")
        first = asyncio.create_task(send())
        await entered.wait()
        with self.assertRaises(RuntimeError):
            await send()
        gate.set()
        turn = await first
        await self.app.settle(turn["id"])
        self.assertEqual("completed", (await self.app.store.get_turn(turn["id"]))["status"])
        self.app.runtime.start_turn = original
        self.assertEqual(turn["id"], (await send())["id"])

    async def test_refused_message_keeps_an_existing_conversation(self):
        resolve = "deeptutor.services.model_selection.runtime.resolve_model_selection"
        with patch(resolve, side_effect=ValueError("gone")), self.assertRaises(RuntimeError):
            await self.app.send("问题", client_submission_id="sub-3")
        self.assertIsNotNone(await self.app.store.get_session("s"))
        await self.assertNextSendWorks()

    async def test_very_long_and_unusual_text_round_trips(self):
        for content in (
            "长" * 100_000,
            "🧪🔬 emoji 👩🏽‍🔬 and ZWJ",
            "مرحبا بالعالم \u202e RTL \u202c mixed",
            "control\x00\x01\x07\x1b[31m chars\r\n",
            "<script>alert(1)</script> ${x} {{y}} %s \\u0000",
        ):
            with self.subTest(length=len(content)):
                self.cap.script(say("收到。"))
                turn = await self.app.send(content)
                await self.assertJourneyHealthy(turn["id"], status="completed", answer="收到。")
                stored = [m for m in await self.app.store.get_messages("s") if m["role"] == "user"][-1]
                self.assertEqual(content, stored["content"])
                self.assertEqual(content, self.cap.contexts[-1].user_message)
        await self.assertNextSendWorks()

    async def test_attachment_only_message_is_answered(self):
        from deeptutor.services.session.turn_rejection import has_turn_input

        payload = {"content": "", "capability": "chat",
                   "attachments": [{"type": "image", "filename": "a.png", "base64": PIXEL}]}
        self.assertTrue(has_turn_input(payload))
        self.assertFalse(has_turn_input({"content": " ", "capability": "chat"}))
        self.assertTrue(has_turn_input({"content": "", "capability": "deep_question"}))
        self.assertTrue(has_turn_input({"content": "", "capability": "chat",
                                        "mastery_answer": {"question_id": "q", "text": "A"}}))
        store = NS(put=AsyncMock(return_value="/api/attachments/s/a.png"))
        self.enterContext(patch("deeptutor.services.storage.get_attachment_store", return_value=store))
        verify = self.enterContext(patch("integration.model_image_verification.require_verified_image_config"))
        self.cap.script(say("这是一张图片。"))
        turn = await self.app.send("", attachments=payload["attachments"])
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="这是一张图片。")
        # The same image to a text-only model: calm guidance, and the question stays in
        # the conversation with its picture, ready to be retried with another model.
        verify.side_effect = ValueError("当前模型未声明支持图片")
        turn = await self.app.send("看看这张图", attachments=payload["attachments"])
        _, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        error = [e for e in events if e["type"] == "error"][-1]
        self.assertEqual(recovery.learner_message("image_unsupported", "zh"), error["content"])
        saved = [m for m in await self.app.store.get_messages("s") if m["role"] == "user"][-1]
        self.assertEqual("看看这张图", saved["content"])
        self.assertEqual(["/api/attachments/s/a.png"], [a["url"] for a in saved["attachments"]])
        verify.side_effect = None
        self.cap.script(say("现在看到了。"))
        turn = await self.app.regenerate()
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="现在看到了。")
        self.assertEqual(["/api/attachments/s/a.png"], [a.url for a in self.cap.contexts[-1].attachments])
        await self.assertNextSendWorks()


class AttachedDocumentTests(JourneyCase):
    """The files of a question stay with it, whatever happens to its answer."""

    TEXT = "暗号是蓝鲸四十二。"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from deeptutor.services.storage import LocalDiskAttachmentStore

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = LocalDiskAttachmentStore(root)
        self.enterContext(patch("deeptutor.services.storage.get_attachment_store", return_value=self.files))
        self.document = {"type": "file", "filename": "笔记 1.md", "mime_type": "text/markdown",
                         "base64": base64.b64encode(self.TEXT.encode()).decode()}

    async def questions(self):
        return [m for m in await self.app.store.get_messages("s") if m["role"] == "user"]

    def assertModelHasTheDocument(self):
        context = self.cap.contexts[-1]
        self.assertEqual({self.TEXT}, set(context.metadata["source_index"].values()))
        self.assertNotIn("cannot be quoted", context.source_manifest)

    async def assertAnswersFromTheDocument(self, turn):
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="好的，我们继续。")
        self.assertModelHasTheDocument()

    async def test_regenerated_and_edited_questions_read_the_document_again(self):
        turn = await self.app.send("暗号是什么", attachments=[self.document])
        await self.assertAnswersFromTheDocument(turn)
        await self.assertAnswersFromTheDocument(await self.app.regenerate())
        original, = await self.questions()
        stored, = original["attachments"]
        # The composer edits a question with its stored files: an address, no id.
        sent = {key: stored[key] for key in ("type", "url", "filename", "mime_type")}
        turn = await self.app.send("暗号有几个字", attachments=[sent], parent_message_id=None)
        await self.assertAnswersFromTheDocument(turn)
        edited = (await self.questions())[-1]
        self.assertEqual(self.TEXT, edited["attachments"][0]["extracted_text"])
        # Both versions show one stored file; it goes with the last of them.
        result = await self.app.store.delete_turn_by_message("s", original["id"])
        self.assertEqual([], result["attachment_ids"])
        result = await self.app.store.delete_turn_by_message("s", edited["id"])
        self.assertEqual([stored["id"]], result["attachment_ids"])

    async def test_a_turn_that_ends_early_keeps_the_document(self):
        for early_end in ("reading", "context"):
            with self.subTest(early_end):
                if early_end == "reading":
                    broken = patch.object(self.files, "materialize_session", side_effect=RuntimeError("x"))
                else:
                    broken = patch.object(self.app.runtime, "_create_context_builder", return_value=NS(
                        build=AsyncMock(side_effect=OSError("[Errno 28] No space left on device"))))
                with broken:
                    turn = await self.app.send("暗号是什么", attachments=[self.document])
                    await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
                stored, = (await self.questions())[-1]["attachments"]
                self.assertEqual((self.TEXT, ""), (stored["extracted_text"], stored["base64"]))
                await self.assertAnswersFromTheDocument(await self.app.regenerate())
        turn = await self.app.send("再说一遍")
        await self.assertAnswersFromTheDocument(turn)

    def choose_a_model_that_reads_pictures(self):
        self.enterContext(patch("integration.model_image_verification.require_verified_image_config"))
        self.enterContext(patch(
            "deeptutor.services.model_selection.runtime.resolve_model_selection",
            return_value=(NS(model="offline"), None, {"model_id": "offline", "capabilities": {"vision": True}})))

    @staticmethod
    def file_states(events):
        return [(e["metadata"]["filename"], e["metadata"]["phase"]) for e in events
                if e.get("source") == "attachment_parsing"]

    async def test_a_picture_nobody_can_open_ends_neither_this_question_nor_the_next(self):
        self.choose_a_model_that_reads_pictures()
        photo = {"type": "image", "filename": "IMG_1.HEIC", "mime_type": "image/heic",
                 "base64": base64.b64encode(b"\0\0\0\x18ftypheic" + b"\0" * 99).decode()}
        named = {"type": "image", "filename": "b.jpg", "mime_type": "image/jpeg", "base64": PIXEL}
        turn = await self.app.send("看看这两张图", attachments=[photo, named])
        _, events = await self.assertJourneyHealthy(turn["id"], status="completed")
        self.assertEqual([("IMG_1.HEIC", "failed")], self.file_states(events))
        context = self.cap.contexts[-1]
        self.assertEqual([("b.jpg", "image/png")], [(a.filename, a.mime_type) for a in context.attachments])
        self.assertIn('"IMG_1.HEIC" could not be opened', context.user_message)
        # Earlier pictures come along again. The learner has read about this one already.
        turn = await self.app.send("第二张是什么颜色")
        _, events = await self.assertJourneyHealthy(turn["id"], status="completed")
        self.assertEqual([], self.file_states(events))
        context = self.cap.contexts[-1]
        self.assertEqual(["b.jpg"], [a.filename for a in context.attachments])
        self.assertIn('"IMG_1.HEIC" could not be opened', context.user_message)

    async def test_the_learner_sees_which_file_was_not_read(self):
        broken = {"type": "file", "filename": "作业.docx",
                  "base64": base64.b64encode(b"PK\x03\x04 broken").decode()}
        turn = await self.app.send("批改作业", attachments=[self.document, broken])
        _, events = await self.assertJourneyHealthy(turn["id"], status="completed")
        self.assertEqual([("作业.docx", "failed")], self.file_states(events))

    async def test_pictures_inside_a_document_are_attached_once(self):
        picture = NS(name="image1.png", mime_type="image/png", data=base64.b64decode(PIXEL))
        self.enterContext(patch(
            "deeptutor.utils.document_extractor._embedded_images_for_document", return_value=(picture,)))
        # A text-only model is not sent the pictures of a document (ADR 0037).
        self.choose_a_model_that_reads_pictures()
        turn = await self.app.send("图里是什么", attachments=[self.document])
        await self.assertJourneyHealthy(turn["id"], status="completed")
        first = [(a.id, a.url) for a in self.cap.contexts[-1].attachments]
        self.assertEqual(2, len(first))
        turn = await self.app.regenerate()
        await self.assertJourneyHealthy(turn["id"], status="completed")
        self.assertEqual(first, [(a.id, a.url) for a in self.cap.contexts[-1].attachments])


class LessonMaterialTests(JourneyCase):
    """A lesson does not stand still while a textbook is being read (ADR 0069)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from deeptutor.capabilities.mastery import tools
        from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule
        from deeptutor.learning.service import LearningService
        from deeptutor.learning.storage import LearningStore

        root = self.dir / "learning"
        root.mkdir()
        self.enterContext(patch.object(LearningStore, "__init__", lambda store, *_a: setattr(store, "_root", root)))
        self.enterContext(patch.object(tools, "_sync_mastery_attempt_to_question_bank", AsyncMock()))
        point = KnowledgePoint(id="k", name="膜", type=KnowledgeType.MEMORY, module_id="m")
        LearningService(LearningStore()).replace_modules_for_path(
            "p", [LearningModule(id="m", name="模块", order=0, knowledge_points=[point])],
            identity_mode="explicit")
        posed = await tools.MasteryQuizTool().execute(
            _mastery_path_id="p", _mastery_session_mode="study", _session_id="s", knowledge_point_id="k",
            question="关于细胞膜流动性，哪一项说法是正确的？", question_type="choice", expected_answer="A",
            options=[{"label": "A", "body": "胆固醇调节膜流动性"}, {"label": "B", "body": "膜蛋白固定不动"}],
            explanation="胆固醇两头都管。")
        self.assertTrue(posed.success, posed.content)
        self.question = LearningStore().load("p").pending_question.question_id
        self.waits: list[float] = []

    async def lesson(self, read, **extra):
        def materials(_path_id, wait):
            self.waits.append(wait)
            return read()

        with patch("deeptutor.services.session.turns.learning_adapter._topic_material_manifest", materials):
            turn = await self.app.send(
                "A", workspace_mode="mastery_path", mastery_path_id="p", **extra)
            _turn, events = await self.assertJourneyHealthy(turn["id"], status="completed")
        steps = [(meta.get("tool") or meta.get("trace_kind"), meta.get("call_state"))
                 for meta in (event.get("metadata") or {} for event in events)
                 if meta.get("trace_kind") in {"materials_reading", "tool_result"}]
        return steps, self.cap.contexts[-1]

    async def test_right_or_wrong_is_shown_while_the_textbook_is_opened(self):
        shown = threading.Event()

        def read():
            self.assertTrue(shown.wait(10), "the verdict waited for the materials")
            time.sleep(0.05)
            return "[Topic Materials]\n- id=wf-1", {"wf-1": "课本"}

        publish = self.app.runtime._publish_live_event

        async def seen(execution, event):
            if (event.metadata or {}).get("call_state") == "running":
                shown.set()
            return await publish(execution, event)

        self.app.runtime._publish_live_event = seen
        steps, context = await self.lesson(
            read, mastery_answer={"question_id": self.question, "text": "A"})
        self.assertEqual(steps, [("mastery_grade", None), ("materials_reading", "running"),
                                 ("materials_reading", "complete")])
        self.assertIn("wf-1", context.source_manifest)
        self.assertEqual(context.metadata["mastery_topic_source_index"], {"wf-1": "课本"})

    async def test_a_lesson_asks_about_the_session_of_its_course(self):
        with patch("deeptutor.services.session.turns.learning_adapter._topic_material_manifest",
                   lambda *_: ("", {})):
            def send():
                return self.app.send("讲讲膜。", workspace_mode="mastery_path", mastery_path_id="p")

            self.assertIsNone(await self.question_to_the_host(send))
            question = await self.question_to_the_host(send)
        self.assertEqual(("learning", {"mastery_path": "p"}),
                         (question["surface"], question["interaction"]["binding_identity"]))

    async def test_materials_that_are_there_are_not_worth_a_word(self):
        from deeptutor.learning.whole_documents import TURN_SECONDS

        steps, _context = await self.lesson(lambda: ("", {}))
        self.assertEqual([step for step in steps if step[0] == "materials_reading"], [])
        self.assertEqual(self.waits, [TURN_SECONDS])

    async def test_the_outline_is_worth_a_longer_wait(self):
        from deeptutor.learning.whole_documents import OUTLINE_SECONDS

        await self.lesson(lambda: ("", {}), mastery_session_mode="outline")
        self.assertEqual(self.waits, [OUTLINE_SECONDS])


class StopAndRegenerateTests(JourneyCase):
    async def test_stop_mid_stream_keeps_text_then_regenerate(self):
        self.cap.script(hang("一半的", "回答"))
        turn = await self.app.send("讲讲细胞")
        await self.streamed(turn["id"], "一半的回答")
        self.assertTrue(await self.app.service.cancel_turn(turn["id"], command_id="stop-1"))
        stopped, events = await self.assertJourneyHealthy(
            turn["id"], status="cancelled", answer="一半的回答"
        )
        self.cap.script(say("完整的", "回答。"))
        regenerated = await self.app.regenerate()
        await self.assertJourneyHealthy(regenerated["id"], status="completed", answer="完整的回答。")
        assistants = [m["content"] for m in await self.app.store.get_messages("s") if m["role"] == "assistant"]
        self.assertEqual(["完整的回答。"], assistants)
        users = [m for m in await self.app.store.get_messages("s") if m["role"] == "user"]
        self.assertEqual(1, len(users))
        await self.assertNextSendWorks()

    async def test_question_stopped_before_its_answer_says_so_and_can_be_asked_again(self):
        from deeptutor.api.routers.sessions import _attach_orphaned_failed_turns

        async def shown():
            messages = await self.app.store.get_messages("s")
            _attach_orphaned_failed_turns(messages, await self.app.store.list_orphaned_failed_turns("s"))
            return [(m.get("metadata") or {}).get("orphaned_failed_turn") for m in messages if m["role"] == "user"]

        # Stopped while the context is built: there is no answer row to say it.
        self.enterContext(patch.object(self.app.runtime, "_create_context_builder", side_effect=(
            NS(build=lambda **_: asyncio.Event().wait()), self.app.runtime._create_context_builder())))
        turn = await self.app.send("讲讲细胞")
        await asyncio.sleep(0.05)
        self.assertTrue(await self.app.service.cancel_turn(turn["id"], command_id="stop-1"))
        await self.assertJourneyHealthy(turn["id"], status="cancelled")
        stopped, = await shown()
        self.assertEqual((turn["id"], "cancelled", False),
                         (stopped["turn_id"], stopped["status"], stopped["retryable"]))
        turn = await self.app.regenerate()
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="好的，我们继续。")
        self.assertEqual([None], await shown())

    async def test_a_clock_that_was_put_back_does_not_leave_the_conversation_failed(self):
        store, real = self.app.store, time.time
        self.cap.script(fail(_HTTPError("Unauthorized", 401)))
        turn = await self.app.send("第一次")
        await self.app.settle(turn["id"])

        async def shown():
            sessions = [await store.get_session("s"), *await store.list_sessions(),
                        *await store.get_session_summaries(["s"])]
            return {row["status"] for row in sessions}

        self.assertEqual({"failed"}, await shown())
        # Windows put the time right after another system had left it wrong.
        with patch("time.time", side_effect=lambda: real() - 9 * 3600):
            self.cap.script(say("好的。"))
            turn = await self.app.send("第二次")
            await self.assertJourneyHealthy(turn["id"], status="completed", answer="好的。")
            self.assertEqual({"completed"}, await shown())

    async def test_a_conversation_without_a_complete_answer_can_be_told_apart(self):
        store = self.app.store
        # The title is written after the first complete answer only.
        await store.update_session_title("s", "New conversation")
        self.cap.script(hang("部分"))
        turn = await self.app.send("线粒体有什么用？")
        await self.streamed(turn["id"], "部分")
        await self.app.service.cancel_turn(turn["id"])
        await self.app.settle(turn["id"])
        for sessions in (
            await store.list_sessions(),
            await store.get_session_summaries(["s"]),
            (await store.search_sessions("线粒体"))["sessions"],
        ):
            self.assertEqual(["线粒体有什么用？"], [row["first_message"] for row in sessions])
        await store.update_session_title("s", "线粒体")
        self.assertEqual([""], [row["first_message"] for row in await store.list_sessions()])

    async def test_stop_twice_and_stop_after_finish_are_harmless(self):
        self.cap.script(hang("开始"))
        turn = await self.app.send("问题")
        await asyncio.sleep(0.05)
        first = self.app.service.cancel_turn(turn["id"], command_id="a")
        second = self.app.service.cancel_turn(turn["id"], command_id="b")
        await asyncio.gather(first, second)
        await self.assertJourneyHealthy(turn["id"], status="cancelled", answer="开始")
        self.assertFalse(await self.app.service.cancel_turn(turn["id"], command_id="c"))
        await self.assertNextSendWorks()

    async def test_regenerate_twice_quickly_yields_one_answer(self):
        self.cap.script(say("第一版。"))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="第一版。")
        gate = asyncio.Event()
        self.cap.script(hang("第二版。", gate=gate), say("第三版。"))
        outcomes = await asyncio.gather(self.app.regenerate(), self.app.regenerate(),
                                        return_exceptions=True)
        started = [t for t in outcomes if isinstance(t, dict)]
        refused = [t for t in outcomes if not isinstance(t, dict)]
        self.assertEqual(1, len(started), outcomes)
        from deeptutor.services.session.turn_rejection import describe_rejection

        for exc in refused:
            described = describe_rejection(exc, language="zh", action="regenerate")
            self.assertLearnerSafe(described["content"], "regenerate rejection")
            self.assertTrue(described["metadata"]["retryable"])
        gate.set()
        await self.assertJourneyHealthy(started[0]["id"], status="completed", answer="第二版。")
        assistants = [m["content"] for m in await self.app.store.get_messages("s") if m["role"] == "assistant"]
        self.assertEqual(["第二版。"], assistants)
        await self.assertNextSendWorks()

    async def test_failure_before_the_answer_starts_keeps_the_question(self):
        builder = self.app.runtime._create_context_builder
        self.app.runtime._create_context_builder = lambda: NS(
            build=AsyncMock(side_effect=OSError("[Errno 28] No space left on device: '/data/x.db'"))
        )
        turn = await self.app.send("这个问题不能丢")
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        users = [m["content"] for m in await self.app.store.get_messages("s") if m["role"] == "user"]
        self.assertEqual(["这个问题不能丢"], users)
        self.app.runtime._create_context_builder = builder
        self.cap.script(say("找回来了。"))
        regenerated = await self.app.regenerate()
        await self.assertJourneyHealthy(regenerated["id"], status="completed", answer="找回来了。")
        self.assertEqual("这个问题不能丢", self.cap.contexts[-1].user_message)
        await self.assertNextSendWorks()

    async def test_the_model_is_asked_whether_it_remembers_the_conversation(self):
        send = self.app.send
        self.assertIsNone(await self.question_to_the_host(lambda: send("问一")), "nothing was said yet")
        question = await self.question_to_the_host(lambda: send("问二"))
        self.assertEqual("chat", question["surface"])
        # These begin a new session: an answer that is written anew, another version of a question.
        self.assertIsNone(await self.question_to_the_host(self.app.regenerate))
        self.assertIsNone(await self.question_to_the_host(lambda: send("问一改", parent_message_id=None)))

    async def test_condensing_the_earlier_conversation_is_said_and_its_text_is_not_shown(self):
        from deeptutor.services.session import context_builder

        class Summariser:
            def __init__(self, **_kw):
                self.trace = None

            def set_trace_callback(self, trace):
                self.trace = trace

            async def whole_reply(self, **_kw):
                await self.trace({"event": "llm_call", "state": "running"})
                await self.trace({"event": "llm_call", "state": "complete", "response": "内部摘要"})
                return "内部摘要"

        plain = self.app.runtime._create_context_builder

        async def build(**kw):
            await context_builder.ContextBuilder(self.app.store)._summarize(
                session_id="s", language="zh", source_text="很长的旧对话", summary_budget=100, on_event=kw["on_event"])
            return await plain().build(**kw)

        self.app.runtime._create_context_builder = lambda: NS(build=build)
        self.cap.script(say("接着讲。"))
        with patch.object(context_builder, "_ContextSummaryAgent", Summariser):
            turn = await self.app.send("继续")
            await self.assertJourneyHealthy(turn["id"], status="completed", answer="接着讲。")
        events = await self.app.store.get_turn_events(turn["id"])
        self.assertEqual(["running", "complete"], [
            e["metadata"]["call_state"] for e in events if e["metadata"].get("trace_kind") == "context_condensing"])
        self.assertNotIn("内部摘要", json.dumps(events, ensure_ascii=False))

    async def test_regenerate_after_failure(self):
        self.cap.script(fail(_HTTPError("Unauthorized", 401)))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        self.cap.script(say("恢复了。"))
        regenerated = await self.app.regenerate()
        await self.assertJourneyHealthy(regenerated["id"], status="completed", answer="恢复了。")
        await self.assertNextSendWorks()


class EditedQuestionTests(JourneyCase):
    """What the learner just sent is what a reopened conversation shows."""

    async def ask(self, text, answer, **extra):
        self.cap.script(say(answer))
        turn = await self.app.send(text, **extra)
        turn, _ = await self.assertJourneyHealthy(turn["id"], status="completed", answer=answer)
        messages = await self.app.store.get_messages("s")
        return next(m for m in reversed(messages) if m["role"] == "user" and m["content"] == text), turn

    async def chosen(self):
        return (await self.app.store.get_session("s"))["preferences"].get("selected_branches") or {}

    async def test_an_edited_question_is_shown_after_a_reload(self):
        first, first_turn = await self.ask("问一", "答一")
        second, _ = await self.ask("问二", "答二")
        await self.ask("问三", "答三")
        self.assertEqual({}, await self.chosen(), "a straight conversation needs no choice")
        # Editing question two starts a branch that is shorter than the old one.
        parent = first_turn["assistant_message_id"]
        edited, _ = await self.ask("问二改", "答二改", parent_message_id=parent)
        self.assertNotEqual(second["id"], edited["id"])
        self.assertEqual({str(parent): edited["id"]}, await self.chosen())
        again, _ = await self.ask("问一改", "答一改", parent_message_id=None)
        self.assertEqual({str(parent): edited["id"], "null": again["id"]}, await self.chosen())

    async def test_an_edit_replaces_an_older_choice(self):
        first, first_turn = await self.ask("问一", "答一")
        second, _ = await self.ask("问二", "答二")
        parent = first_turn["assistant_message_id"]
        await self.app.store.update_session_preferences("s", {"selected_branches": {str(parent): second["id"]}})
        edited, _ = await self.ask("问二改", "答二改", parent_message_id=parent)
        self.assertEqual({str(parent): edited["id"]}, await self.chosen())


class KeptAnswerTests(JourneyCase):
    """Regenerate replaces an answer only once the new one is there."""

    GOOD = "第一版，完整的回答。"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cap.script(say(self.GOOD))
        turn = await self.app.send("问题")
        turn, _ = await self.assertJourneyHealthy(turn["id"], status="completed", answer=self.GOOD)
        self.good_id = turn["assistant_message_id"]

    async def answers(self):
        """Every version of the answer, and the one a reopened chat shows."""
        messages = await self.app.store.get_messages("s")
        question = next(m for m in messages if m["role"] == "user")
        rows = {m["id"]: m for m in messages if m["role"] == "assistant"}
        self.assertTrue(all(m["parent_message_id"] == question["id"] for m in rows.values()))
        preferences = (await self.app.store.get_session("s"))["preferences"]
        shown = (preferences.get("selected_branches") or {}).get(str(question["id"]))
        return {key: m["content"] for key, m in rows.items()}, shown or max(rows), rows

    async def assertGoodAnswerKept(self, turn_id, status, *others):
        contents, shown, rows = await self.answers()
        self.assertEqual([self.GOOD, *others], list(contents.values()))
        self.assertEqual(self.good_id, shown)
        notice = rows[self.good_id]["metadata"]["unfinished_replacement"]
        self.assertEqual((turn_id, status), (notice["turn_id"], notice["status"]))
        # The turn that wrote it is still its turn: files, usage and access.
        with self.app.store._connect() as conn:
            self.assertEqual("completed", conn.execute(
                "SELECT status FROM turns WHERE assistant_message_id=?", (self.good_id,)
            ).fetchone()["status"])
            self.assertIsNone(conn.execute("SELECT 1 FROM replaced_answers").fetchone())
        return notice

    async def assertNextQuestionFollows(self, answer_id):
        self.cap.script(say("下一条回答。"))
        # Without a named parent: the client may not have the ids yet.
        turn = await self.app.send("接着问")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="下一条回答。")
        question = [m for m in await self.app.store.get_messages("s") if m["role"] == "user"][-1]
        self.assertEqual(answer_id, question["parent_message_id"])

    async def test_a_failed_regenerate_keeps_the_good_answer(self):
        self.cap.script(fail(_HTTPError("Unauthorized", 401)))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        ended, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        notice = await self.assertGoodAnswerKept(turn["id"], "failed")
        self.assertLearnerSafe(notice["error"], "kept answer notice")
        # DONE names the answer that stays, never the row that went.
        done = events[-1]["metadata"]
        self.assertEqual(self.good_id, done["kept_answer_id"])
        self.assertNotIn("assistant_message_id", done)
        await self.assertNextQuestionFollows(self.good_id)

    async def test_stopping_a_regenerate_keeps_both_versions(self):
        self.cap.script(hang("第二版，写到一半"))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        await self.streamed(turn["id"], "第二版，写到一半")
        # The new turn must not read the answer it replaces.
        self.assertNotIn(self.GOOD, [m["content"] for m in await self.app.store.get_messages("s")])
        self.assertTrue(await self.app.service.cancel_turn(turn["id"], command_id="stop"))
        _, events = await self.assertJourneyHealthy(turn["id"], status="cancelled")
        await self.assertGoodAnswerKept(turn["id"], "cancelled", "第二版，写到一半")
        self.assertEqual(self.good_id, events[-1]["metadata"]["kept_answer_id"])
        await self.assertNextQuestionFollows(self.good_id)

    async def test_stopping_before_any_text_leaves_only_the_good_answer(self):
        self.cap.script(hang())
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        await self.wait_until(lambda: asyncio.sleep(0, self.cap.calls), "the model is asked")
        self.assertTrue(await self.app.service.cancel_turn(turn["id"], command_id="stop"))
        await self.assertJourneyHealthy(turn["id"], status="cancelled")
        await self.assertGoodAnswerKept(turn["id"], "cancelled")

    async def test_closing_the_app_during_a_regenerate_keeps_the_good_answer(self):
        self.cap.script(hang("第二版，写到一半"))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        await self.streamed(turn["id"], "第二版，写到一半")
        await self.app.runtime.close(drain_timeout_seconds=0)
        self.app = Journey(self.db, self.cap)
        await self.assertGoodAnswerKept(turn["id"], "failed", "第二版，写到一半")
        await self.assertNextQuestionFollows(self.good_id)

    async def test_a_killed_app_gives_the_good_answer_back(self):
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        self.app = Journey(self.db, self.cap, quick_renewal=True)
        self.cap.script(hang("第二版，写到一半"))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        await self.streamed(turn["id"], "第二版，写到一半")
        self.app.coordinator.renew_turn = AsyncMock(return_value=None)
        await self.worker_stopped()
        self.assertEqual("running", (await self.app.store.get_turn(turn["id"]))["status"])
        self.app.expire_lease(turn["id"])
        self.assertEqual(1, await TurnRecoveryService(self.app.coordinator, self.app.store).recover_once())
        await self.assertGoodAnswerKept(turn["id"], "failed", "第二版，写到一半")

    async def test_a_kill_without_any_lease_gives_the_good_answer_back(self):
        question = (await self.answers())[2][self.good_id]["parent_message_id"]
        await self.app.store.begin_turn("s", turn_id="orphan", owner_id="dead", fencing_token=1)
        self.assertTrue(await self.app.store.set_aside_answer("s", question, self.good_id, "orphan"))
        self.assertTrue(await self.app.service._reap_unowned_live_turn("orphan"))
        await self.assertGoodAnswerKept("orphan", "failed")

    async def test_the_new_answer_replaces_the_old_one_and_its_failed_attempt(self):
        self.cap.script(hang("写到一半"))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        await self.streamed(turn["id"], "写到一半")
        await self.app.service.cancel_turn(turn["id"], command_id="stop")
        await self.assertJourneyHealthy(turn["id"], status="cancelled")
        self.cap.script(say("第三版。"))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        ended, events = await self.assertJourneyHealthy(turn["id"], status="completed", answer="第三版。")
        contents, shown, rows = await self.answers()
        self.assertEqual({ended["assistant_message_id"]: "第三版。"}, contents)
        self.assertEqual(ended["assistant_message_id"], shown)
        self.assertNotIn("kept_answer_id", events[-1]["metadata"])

    async def test_a_second_failed_attempt_replaces_only_the_first(self):
        for text in ("甲", "乙"):
            self.cap.script(hang(text))
            turn = await self.app.regenerate(target_assistant_id=self.good_id)
            await self.streamed(turn["id"], text)
            await self.app.service.cancel_turn(turn["id"], command_id=text)
            await self.assertJourneyHealthy(turn["id"], status="cancelled")
            await self.assertGoodAnswerKept(turn["id"], "cancelled", text)

    async def test_an_interrupted_answer_survives_an_empty_retry(self):
        self.cap.script(hang("有用的半篇"))
        sent = {"client_submission_id": "11111111-1111-4111-8111-111111111111"}
        turn = await self.app.send("第二个问题", parent_message_id=self.good_id, **sent)
        await self.streamed(turn["id"], "有用的半篇")
        await self.app.service.cancel_turn(turn["id"], command_id="stop")
        first, _ = await self.assertJourneyHealthy(turn["id"], status="cancelled")
        # Both ways back into the question: the same submission, and Retry.
        for retry in (
            lambda: self.app.send("第二个问题", parent_message_id=self.good_id, **sent),
            lambda: self.app.regenerate(target_assistant_id=first["assistant_message_id"]),
            lambda: self.app.send("第二个问题", parent_message_id=self.good_id, **sent),
        ):
            self.cap.script(fail(_HTTPError("Unauthorized", 401)))
            turn = await retry()
            await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
            texts = [m["content"] for m in await self.app.store.get_messages("s")]
            self.assertEqual(["问题", self.GOOD, "第二个问题", "有用的半篇"], texts)
        self.cap.script(say("整篇。"))
        turn = await self.app.send("第二个问题", parent_message_id=self.good_id, **sent)
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="整篇。")
        texts = [m["content"] for m in await self.app.store.get_messages("s")]
        self.assertEqual(["问题", self.GOOD, "第二个问题", "整篇。"], texts)

    async def test_deleting_the_question_takes_every_version_with_it(self):
        self.cap.script(hang("写到一半"))
        turn = await self.app.regenerate(target_assistant_id=self.good_id)
        await self.streamed(turn["id"], "写到一半")
        question = next(m["id"] for m in await self.app.store.get_messages("s") if m["role"] == "user")
        self.assertTrue((await self.app.store.delete_turn_by_message("s", question))["was_active"])
        await self.app.service.cancel_turn(turn["id"], command_id="stop")
        await self.assertJourneyHealthy(turn["id"], status="cancelled")
        self.assertTrue((await self.app.store.delete_turn_by_message("s", question))["deleted"])
        self.assertEqual([], await self.app.store.get_messages("s"))
        await self.assertNextSendWorks()


class SecondReadingTests(JourneyCase):
    """What the second reading of an answer puts below it, after the turn (ADR 0098)."""

    ANSWER = "米氏常数是反应速率。"
    NOTE = "> **更正**：米氏常数是底物浓度，不是速率。"

    def answers(self, reading):
        async def step(context, bus):
            context.runtime.second_reading = reading
            await bus.content(self.ANSWER, source="chat")

        self.cap.script(step)

    async def ended(self, turn_id):
        async def reached():
            return (await self.app.store.get_turn(turn_id))["status"] == "completed"

        await self.wait_until(reached, "the answer is saved")

    async def saved(self):
        return [m["content"] for m in await self.app.store.get_messages("s") if m["role"] == "assistant"]

    async def test_a_correction_follows_the_saved_answer(self):
        async def reading():
            await asyncio.sleep(0.2)
            return self.NOTE

        self.answers(reading)
        turn = await self.app.send("米氏常数是什么？")
        events = await self.app.stream(turn["id"])
        ended, _ = await self.assertJourneyHealthy(
            turn["id"], status="completed", answer=f"{self.ANSWER}\n\n{self.NOTE}", events=events)
        done = next(e for e in events if e["type"] == "done")
        added = next(e for e in events if e["type"] == "content" and e["seq"] > done["seq"])
        self.assertEqual(ended["assistant_message_id"], added["metadata"]["added_to_message"])
        self.assertEqual("llm_final_response", added["metadata"]["call_kind"])
        # How long an answer took is read from its last event.
        self.assertEqual(done["timestamp"], added["timestamp"])
        self.app.runtime._maybe_generate_session_title.assert_awaited_once()
        # Who opens the conversation later sees the same.
        self.assertEqual([self.NOTE], [e["content"].strip() for e in await self.app.stream(turn["id"], done["seq"])
                                       if e["type"] == "content"])
        await self.assertNextSendWorks()

    async def test_a_new_version_of_an_answer_is_read_too(self):
        await self.app.settle((await self.app.send("米氏常数是什么？"))["id"])
        self.app.runtime._maybe_generate_session_title.reset_mock()
        self.answers(AsyncMock(return_value=self.NOTE))
        turn = await self.app.regenerate()
        await self.assertJourneyHealthy(turn["id"], status="completed", answer=f"{self.ANSWER}\n\n{self.NOTE}")
        self.app.runtime._maybe_generate_session_title.assert_not_awaited()

    async def test_nothing_is_added_when_nothing_is_wrong_or_the_reading_fails(self):
        for reading in (AsyncMock(return_value=None), AsyncMock(side_effect=_HTTPError("Unauthorized", 401))):
            self.answers(reading)
            turn = await self.app.send("米氏常数是什么？")
            await self.assertJourneyHealthy(turn["id"], status="completed", answer=self.ANSWER)
            reading.assert_awaited_once()
        self.assertEqual(2, self.app.runtime._maybe_generate_session_title.await_count)
        await self.assertNextSendWorks()

    async def test_a_message_sent_during_the_reading_goes_out_at_once(self):
        begun, stopped = asyncio.Event(), asyncio.Event()

        async def reading():
            begun.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.answers(reading)
        turn = await self.app.send("米氏常数是什么？")
        await self.ended(turn["id"])
        # The answer is saved a moment before its reading begins. A message in that moment cancels a
        # reading that never ran, and there is nothing to see of it.
        await asyncio.wait_for(begun.wait(), PATIENCE)
        await self.assertNextSendWorks()
        self.assertTrue(stopped.is_set())
        self.assertEqual([self.ANSWER, "下一条回答。"], await self.saved())

    async def test_closing_the_app_does_not_wait_for_the_reading(self):
        self.answers(asyncio.Event().wait)
        turn = await self.app.send("米氏常数是什么？")
        await self.ended(turn["id"])
        await asyncio.wait_for(self.app.runtime.close(drain_timeout_seconds=2 * PATIENCE), PATIENCE)
        self.assertEqual([self.ANSWER], await self.saved())

    async def test_an_answer_that_was_deleted_meanwhile_stays_deleted(self):
        async def reading():
            with self.app.store._connect() as conn:
                conn.execute("DELETE FROM messages WHERE role='assistant'")
                conn.commit()
            return self.NOTE

        self.answers(reading)
        turn = await self.app.send("米氏常数是什么？")
        self.assertEqual(self.ANSWER, self.answer_of(await self.app.stream(turn["id"])))
        self.assertEqual([], await self.saved())


class ContinuedAnswerTests(JourneyCase):
    """A research report follows its confirmed outline, without a message in between."""

    OUTLINE = [{"title": "酶的结构", "overview": "从一级结构讲起"}]
    CONFIRMED = {"mode": "report", "depth": "quick", "confirmed_outline": OUTLINE}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cap.script(say("大纲"))
        turn = await self.app.send("酶", capability="deep_research", config={"mode": "report", "depth": "quick"})
        self.outline, _ = await self.assertJourneyHealthy(turn["id"], status="completed", answer="大纲")
        self.outline_id = self.outline["assistant_message_id"]
        self.outline_turn = turn["id"]

    async def confirm(self, step):
        self.cap.script(step)
        return await self.app.send(
            "酶的工作方式", capability="deep_research", config=self.CONFIRMED,
            persist_user_message=False, parent_message_id=self.outline_id,
        )

    async def rows(self):
        return [(m["role"], m["content"], m["parent_message_id"]) for m in await self.app.store.get_messages("s")]

    async def test_a_failed_report_can_be_asked_for_again(self):
        turn = await self.confirm(fail(_HTTPError("Unauthorized", 401), after=("写到一半",)))
        failed, _ = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        question = (await self.rows())[0]
        for replay in (False, True):
            self.cap.script(fail(_HTTPError("Unauthorized", 401), after=(f"又一半{replay}",)))
            turn = await self.app.regenerate(target_assistant_id=failed["assistant_message_id"], replay_snapshot=replay)
            failed, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
            self.assertEqual(self.outline_id, events[0]["metadata"]["regenerated_from_message_id"])
            context = self.cap.contexts[-1]
            self.assertEqual("酶的工作方式", context.user_message)
            self.assertEqual("deep_research", context.active_capability)
            self.assertEqual(self.OUTLINE, context.config_overrides["confirmed_outline"])
        self.cap.script(say("完整的报告。"))
        turn = await self.app.regenerate(target_assistant_id=failed["assistant_message_id"], replay_snapshot=True)
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="完整的报告。")
        rows = await self.rows()
        self.assertEqual([question, ("assistant", "大纲", rows[1][2]), ("assistant", "完整的报告。", self.outline_id)], rows)

    async def test_a_report_without_any_text_leaves_the_outline_to_confirm(self):
        turn = await self.confirm(fail(_HTTPError("Unauthorized", 401)))
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        turn = await self.confirm(say("报告。"))
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="报告。")
        self.assertEqual(("assistant", "报告。", self.outline_id), (await self.rows())[-1])

    async def test_an_ordinary_answer_has_no_continued_request(self):
        self.assertIsNone(await self.app.store.continued_answer("s", self.outline_id))
        self.assertIsNone(await self.app.store.continued_answer("s", 999))

    async def test_a_report_is_deleted_with_its_question(self):
        for _attempt in range(2):  # The second one follows the first, not the outline.
            turn = await self.confirm(fail(_HTTPError("Unauthorized", 401), after=("写到一半",)))
            await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        question, *answers = [m["id"] for m in await self.app.store.get_messages("s")]
        self.assertEqual(3, len(answers))
        result = await self.app.store.delete_turn_by_message("s", question)
        self.assertEqual([question, *answers], result["message_ids"])
        self.assertEqual([], await self.app.store.get_messages("s"))
        await self.assertNextSendWorks()

    async def test_a_report_that_was_confirmed_later_belongs_to_its_outline(self):
        """The learner asked something else before they confirmed the outline."""
        store = self.app.store
        self.cap.script(say("旁边的回答。"))
        turn = await self.app.send("什么是别构？")
        between, _ = await self.assertJourneyHealthy(turn["id"], status="completed", answer="旁边的回答。")
        self.cap.script(hang("写到一半"))
        turn = await self.app.send(
            "酶的工作方式", capability="deep_research", persist_user_message=False,
            parent_message_id=between["assistant_message_id"],
            config={**self.CONFIRMED, "outline_origin": {"turn_id": self.outline_turn, "request": "酶"}},
        )
        await self.streamed(turn["id"], "写到一半")
        question, _outline, second, _answer = [m["id"] for m in await store.get_messages("s")]
        self.assertTrue((await store.delete_turn_by_message("s", question))["was_active"])
        await self.app.service.cancel_turn(turn["id"], command_id="stop")
        stopped, _ = await self.assertJourneyHealthy(turn["id"], status="cancelled")
        report = stopped["assistant_message_id"]
        self.assertEqual("酶", (await store.continued_answer("s", report))["question"]["content"])
        # Each question takes what was written for it, and only that.
        self.assertNotIn(report, (await store.delete_turn_by_message("s", second))["message_ids"])
        self.assertEqual(["酶", "大纲", "写到一半"], [content for _role, content, _parent in await self.rows()])
        self.assertIn(report, (await store.delete_turn_by_message("s", question))["message_ids"])
        self.assertEqual([], await self.rows())


class ProviderFailureTests(JourneyCase):
    async def test_offline_for_several_attempts_then_back(self):
        refused = ConnectionRefusedError(111, "Connection refused")
        self.cap.script(*[fail(refused)] * 4)
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        self.assertEqual(4, self.cap.calls)  # bounded in-turn retries
        # Provider back: Retry and a new message both work.
        self.cap.script(say("恢复。"))
        regenerated = await self.app.regenerate()
        await self.assertJourneyHealthy(regenerated["id"], status="completed", answer="恢复。")
        await self.assertNextSendWorks()

    async def test_offline_once_is_invisible(self):
        self.cap.script(fail(ConnectionRefusedError(111, "Connection refused")), say("正常回答。"))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="正常回答。")

    async def test_slow_provider_streams_and_timeout_mid_answer_keeps_text(self):
        self.cap.script(say("慢", "慢地", "回答。", delay=0.05))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="慢慢地回答。")

        class ReadTimeout(Exception):
            partial_response = True

        self.cap.script(fail(ReadTimeout("The read operation timed out"), after=("写到一半",)))
        turn = await self.app.send("再问")
        _, events = await self.assertJourneyHealthy(
            turn["id"], status="failed", retryable=True, answer="写到一半"
        )
        error = [e for e in events if e["type"] == "error"][-1]
        self.assertTrue(error["metadata"].get("partial_response"))
        await self.assertNextSendWorks()

    async def test_timeout_before_output_retries_silently(self):
        self.cap.script(fail(TimeoutError()), say("回答。"))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="回答。")

    async def test_rejected_request_is_repaired_once(self):
        self.cap.script(
            fail(_HTTPError("Error code: 400 - invalid_request_error: tool_call_id call_1 missing", 400)),
            say("修复后的回答。"),
        )
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="修复后的回答。")
        self.assertEqual(2, self.cap.calls)

    async def test_rejected_forever_ends_calmly(self):
        rejected = _HTTPError("Error code: 400 - {'error': {'code': 'INVALID_REQUEST'}}", 400)
        self.cap.script(fail(rejected), fail(rejected), fail(rejected), fail(rejected))
        turn = await self.app.send("问题")
        _, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        self.assertEqual(2, self.cap.calls)  # one repaired retry, no loop
        self.assertEqual("provider_rejected", [e for e in events if e["type"] == "error"][-1]["metadata"]["error_code"])
        await self.assertNextSendWorks()

    async def test_auth_and_quota_failures_do_not_retry(self):
        for exc, code in (
            (_HTTPError("Unauthorized: invalid api key sk-abcdef123456", 401), "account_sign_in_required"),
            (_HTTPError("Insufficient Balance", 402), "model_rate_or_quota_limit"),
            (_HTTPError("HTTP 429 quota exceeded", 429), "model_rate_or_quota_limit"),
        ):
            with self.subTest(code=code):
                self.cap.script(fail(exc), say("不应运行"))
                turn = await self.app.send("问题")
                _, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
                self.assertEqual(1, self.cap.calls)
                self.assertEqual(code, [e for e in events if e["type"] == "error"][-1]["metadata"]["error_code"])
                self.assertNotIn("sk-", json.dumps(events, ensure_ascii=False))
        await self.assertNextSendWorks()

    async def test_unexpected_bug_in_capability_is_calm(self):
        self.cap.script(fail(KeyError("choices")), fail(AttributeError("'NoneType' has no attribute 'x'")))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        await self.assertNextSendWorks()

    async def test_failure_after_a_tool_write_is_never_auto_regenerated(self):
        """A drop after a tool ran: Retry stays, a silent regenerate does not."""

        async def write_then_drop(context, bus):
            await bus.tool_call("shell", {"command": "touch notes.md"}, source="chat")
            await bus.tool_result("shell", "created notes.md", source="chat")
            raise ConnectionResetError(104, "Connection reset by peer")

        self.cap.script(write_then_drop, say("不应重跑"))
        turn = await self.app.send("建一个笔记文件")
        _, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        self.assertEqual(1, self.cap.calls, "the write is not repeated inside the turn")

        def assert_flags(meta, where):
            self.assertIs(False, meta.get("auto_retry"), where)
            self.assertIs(True, meta.get("side_effects"), where)
            self.assertIs(True, meta.get("retryable"), where)

        assert_flags([e for e in events if e["type"] == "error"][-1]["metadata"], "live error")
        assert_flags([e for e in events if e["type"] == "done"][-1]["metadata"], "live done")
        # A reloaded chat reads the flags from the saved answer row.
        row = await self.app.store.get_turn(turn["id"])
        saved = next(m for m in await self.app.store.get_messages("s")
                     if m["id"] == row["assistant_message_id"])
        self.assertIs(False, (saved.get("metadata") or {}).get("auto_retry"))
        self.assertIs(True, (saved.get("metadata") or {}).get("side_effects"))
        # A client that reconnects after the journal lost its DONE gets a
        # synthesized terminal that still forbids a silent regenerate.
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DELETE FROM turn_events WHERE turn_id = ? AND type = 'done'", (turn["id"],))
        replay = await self.app.stream(turn["id"])
        assert_flags([e for e in replay if e["type"] == "done"][-1]["metadata"], "synthesized done")
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(
                "DELETE FROM turn_events WHERE turn_id = ? AND type IN ('done', 'error')", (turn["id"],)
            )
        replay = await self.app.stream(turn["id"])
        assert_flags([e for e in replay if e["type"] == "error"][-1]["metadata"], "synthesized error")
        assert_flags([e for e in replay if e["type"] == "done"][-1]["metadata"], "synthesized done 2")
        # Pressing Retry by hand still works.
        self.cap.script(say("重新回答。"))
        regenerated = await self.app.regenerate()
        await self.assertJourneyHealthy(regenerated["id"], status="completed", answer="重新回答。")
        await self.assertNextSendWorks()

    async def test_host_operation_of_unknown_outcome_keeps_its_code(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        async def uncertain(context, bus):
            await bus.emit(StreamEvent(
                type=StreamEventType.ERROR, source="chat",
                content="OPERATION_OUTCOME_UNCERTAIN: This operation may have changed files.",
                metadata={"turn_terminal": True, "status": "failed",
                          "error_code": "OPERATION_OUTCOME_UNCERTAIN", "retryable": False,
                          "task_id": "task-1",
                          "execution_error": {"code": "OPERATION_OUTCOME_UNCERTAIN", "message": "raw"}},
            ))

        self.cap.script(uncertain, say("不应运行"))
        turn = await self.app.send("改一下文件")
        row, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        self.assertEqual(1, self.cap.calls, "an operation of unknown outcome is not resumed")
        self.assertEqual("operation_outcome_uncertain", row["failure_code"])
        for event in [e for e in events if e["type"] in ("error", "done")]:
            self.assertEqual("operation_outcome_uncertain", event["metadata"]["error_code"])
            self.assertIs(False, event["metadata"]["auto_retry"])
            self.assertIs(True, event["metadata"]["side_effects"])
        await self.assertNextSendWorks()

    async def test_english_conversation_gets_english_copy(self):
        self.language = "en"
        await self.app.store.update_session_preferences("s", {"language": "en"})
        self.cap.script(fail(_HTTPError("Unauthorized", 401)))
        turn = await self.app.send("hello", language="en")
        _, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        error = [e for e in events if e["type"] == "error"][-1]
        self.assertEqual(recovery.learner_message(recovery.AUTH, "en"), error["content"])


class NamedCauseTests(JourneyCase):
    async def _fails_with(self, exc, cause, retryable):
        self.cap.script(fail(exc), say("不应重试"))
        turn = await self.app.send("问题")
        _, events = await self.assertJourneyHealthy(
            turn["id"], status="failed", retryable=retryable, cause=cause
        )
        self.assertEqual(1, self.cap.calls, "a named cause is not retried inside the turn")
        error = [e for e in events if e["type"] == "error"][-1]
        self.assertEqual(recovery.cause_message(cause, "zh"), error["content"])
        # Reopening the chat replays the same cause and flag from the row.
        replay = await self.app.stream(turn["id"])
        self.assertEqual(cause, [e for e in replay if e["type"] == "done"][-1]["metadata"].get("cause_code"))
        await self.assertNextSendWorks()

    async def test_source_changed(self):
        from deeptutor.reading.source_revision import ReadingRevisionConflict

        await self._fails_with(ReadingRevisionConflict("zh", during_execution=True),
                               "execution_source_context_changed", False)

    async def test_mastery_binding_changed(self):
        await self._fails_with(RuntimeError("MASTERY_BINDING_CHANGED: 话题已切换"),
                               "mastery_binding_changed", True)

    async def test_input_required(self):
        await self._fails_with(
            ValueError("HARNESS_INPUT_REQUIRED: Enter a question or attach a readable source."),
            "input_required", False,
        )

    async def test_surface_tool_unavailable(self):
        await self._fails_with(
            RuntimeError("SURFACE_TOOL_UNAVAILABLE: The selected tool could not be loaded."),
            "surface_tool_unavailable", True,
        )

    async def test_harness_task_stalled(self):
        class HarnessError(RuntimeError):
            def __init__(self, code, message, status):
                super().__init__(message)
                self.code, self.status = code, status

        await self._fails_with(
            HarnessError("execution_task_stalled", "The task stopped responding.", 504),
            "harness_unavailable", True,
        )

    async def test_host_terminal_error_with_a_cause_code(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        async def host_failure(context, bus):
            await bus.emit(StreamEvent(
                type=StreamEventType.ERROR, source="chat",
                content="The selected tool could not be loaded.",
                metadata={"turn_terminal": True, "status": "failed", "error_code": "surface_tool_failed",
                          "retryable": False, "task_id": "task-1",
                          "execution_error": {"code": "surface_tool_failed", "message": "Traceback ..."}},
            ))
            await bus.result({"response": "raw", "completed": False}, source="chat")

        self.cap.script(host_failure, say("不应运行"))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(
            turn["id"], status="failed", retryable=True, cause="surface_tool_unavailable"
        )
        self.assertEqual(1, self.cap.calls)

    async def test_capability_finish_rejected_from_native_loop(self):
        from deeptutor.agents.loop import agent_loop

        async def unfinished(context, bus):
            loop = object.__new__(agent_loop.AgentLoop)
            loop.context, loop.stream, loop.source, loop.stage = context, bus, "chat", "responding"
            loop.pipeline = NS(_t=lambda key, default="", **_: key)
            outcome = await loop._reject_capability_finish()
            self.assertFalse(outcome.completed)
            await bus.result({"response": "", "completed": False}, source="chat")

        self.cap.script(unfinished, say("不应运行"))
        turn = await self.app.send("出一道题")
        _, events = await self.assertJourneyHealthy(
            turn["id"], status="failed", retryable=True, cause="capability_finish_rejected"
        )
        self.assertFalse(any("notices." in json.dumps(e, ensure_ascii=False) for e in events))


class SessionStateTests(JourneyCase):
    async def test_switching_mode_or_topic_while_answering(self):
        gate = asyncio.Event()
        self.cap.script(hang("学习中", gate=gate))
        turn = await self.app.send("开始学习")
        await asyncio.sleep(0.05)
        await self.app.store.update_session_preferences(
            "s", {"mastery_session_mode": "review", "mastery_path_id": "other-topic"}
        )
        gate.set()
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="学习中")
        prefs = (await self.app.store.get_session("s"))["preferences"]
        self.assertEqual("review", prefs["mastery_session_mode"])
        await self.assertNextSendWorks()

    async def test_answering_a_stale_or_answered_card(self):
        self.cap.script(say("卡片。"))
        turn = await self.app.send("问题")
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="卡片。")
        for version in (None, 1, 99):
            with self.subTest(version=version):
                accepted = await self.app.service.submit_user_reply(
                    turn["id"], "A", waiting_version=version, command_id=f"card-{version}"
                )
                self.assertFalse(accepted)
        self.assertFalse(await self.app.service.submit_user_reply("no-such-turn", "A"))
        turn = await self.app.store.get_turn(turn["id"])
        self.assertEqual("completed", turn["status"])
        await self.assertNextSendWorks()

    async def test_card_answered_from_two_windows_and_again_after(self):
        self.cap.script(card_then_answer())
        turn = await self.app.send("考考我")
        row = await self.waiting(turn["id"])
        version = row["state_version"]
        self.assertFalse(await self.app.service.submit_user_reply(
            turn["id"], "B", waiting_version=version - 1, command_id="stale"))
        first, second = await asyncio.gather(
            self.app.service.submit_user_reply(turn["id"], "A", waiting_version=version, command_id="w1"),
            self.app.service.submit_user_reply(turn["id"], "B", waiting_version=version, command_id="w2"),
        )
        self.assertEqual([True, False], sorted([first, second], reverse=True))
        winner = "A" if first else "B"
        await self.assertJourneyHealthy(turn["id"], status="completed", answer=f"请选择：你选了{winner}。")
        self.assertFalse(await self.app.service.submit_user_reply(
            turn["id"], "A", waiting_version=version, command_id="late"))
        await self.assertNextSendWorks()

    async def test_stop_while_a_card_waits(self):
        self.cap.script(card_then_answer())
        turn = await self.app.send("考考我")
        await self.waiting(turn["id"])
        self.assertTrue(await self.app.service.cancel_turn(turn["id"], command_id="stop"))
        await self.assertJourneyHealthy(turn["id"], status="cancelled", answer="请选择：")
        self.assertFalse(await self.app.service.submit_user_reply(turn["id"], "A", command_id="after-stop"))
        await self.assertNextSendWorks()

    async def test_reconnecting_client_mid_turn_and_after_completion(self):
        gate = asyncio.Event()
        self.cap.script(hang("第一段", "第二段", gate=gate))
        turn = await self.app.send("问题")
        await self.streamed(turn["id"], "第一段第二段")
        first_seen = await self.app.coordinator.read_events(turn["id"])
        resume_after = max(e["seq"] for e in first_seen)
        tail = asyncio.create_task(self.app.stream(turn["id"], after_seq=resume_after))
        whole = asyncio.create_task(self.app.stream(turn["id"]))
        await asyncio.sleep(0.05)
        gate.set()
        tail_events, whole_events = await asyncio.gather(tail, whole)
        self.assertEqual("", self.answer_of(tail_events))  # nothing repeated after resume
        self.assertEqual(1, sum(e["type"] == "done" for e in tail_events))
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="第一段第二段",
                                        events=whole_events)
        # A client that reconnects after completion gets the full replay once.
        again = await self.app.stream(turn["id"])
        self.assertEqual("第一段第二段", self.answer_of(again))
        self.assertEqual(1, sum(e["type"] == "done" for e in again))
        # Session-level subscribe after completion ends at once.
        self.assertEqual([], [e async for e in self.app.service.subscribe_session("s")])
        await self.assertNextSendWorks()

    async def test_two_windows_on_one_conversation(self):
        gate = asyncio.Event()
        self.cap.script(hang("共享", gate=gate))
        turn = await self.app.send("问题")
        window_a = asyncio.create_task(self.app.stream(turn["id"]))
        window_b = asyncio.create_task(
            asyncio.wait_for(_collect(self.app.service.subscribe_session("s")), 10)
        )
        await asyncio.sleep(0.05)
        with self.assertRaises(Exception):
            await self.app.send("另一个窗口的问题")
        gate.set()
        events_a, events_b = await asyncio.gather(window_a, window_b)
        self.assertEqual("共享", self.answer_of(events_a))
        self.assertEqual("共享", self.answer_of(events_b))
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="共享", events=events_a)
        await self.assertNextSendWorks()


async def _collect(iterator):
    return [item async for item in iterator]


class RestartTests(JourneyCase):
    async def test_a_running_turn_does_not_start_the_database_over_for_each_write(self):
        log = Path(f"{self.db}-wal")
        self.cap.script(hang("一半"))
        turn = await self.app.send("问题")
        await self.streamed(turn["id"], "一半")
        kept = log.stat().st_ino
        await self.app.store.update_session_title("s", "线粒体")
        self.assertEqual(kept, log.stat().st_ino)
        await self.app.service.cancel_turn(turn["id"])
        await self.assertJourneyHealthy(turn["id"], status="cancelled", answer="一半")
        # Nothing holds the file afterwards: it can be moved, copied or deleted.
        self.assertFalse(log.exists())
        self.db.rename(self.db.with_name("moved.db"))
        self.db.with_name("moved.db").rename(self.db)

    async def test_a_turn_stopped_while_the_database_opens_lets_go_of_it(self):
        connect, opened, go_on = sqlite3.connect, threading.Event(), threading.Event()

        def slow(*args, **options):
            conn = connect(*args, **options)
            opened.set()
            go_on.wait(PATIENCE)
            return conn

        async def turn():
            async with self.app.store.kept_open():
                self.fail("the turn was stopped before it began")

        # Python closes a lost connection some day; Windows blocks the file until then.
        gc.disable()
        self.addCleanup(gc.enable)
        with patch("sqlite3.connect", slow):
            stopped = asyncio.create_task(turn())
            await asyncio.to_thread(opened.wait, PATIENCE)
            stopped.cancel()
            asyncio.get_running_loop().call_later(0.05, go_on.set)
            with self.assertRaises(asyncio.CancelledError):
                await stopped
            await asyncio.sleep(0.2)
        self.assertFalse(Path(f"{self.db}-wal").exists())

    async def test_app_shutdown_mid_turn_then_reopen(self):
        self.cap.script(hang("关机前的", "文字"))
        turn = await self.app.send("问题")
        await self.streamed(turn["id"], "关机前的文字")
        await self.app.runtime.close(drain_timeout_seconds=0)
        # Reopen: a new app instance on the same database.
        self.app = Journey(self.db, self.cap)
        stored = await self.app.store.get_turn(turn["id"])
        self.assertEqual("failed", stored["status"])
        events = await self.app.stream(turn["id"])
        _, events = await self.assertJourneyHealthy(
            turn["id"], status="failed", retryable=True, answer="关机前的文字", events=events
        )
        error = [e for e in events if e["type"] == "error"][-1]
        self.assertEqual(recovery.learner_message("shutdown", "zh"), error["content"])
        await self.assertNextSendWorks()

    async def test_lease_lost_mid_turn_then_recovery_and_reopen(self):
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        self.app = Journey(self.db, self.cap, quick_renewal=True)
        self.cap.script(hang("丢失前的", "文字"))
        turn = await self.app.send("问题")
        await self.streamed(turn["id"], "丢失前的文字")
        # The worker can no longer prove ownership (Redis flake / process freeze).
        renew = self.app.coordinator.renew_turn
        self.app.coordinator.renew_turn = AsyncMock(return_value=None)
        await self.worker_stopped()
        self.assertEqual("running", (await self.app.store.get_turn(turn["id"]))["status"])
        self.app.expire_lease(turn["id"])
        self.assertEqual(1, await TurnRecoveryService(self.app.coordinator, self.app.store).recover_once())
        events = await self.app.stream(turn["id"])
        _, events = await self.assertJourneyHealthy(
            turn["id"], status="failed", retryable=True, events=events
        )
        self.assertEqual("丢失前的文字", self.answer_of(events))
        # The outage is over: the next turn's worker renews its lease normally,
        # however long that turn takes.
        self.app.coordinator.renew_turn = renew
        await self.assertNextSendWorks()

    async def test_an_answer_goes_on_after_the_computer_slept(self):
        """Nobody can renew a lease during sleep, so its length says nothing."""
        from deeptutor.runtime.coordination import memory
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        clock = [1000.0]
        self.enterContext(patch.object(memory, "time", NS(monotonic=lambda: clock[0])))
        self.app = Journey(self.db, self.cap)
        awake = asyncio.Event()

        async def answer(context, bus):
            await bus.content("睡前，", source="chat")
            await awake.wait()
            await bus.content("醒后。", source="chat")

        self.cap.script(answer)
        turn = await self.app.send("问题")
        await self.streamed(turn["id"], "睡前，")
        lease = self.app.runtime._executions[turn["id"]].lease
        clock[0] += 8 * 3600
        # The recovery pass may well run before the owner had time to renew.
        self.assertEqual(0, await TurnRecoveryService(self.app.coordinator, self.app.store).recover_once())
        self.assertIsNotNone(await self.app.coordinator.renew_turn(lease))
        awake.set()
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="睡前，醒后。")

        # An owner that is gone while the app keeps running is still found.
        gone = await self.app.coordinator.acquire_turn("gone", "other", "desktop")
        for _ in range(4):
            self.assertIsNotNone(gone)
            clock[0] += 9
            expired = await self.app.coordinator.list_expired_turn_ids()
        self.assertIn("gone", expired)
        await self.app.coordinator.acknowledge_expired_turn("gone")
        await self.assertNextSendWorks()

    async def test_the_page_accepts_the_end_of_a_lost_turn(self):
        """An open page drops an incomplete event, and then waits for good."""
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        self.app = Journey(self.db, self.cap, quick_renewal=True)
        self.cap.script(hang("写到一半"))
        turn = await self.app.send("问题")
        await self.streamed(turn["id"], "写到一半")
        self.app.coordinator.renew_turn = AsyncMock(return_value=None)
        await self.worker_stopped()
        self.app.expire_lease(turn["id"])
        self.assertEqual(1, await TurnRecoveryService(self.app.coordinator, self.app.store).recover_once())
        await self.app.store.create_session(session_id="other")
        await self.app.store.begin_turn("other", turn_id="orphan", owner_id="dead", fencing_token=1)
        self.assertTrue(await self.app.service._reap_unowned_live_turn("orphan"))
        for turn_id in (turn["id"], "orphan"):
            ends = [event for event in await self.app.coordinator.read_events(turn_id)
                    if event["source"] == "turn_recovery"]
            self.assertEqual(["error", "done"], [event["type"] for event in ends])
            for event in ends:
                self.assertIsInstance(event["timestamp"], float)
                self.assertEqual(turn_id, event["turn_id"])

    async def inner_stream(self, turn_id, after_seq):
        """What the turn runtime itself tells, below the application service."""
        return [event async for event in self.app.runtime.subscribe_turn(turn_id, after_seq)]

    async def killed(self):
        """The process dies: it writes nothing more, and a new one starts on its data."""
        # Unwinding a waiting question would otherwise mark the turn running again.
        self.app.store.transition_turn = AsyncMock(return_value=False)
        for execution in list(self.app.runtime._executions.values()):
            execution.lease_lost = True
            execution.task.cancel()
        await self.worker_stopped()
        self.app = Journey(self.db, self.cap)

    async def saved(self, turn_id, text):
        async def reached():
            return self.answer_of(await self.app.store.get_events(turn_id, 0)) == text

        await self.wait_until(reached, f"{text!r} is on disk while the answer still runs")

    async def test_a_page_that_looks_before_the_closing_events_are_written_starts_nothing(self):
        """The lost turn is marked failed first, and its events follow a moment later."""
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService
        from deeptutor.services.session.turns import lifecycle

        self.cap.script(hang("第一句。"))
        turn = await self.app.send("问题")
        await self.saved(turn["id"], "第一句。")
        seen = (await self.app.coordinator.read_events(turn["id"]))[-1]["seq"]
        await self.killed()
        told, write = asyncio.Event(), self.app.store.append_events

        async def late(turn_id, events, **options):
            if any(event.get("source") == "turn_recovery" for event in events):
                await asyncio.wait_for(told.wait(), 10)
            return await write(turn_id, events, **options)

        with (
            patch.object(lifecycle, "_SUBSCRIPTION_POLL_SECONDS", 0.05),
            patch.object(self.app.store, "append_events", late),
        ):
            readers = [
                asyncio.create_task(read)
                for read in (
                    self.app.stream(turn["id"], seen),
                    self.inner_stream(turn["id"], seen),
                )
            ]
            recovery = asyncio.create_task(
                TurnRecoveryService(self.app.coordinator, self.app.store).recover_once()
            )
            endings = [await reader for reader in readers]
            told.set()
            self.assertEqual(1, await recovery)
        for ending in endings:
            self.assertEqual("done", ending[-1]["type"])
            for event in ending:
                self.assertEqual("worker_lost", event["metadata"]["error_code"])
                self.assertIs(False, event["metadata"].get("auto_retry"), event)

    async def test_a_killed_app_keeps_the_answer_and_the_next_start_ends_the_turn(self):
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        self.cap.script(hang("第一句。", "第二句。"))
        turn = await self.app.send("问题")
        await self.saved(turn["id"], "第一句。第二句。")
        page_read = (await self.app.coordinator.read_events(turn["id"]))[-1]["seq"]
        await self.killed()
        self.assertEqual("running", (await self.app.store.get_turn(turn["id"]))["status"])
        # A conversation of the new process is running meanwhile, and stays so.
        await self.app.store.create_session(session_id="other")
        self.cap.script(hang("还在写"))
        alive = await self.app.send("另一问", session_id="other")
        # The page is back before the recovery pass, and waits.
        waiting = asyncio.create_task(self.app.stream(turn["id"], page_read))
        ahead = asyncio.create_task(self.app.stream(turn["id"], page_read + 40))
        recovery_pass = TurnRecoveryService(self.app.coordinator, self.app.store)
        self.assertEqual(1, await recovery_pass.recover_once())
        self.assertEqual(0, await recovery_pass.recover_once())
        self.assertEqual("running", (await self.app.store.get_turn(alive["id"]))["status"])
        await self.app.service.cancel_turn(alive["id"], command_id="stop")
        await self.app.settle(alive["id"])

        events = await self.app.stream(turn["id"])
        self.assertEqual(list(range(1, len(events) + 1)), [event["seq"] for event in events])
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True, events=events)
        rows = await self.app.store.get_messages("s")
        self.assertEqual(["问题", "第一句。第二句。"], [row["content"] for row in rows])
        self.assertTrue(rows[1]["metadata"]["resolved_model"])
        # The open page hears the end too, numbered right after what it has read,
        # also when it had read more than the killed process could save.
        for reader, cursor in ((waiting, page_read), (ahead, page_read + 40)):
            ending = await reader
            self.assertEqual(cursor + 1, ending[0]["seq"])
            self.assertEqual("done", ending[-1]["type"])
            self.assertEqual("worker_lost", ending[-1]["metadata"]["error_code"])
            # What ran after the last save is unknown: never start it again silently.
            self.assertIs(False, ending[-1]["metadata"]["auto_retry"])
        await self.assertNextSendWorks()

    async def recovered(self):
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        return await TurnRecoveryService(self.app.coordinator, self.app.store).recover_once()

    async def killed_at_a_card(self, *, intro="请选择：", question_id="q1", ask=None):
        """Ask a question, let the card wait, and kill the process there."""
        self.cap.script(card_then_answer(intro, question_id))
        turn = await (ask or self.app.send)("考考我")
        await self.waiting(turn["id"])

        async def on_disk():
            return any(event["type"] == "tool_result"
                       for event in await self.app.store.get_events(turn["id"], 0))

        await self.wait_until(on_disk, "the card is on disk")
        await self.killed()
        return turn

    async def test_a_question_that_waits_when_the_app_closes_stays_open(self):
        from deeptutor.services.session.context_builder import expand_message_context

        for intro in ("请选择：", ""):
            with self.subTest(intro=intro):
                turn = await self.killed_at_a_card(intro=intro)
                page = asyncio.create_task(self.app.stream(turn["id"]))
                self.assertEqual(1, await self.recovered())
                row, events = await self.assertJourneyHealthy(
                    turn["id"], status="completed", answer=intro, events=await page)
                self.assertFalse(row["failure_code"] or row["error"])
                self.assertIs(True, events[-1]["metadata"]["open_question"])
                # The card needs its message, with or without text.
                shown = (await self.app.store.get_messages("s"))[-1]
                self.assertEqual((row["assistant_message_id"], intro), (shown["id"], shown["content"]))
                self.assertNotIn("recovered_partial_answer", shown["metadata"])
                self.assertTrue(any(event["type"] == "done" and event["metadata"].get("open_question")
                                    for event in shown["events"]))
                # The answer is the next message, and the model reads what it answers.
                await self.assertNextSendWorks()
                history = await self.app.store.get_messages_for_context("s")
                asked = next(m for m in history if m["id"] == shown["id"])
                self.assertEqual([{"role": "assistant", "content": (
                    f"{intro}\n\n[Asked the learner on a question card, which was closed without an "
                    "answer]\n- A/B? (A / B)").strip()}], expand_message_context(asked))

    async def test_a_page_that_returns_before_recovery_has_finished_keeps_the_question(self):
        turn = await self.killed_at_a_card()
        # Recovery ends the turn first. Its last event follows a moment later.
        seen = []

        async def page_returns(*_args, **_kwargs):
            seen.extend(await self.app.stream(turn["id"]))

        with patch("deeptutor.services.session.recovered_answer.save_recovered_answer", page_returns):
            self.assertEqual(1, await self.recovered())
        done = seen[-1]
        self.assertEqual(("done", True, True), (
            done["type"], done["metadata"]["synthesized"], done["metadata"].get("open_question")))

    async def test_what_a_lesson_said_on_its_cards_stays_in_the_conversation(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType
        from deeptutor.learning.question_card import build_grade_result
        from deeptutor.services.session.context_builder import (
            expand_message_context, format_messages_as_transcript)

        def cards(*shown, text=""):
            async def step(context, bus):
                if text:
                    await bus.content(text, source="chat")
                for key, card in shown:
                    await bus.emit(StreamEvent(
                        type=StreamEventType.TOOL_RESULT, source="chat", content="posted",
                        metadata={"tool": "mastery_quiz", "tool_metadata": {key: card}}))
            return step

        question = ("mastery_question", {
            "question_id": "q1", "teaching_text": "膜由两层磷脂组成。", "prompt": "膜的骨架是什么？",
            "options": [{"label": "A", "body": "磷脂双分子层"}, {"label": "B", "body": "纤维素"}]})
        shown = "[Shown to the learner on a card]\n膜由两层磷脂组成。\n膜的骨架是什么？\nA. 磷脂双分子层\nB. 纤维素"
        grade = ("mastery_grade", {"question_id": "q1", "is_correct": False, "result": build_grade_result(
            question_id="q1", is_correct=False, learner_answer="我选B", correct_label="A",
            choice_options={"A": "磷脂双分子层", "B": "纤维素"}, explanation="纤维素在细胞壁里。")})
        retold = ("mastery_explain", {"kind": "reteach", "prompt": "细胞壁不是膜。", "options": ["甲", "乙"]})
        graded = ("[The learner's answer was graded: wrong]\nReference answer: A 磷脂双分子层\n纤维素在细胞壁里。"
                  "\n\n[Shown to the learner on a card]\n细胞壁不是膜。\n甲\n乙")
        for steps, expected in (
            # Posted twice, it was still one card.
            ((question, question), shown),
            ((grade, retold), graded),
        ):
            self.cap.script(cards(*steps))
            turn = await self.app.send("继续")
            await self.app.settle(turn["id"])
            row = (await self.app.store.get_messages_for_context("s"))[-1]
            self.assertEqual("", row["content"])
            self.assertEqual([{"role": "assistant", "content": expected}], expand_message_context(row))
            # A summary of the lesson is written from the same text.
            self.assertIn(expected, format_messages_as_transcript([row]))
        # What the message says itself is not said twice.
        self.cap.script(cards(question, text="膜由两层磷脂组成。膜的骨架是什么？"))
        await self.app.settle((await self.app.send("继续"))["id"])
        row = (await self.app.store.get_messages_for_context("s"))[-1]
        self.assertEqual("膜由两层磷脂组成。膜的骨架是什么？\n\n[Shown to the learner on a card]\n"
                         "A. 磷脂双分子层\nB. 纤维素", expand_message_context(row)[0]["content"])

    async def test_a_question_that_nobody_can_answer_any_more_ends_its_turn_as_before(self):
        # Stopped by the learner; an approval, which only its own command may
        # take; a request that an ordinary message would not go on with.
        turn = await self.killed_at_a_card()
        self.assertTrue(await self.app.service.cancel_turn(turn["id"], command_id="stop"))
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True, answer="请选择：")
        turn = await self.killed_at_a_card(question_id="terminal_permission")
        self.assertEqual(1, await self.recovered())
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        turn = await self.killed_at_a_card(
            ask=lambda text: self.app.send(text, capability="deep_solve"))
        self.assertEqual(1, await self.recovered())
        await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        await self.assertNextSendWorks()

    async def test_a_question_asked_by_a_regenerate_does_not_replace_the_good_answer(self):
        await self.assertNextSendWorks()
        good = (await self.app.store.get_messages("s"))[-1]
        turn = await self.killed_at_a_card(
            ask=lambda _: self.app.regenerate(target_assistant_id=good["id"]))
        self.assertEqual(1, await self.recovered())
        self.assertEqual("failed", (await self.app.store.get_turn(turn["id"]))["status"])
        self.assertIn(good["id"], [m["id"] for m in await self.app.store.get_messages("s")])

    async def test_a_running_answer_goes_on_when_saving_it_fails_for_a_while(self):
        going = asyncio.Event()

        async def answer(context, bus):
            await bus.content("前半，", source="chat")
            await going.wait()
            await bus.content("后半。", source="chat")

        self.cap.script(answer)
        turn = await self.app.send("问题")
        real, refused = self.app.store.append_events, []

        async def append_events(*args, **kwargs):
            if len(refused) < 2:
                refused.append(1)
                raise sqlite3.OperationalError("database is locked")
            return await real(*args, **kwargs)

        self.app.store.append_events = append_events
        await self.saved(turn["id"], "前半，")
        self.assertEqual(2, len(refused))
        going.set()
        await self.assertJourneyHealthy(turn["id"], status="completed", answer="前半，后半。")

    async def test_worker_lost_after_a_tool_ran_is_never_auto_regenerated(self):
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        self.app = Journey(self.db, self.cap, quick_renewal=True)

        async def write_then_hang(context, bus):
            await bus.tool_call("shell", {"command": "mkdir notes"}, source="chat")
            await bus.tool_result("shell", "ok", source="chat")
            await bus.content("建好了", source="chat")
            await asyncio.Event().wait()

        self.cap.script(write_then_hang)
        turn = await self.app.send("建个目录")
        await self.streamed(turn["id"], "建好了")
        renew = self.app.coordinator.renew_turn
        self.app.coordinator.renew_turn = AsyncMock(return_value=None)
        await self.worker_stopped()
        self.app.expire_lease(turn["id"])
        self.assertEqual(1, await TurnRecoveryService(self.app.coordinator, self.app.store).recover_once())
        _, events = await self.assertJourneyHealthy(turn["id"], status="failed", retryable=True)
        for event in [e for e in events if e["type"] in ("error", "done")]:
            self.assertIs(False, event["metadata"].get("auto_retry"), event)
            self.assertIs(True, event["metadata"].get("side_effects"), event)
        self.app.coordinator.renew_turn = renew
        await self.assertNextSendWorks()

    async def test_failure_after_lease_loss_writes_nothing(self):
        """An owner that lost its fencing token leaves the outcome to recovery."""
        from deeptutor.runtime.coordination.recovery import TurnRecoveryService

        self.app = Journey(self.db, self.cap)
        store = self.app.store
        real_add, real_link = store.add_message, store.link_turn_message
        calls = {"assistant": 0, "link": 0}

        async def add_message(*args, **kwargs):
            role = kwargs.get("role", args[1] if len(args) > 1 else "")
            if role == "assistant":
                calls["assistant"] += 1
                for execution in self.app.runtime._executions.values():
                    execution.lease_lost = True  # the coordinator dropped the lease
                raise sqlite3.OperationalError("database is locked")
            return await real_add(*args, **kwargs)

        async def link_turn_message(*args, **kwargs):
            calls["link"] += 1
            return await real_link(*args, **kwargs)

        store.add_message, store.link_turn_message = add_message, link_turn_message
        self.cap.script(say("写到这里"))
        turn = await self.app.send("问题")
        await self.app.settle(turn["id"])
        self.assertEqual(1, calls["assistant"], "no second answer row after the lease was lost")
        self.assertEqual(0, calls["link"])
        self.assertEqual("running", (await store.get_turn(turn["id"]))["status"])
        store.add_message, store.link_turn_message = real_add, real_link
        self.app.expire_lease(turn["id"])
        await TurnRecoveryService(self.app.coordinator, store).recover_once()
        reopened = await self.app.service.check_active_turn("s")
        self.assertNotEqual("running", (reopened or {}).get("status"))
        await self.assertNextSendWorks()

    async def test_process_killed_then_next_send_reclaims_the_conversation(self):
        # A row left "running" by a killed process, with no lease anywhere.
        await self.app.store.begin_turn("s", capability="chat", turn_id="orphan", owner_id="dead",
                                        fencing_token=1)
        await self.app.store.add_message("s", "user", "被打断的问题", metadata={"turn_id": "orphan"})
        reopened = await self.app.service.check_active_turn("s")
        self.assertEqual("recovering", reopened["status"])
        await self.assertNextSendWorks()
        orphan = await self.app.store.get_turn("orphan")
        self.assertEqual("failed", orphan["status"])
        events = await self.app.stream("orphan")
        for where, text in self.visible_texts(events):
            self.assertLearnerSafe(text, where)

    async def test_stop_of_an_orphaned_turn_frees_the_conversation(self):
        await self.app.store.begin_turn("s", capability="chat", turn_id="orphan", owner_id="dead",
                                        fencing_token=1)
        self.assertTrue(await self.app.service.cancel_turn("orphan", command_id="stop"))
        self.assertIsNone(await self.app.store.get_active_turn("s"))
        await self.assertNextSendWorks()


class ScheduledTaskTests(JourneyCase):
    """A task the learner scheduled runs as a turn of its conversation (ADR 0041)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from deeptutor.services.cron import executor, service, started

        self.started = started
        started._started.clear()
        account = NS(id="fixture", is_admin=True, scope=NS(user_id="fixture"))
        for target, value in (
            ("deeptutor.multi_user.paths.user_context", lambda _user: nullcontext()),
            ("deeptutor.multi_user.context.get_current_user", lambda: account),
            ("deeptutor.services.workspace.context.workspace_context", lambda _id: nullcontext()),
            ("deeptutor.services.workspace.context.data_workspace_ids", lambda: [""]),
            ("deeptutor.app.container.get_application_container", lambda: NS(
                store_provider=NS(get=lambda: self.app.store), turns=self.app.service)),
            ("deeptutor.services.cron.service._STARTUP_GRACE_MS", 0),
            ("deeptutor.services.cron.service._BUSY_RETRY_MS", 0),
            ("deeptutor.services.cron.service._RETRY_DELAYS_MS", (0, 0, 0)),
        ):
            self.enterContext(patch(target, value))
        self.service, self.execute = service, executor.execute_job
        self.cron = self.scheduler()

    def scheduler(self, on_job=None):
        """The scheduler of one run of the app, on the same stored jobs."""
        return self.service.CronService(self.dir / "jobs.sqlite3", on_job=on_job or self.execute)

    def schedule(self, message="提醒我复习细胞膜", *, due_in=-1, **owner):
        job = self.cron.add_job(
            name="复习", message=message,
            schedule=self.service.CronSchedule(kind="at", at_ms=self.service._now_ms() + 60_000),
            owner=self.service.CronOwner(kind="chat", session_id="s", language="en", **owner),
        )
        job.state.next_run_at_ms = job.schedule.at_ms = self.service._now_ms() + due_in * 1000
        self.cron.repository.upsert(self.service.asdict(job))
        return job

    async def rows(self, role="user", session_id="s"):
        return [m for m in await self.app.store.get_messages(session_id) if m["role"] == role]

    async def test_a_due_task_is_a_turn_of_its_conversation_and_changes_no_setting(self):
        kept = {"knowledge_bases": ["细胞"], "capability": "deep_solve", "notebook_references": [{"n": 1}]}
        await self.app.store.update_session_preferences("s", kept)
        before = (await self.app.store.get_session("s"))["preferences"]
        self.cap.script(say("该复习细胞膜了。"))
        job = self.schedule()
        seen, _ = self.started.started_since("fixture", None)
        await self.cron._tick()

        (question,) = await self.rows()
        self.assertIn("提醒我复习细胞膜", question["content"])
        self.assertIn("约定时间", question["content"])
        self.assertLearnerSafe(question["content"].replace(job.message, ""), "the question of a due task")
        # The page of this account hears of it, and finds the question there.
        _, news = self.started.started_since("fixture", seen)
        self.assertEqual([("s", "复习")], [(item["session_id"], item["name"]) for item in news])
        self.assertEqual([], self.started.started_since("somebody-else", None)[1])
        await self.assertJourneyHealthy(news[0]["turn_id"], status="completed", answer="该复习细胞膜了。")

        self.assertEqual([], self.scheduler().list_jobs())
        context = self.cap.contexts[-1]
        self.assertEqual(job.id, context.metadata["cron_job_id"])
        self.assertEqual("workspace", context.metadata["_harness_workspace_access"])
        self.assertEqual(["细胞"], context.knowledge_bases)
        after = (await self.app.store.get_session("s"))["preferences"]
        self.assertEqual({k: before[k] for k in kept}, {k: after[k] for k in kept})
        await self.assertNextSendWorks()

    async def test_the_account_stream_names_the_turn_and_is_never_silent(self):
        try:
            from deeptutor.api.routers import task_board
        except Exception as exc:  # no fastapi in this environment
            self.skipTest(str(exc))
        board = NS(revision=lambda: 0, read=lambda: NS(revision=0, model_dump_json=lambda: "{}"))
        sleep = asyncio.sleep
        for target, value in (
            ("get_task_board_store", lambda: board),
            ("asyncio", NS(to_thread=asyncio.to_thread, sleep=lambda _seconds: sleep(0))),
        ):
            self.enterContext(patch.object(task_board, target, value))
        response = await task_board.board_events(NS(is_disconnected=AsyncMock(return_value=False)))
        chunks = response.body_iterator
        self.assertIn("data: {}", await anext(chunks))
        # The page takes a stream that says nothing for dead, so it must hear this.
        self.assertEqual("event: alive\ndata: 1\n\n", await anext(chunks))
        self.schedule()
        await self.cron._tick()
        while "scheduled-turn" not in (chunk := await anext(chunks)):
            pass
        name, data = chunk.strip().split("\n")
        self.assertEqual("event: scheduled-turn", name)
        self.assertEqual("s", json.loads(data.removeprefix("data: "))["session_id"])
        await chunks.aclose()

    async def test_only_a_turn_with_the_current_default_passes_it_on(self):
        self.schedule(file_access="default")
        await self.cron._tick()
        self.assertIsNone(self.cap.contexts[-1].metadata["_harness_workspace_access"])

    async def test_a_task_due_during_an_answer_waits_for_it(self):
        gate = asyncio.Event()
        self.cap.script(hang("还在写", gate=gate), say("到时间了。"))
        turn = await self.app.send("一个长问题")
        await self.streamed(turn["id"], "还在写")
        self.schedule()
        for _ in range(3):
            await self.cron._tick()
        (waiting,) = self.scheduler().list_jobs()
        self.assertEqual([], waiting.state.run_history)
        self.assertEqual(1, len(await self.rows()))
        gate.set()
        await self.app.settle(turn["id"])
        await self.cron._tick()
        self.assertEqual(2, len(await self.rows()))
        self.assertEqual([], self.scheduler().list_jobs())

    async def test_a_task_due_while_a_question_waits_for_the_learner_says_so_once(self):
        turn = await self.app.send("问题")
        await self.app.settle(turn["id"])
        busy = AsyncMock(side_effect=RuntimeError("Session already has an active turn: t"))
        self.enterContext(patch.object(self.app.service, "start_turn", busy))
        self.enterContext(patch.object(
            self.app.store, "get_active_turn", AsyncMock(return_value={"status": "waiting_input"})))
        self.schedule()
        for _ in range(3):
            await self.cron._tick()
        self.assertEqual(3, busy.await_count)
        _, news = self.started.started_since("fixture", None)
        self.assertEqual([True], [item["waiting"] for item in news])
        self.assertEqual(1, len(self.scheduler().list_jobs()))

    async def test_a_task_missed_while_the_app_was_closed_runs_after_the_next_start(self):
        self.schedule(due_in=-3600)
        self.cron = self.scheduler()
        await self.cron.start()
        self.addAsyncCleanup(self.cron.stop)

        async def delivered():
            return bool(await self.rows()) and not self.scheduler().list_jobs()

        await self.wait_until(delivered, "the missed task runs")
        self.assertEqual(1, len(await self.rows()))

    async def test_a_stop_between_the_start_and_the_removal_does_not_run_a_task_twice(self):
        job = self.schedule()
        self.assertEqual(("ok", None), await self.execute(job))
        self.cron = self.scheduler()
        await self.cron._tick()
        self.assertEqual(1, len(await self.rows()))
        self.assertEqual([], self.scheduler().list_jobs())

    async def test_an_undelivered_reminder_stays_and_a_deleted_conversation_ends_it(self):
        answers = iter([("error", "no model"), ("skipped", "not running"), ("ok", None)])

        async def on_job(_job):
            return next(answers)

        self.schedule()
        self.cron = self.scheduler(on_job)
        for left in (1, 1, 0):
            await self.cron._tick()
            self.assertEqual(left, len(self.scheduler().list_jobs()))

        # Nothing is tried for ever.
        async def refuse(_job):
            return "error", "no model"

        self.schedule()
        for start in range(self.service._MAX_RUN_HISTORY):
            self.assertEqual(1, len(self.scheduler().list_jobs()), start)
            self.cron = self.scheduler(refuse)
            await self.cron._tick()
        self.assertEqual([], self.scheduler().list_jobs())

        self.cron = self.scheduler()
        self.schedule()
        await self.app.store.delete_session("s")
        await self.cron._tick()
        self.assertEqual([], self.scheduler().list_jobs())
        self.assertEqual(0, self.cap.calls)

    async def test_the_tool_counts_from_now_and_a_due_task_schedules_no_other(self):
        from deeptutor.tools.cron_tool import run_cron_action

        owner = {"_cron_owner": {"kind": "chat", "session_id": "s"}, "action": "schedule", "message": "喝水"}
        self.enterContext(patch("deeptutor.tools.cron_tool.get_cron_service", lambda: self.cron))
        self.assertTrue(run_cron_action({**owner, "after_seconds": 1200}).ok)
        (job,) = self.cron.list_jobs()
        self.assertAlmostEqual(1200, job.schedule.at_ms / 1000 - time.time(), delta=5)
        late = run_cron_action({**owner, "at": "2020-01-01T09:00"})
        self.assertFalse(late.ok)
        self.assertIn(f"It is now {time.strftime('%Y-%m-%d')}", late.text)
        self.assertFalse(run_cron_action({**owner, "after_seconds": 60, "_cron_in_context": True}).ok)


class LegacyRowTests(JourneyCase):
    async def test_old_rows_with_raw_provider_text_replay_calmly(self):
        raw = ("Traceback (most recent call last): openai.BadRequestError: Error code: 400 - "
               "{'error': {'code': 'INVALID_REQUEST', 'message': 'tool_call_id call_9'}}")
        await self.app.store.begin_turn("s", capability="chat", turn_id="legacy", owner_id="", fencing_token=0)
        await self.app.store.append_events("legacy", [
            {"seq": 1, "type": "content", "source": "chat", "content": "旧的部分回答", "metadata": {}},
            {"seq": 2, "type": "error", "source": "chat", "content": raw,
             "metadata": {"turn_terminal": True, "status": "failed", "error_code": "SERVER",
                          "retryable": False, "execution_error": {"code": "SERVER", "message": raw}}},
            {"seq": 3, "type": "done", "source": "chat", "content": "",
             "metadata": {"status": "failed", "error": raw, "retryable": False}},
        ], fencing_token=0)
        await self.app.store.transition_turn("legacy", "failed", expected_status="running", error=raw,
                                             failure_code="SERVER", retryable=False)
        for events in (await self.app.stream("legacy"), [e async for e in self.app.runtime.subscribe_turn("legacy")]):
            for where, text in self.visible_texts(events):
                self.assertLearnerSafe(text, where)
            done = [e for e in events if e["type"] == "done"][-1]
            self.assertTrue(done["metadata"]["retryable"])
            self.assertNotIn("Traceback", json.dumps(events, ensure_ascii=False))
        # A row with an error but no events (oldest builds).
        await self.app.store.begin_turn("s", capability="chat", turn_id="bare", owner_id="", fencing_token=0)
        await self.app.store.transition_turn("bare", "failed", expected_status="running", error=raw)
        events = [e async for e in self.app.runtime.subscribe_turn("bare")]
        self.assertEqual(["error", "done"], [e["type"] for e in events])
        for where, text in self.visible_texts(events):
            self.assertLearnerSafe(text, where)
        self.assertTrue(events[-1]["metadata"]["retryable"])
        await self.assertNextSendWorks()


class RejectionDescriptionTests(unittest.TestCase):
    """What the WebSocket router sends for a turn refused before it starts."""

    def test_every_refusal_is_calm_structured_and_localized(self):
        from deeptutor.reading.source_revision import ReadingRevisionConflict
        from deeptutor.services.session.protocol import ActiveTurnConflict
        from deeptutor.services.session.turn_rejection import (
            TurnInputRequired,
            TurnModelRequired,
            describe_rejection,
        )
        from pydantic import BaseModel, ValidationError

        class Strict(BaseModel):
            n: int

        try:
            Strict(n="x")
        except ValidationError as exc:
            invalid = exc
        cases = [
            (ActiveTurnConflict("Session already has an active turn"), "", True),
            (RuntimeError("Session already has an active or recovering turn"), "", True),
            (RuntimeError("DeepSteam is preparing an update; try again after it reconnects"), "", True),
            (RuntimeError("Conversation not found in this workspace."), "", False),
            (ReadingRevisionConflict("zh"), "execution_source_context_changed", False),
            (RuntimeError("MASTERY_BINDING_CHANGED: x"), "mastery_binding_changed", True),
            (TurnInputRequired(), "input_required", False),
            (TurnModelRequired("Select a default model first."), "model_selection_required", True),
            (invalid, "", False),
            (OSError("database is locked"), "", True),
            (KeyError("payload"), "", True),
        ]
        for exc, cause, retryable in cases:
            for language in ("zh", "en", "ja"):
                with self.subTest(exc=type(exc).__name__, language=language):
                    described = describe_rejection(exc, language=language)
                    metadata = described["metadata"]
                    self.assertEqual(cause, metadata["cause_code"])
                    self.assertIs(retryable, metadata["retryable"])
                    self.assertIn(metadata["error_code"], {"start_turn_rejected"})
                    self.assertEqual([], learner_text_problems(described["content"], language))
                    self.assertNotIn(str(exc)[:12] or "\x00", described["content"])


class RouterTests(unittest.IsolatedAsyncioTestCase):
    """The WebSocket router keeps the socket alive and sends calm protocol errors."""

    async def _drive(self, commands, turns):
        from deeptutor.api.routers import unified_ws
        from fastapi import WebSocketDisconnect

        sent = []
        incoming = [json.dumps(c) for c in commands]

        class Socket:
            app = NS(state=NS(application_container=NS(turns=turns)))

            async def accept(self):
                return None

            async def receive_text(self):
                await asyncio.sleep(0.01)
                if incoming:
                    return incoming.pop(0)
                raise WebSocketDisconnect()

            async def send_text(self, text):
                sent.append(json.loads(text))

        auth = types.ModuleType("deeptutor.api.routers.auth")
        auth.ws_auth_failed = object()
        auth.ws_require_auth = AsyncMock(return_value=None)
        auth.enter_workspace = lambda _ws: None
        with patch.dict(sys.modules, {auth.__name__: auth}):
            await unified_ws.unified_websocket(Socket())
        return sent

    async def test_refused_start_and_regenerate_send_structured_calm_errors(self):
        from deeptutor.api.contracts.turn_protocol import PROTOCOL_VERSION
        from deeptutor.reading.source_revision import ReadingRevisionConflict

        failures = iter([
            RuntimeError("MASTERY_BINDING_CHANGED: Traceback raw"),
            KeyError("boom"),
            ReadingRevisionConflict("en"),
        ])

        async def start_turn(_payload):
            raise next(failures)

        async def regenerate_last_turn(_session, overrides=None):
            raise ValueError("Error code: 400 - INVALID_REQUEST")

        turns = NS(start_turn=start_turn, regenerate_last_turn=regenerate_last_turn)
        base = {"protocol_version": PROTOCOL_VERSION, "session_id": "s", "language": "zh"}
        sent = await self._drive([
            {**base, "type": "start_turn", "content": "a"},
            {**base, "type": "start_turn", "content": "b"},
            {**base, "type": "start_turn", "content": "c", "language": "en"},
            {"protocol_version": PROTOCOL_VERSION, "type": "regenerate", "session_id": "s",
             "overrides": {"language": "en"}},
            {"protocol_version": PROTOCOL_VERSION, "type": "ping"},
        ], turns)
        errors = [m for m in sent if m["type"] == "protocol_error"]
        self.assertEqual(4, len(errors), sent)
        self.assertEqual("pong", sent[-1]["type"], "the socket stayed open")
        expected = [
            ("start_turn_rejected", "mastery_binding_changed", True, "zh"),
            ("start_turn_rejected", "", True, "zh"),
            ("start_turn_rejected", "execution_source_context_changed", False, "en"),
            ("regenerate_rejected", "", True, "en"),
        ]
        for message, (code, cause, retryable, language) in zip(errors, expected):
            self.assertEqual(code, message["error_code"])
            self.assertEqual(
                {"error_code": code, "cause_code": cause, "retryable": retryable},
                {k: message["metadata"][k] for k in ("error_code", "cause_code", "retryable")},
            )
            self.assertEqual(message["content"], message["message"])
            self.assertEqual([], learner_text_problems(message["content"], language), message)

    async def test_failing_subscription_and_unexpected_command_error_keep_socket(self):
        from deeptutor.api.contracts.turn_protocol import PROTOCOL_VERSION

        async def subscribe_turn(_turn_id, after_seq=0):
            raise RuntimeError("sqlite3.OperationalError: database is locked")
            yield  # pragma: no cover

        async def check_active_turn(_session):
            raise RuntimeError("Traceback: boom")

        turns = NS(subscribe_turn=subscribe_turn, check_active_turn=check_active_turn)
        sent = await self._drive([
            {"protocol_version": "1.0", "type": "ping"},  # a window left open across an update
            {"protocol_version": PROTOCOL_VERSION, "type": "no_such_command"},
            {"protocol_version": PROTOCOL_VERSION, "type": "subscribe_turn", "turn_id": "t"},
            {"protocol_version": PROTOCOL_VERSION, "type": "check_active_turn", "session_id": "s"},
            {"protocol_version": PROTOCOL_VERSION, "type": "ping"},
        ], turns)
        self.assertEqual("pong", sent[-1]["type"], sent)
        errors = [m for m in sent if m["type"] == "protocol_error"]
        self.assertEqual(4, len(errors), sent)
        self.assertEqual(["client_outdated", "client_outdated"],
                         [m["metadata"]["reason"] for m in errors[:2]])
        self.assertEqual([False, False], [m["retryable"] for m in errors[:2]])
        for message in errors[:2]:
            self.assertEqual([], learner_text_problems(message["content"], "en"))
        errors = errors[2:]
        # Neither code is terminal for a pending message on the client.
        self.assertEqual(["subscription_failed", "internal_error"], [m["error_code"] for m in errors])
        for message in errors:
            self.assertTrue(message["metadata"]["retryable"])
            self.assertEqual([], learner_text_problems(message["content"], "en"))
            self.assertNotIn("Traceback", message["content"])
            self.assertNotIn("sqlite", message["content"])


class HarnessExecutionDeadlineTests(unittest.IsolatedAsyncioTestCase):
    """integration/harness_execution.py: a stuck Host task ends calmly and bounded."""

    def setUp(self):
        from integration import harness_execution

        self.he = harness_execution

    def _client(self, pages):
        client = self.he.ExecutionClient(transport=NS(token=lambda: "x" * 48))
        calls = []

        async def request(method, path, body=None):
            calls.append((method, path))
            if method == "POST" and path == "":
                return {"task": {"id": "t1", "status": "running", "run_id": "r1"}}
            if method == "POST":
                return {}
            return pages(len(calls))

        client.request = request
        return client, calls

    async def _execute(self, client):
        return await client.execute(text="q", workspace_id="w", source="learning", task_key="k",
                                    owner="o", llm_selection={})

    async def test_running_task_without_progress_ends_with_retryable_stall(self):
        client, calls = self._client(lambda n: {"task": {"id": "t1", "status": "running", "run_id": "r1",
                                                          "updated_at": 1}, "events": [], "next_seq": 0})
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "0.4"}):
            with self.assertRaises(self.he.HarnessError) as caught:
                await asyncio.wait_for(self._execute(client), 5)
        self.assertEqual("execution_task_stalled", caught.exception.code)
        # Ended as a resumable failure (not a learner Stop), so Continue can
        # pick up its saved progress.
        self.assertIn(("POST", "/t1/cancel"), calls, "the stuck Host task is asked to stop")
        self.assertEqual("harness_unavailable", recovery.cause_of(caught.exception))
        self.assertTrue(recovery.CAUSE_RETRYABLE["harness_unavailable"])
        self.assertTrue(recovery.cause_blocks_retry("harness_unavailable", caught.exception.code))

    async def test_cancelling_task_is_bounded_separately(self):
        client, _ = self._client(lambda n: {"task": {"id": "t1", "status": "cancelling", "run_id": "r1"},
                                            "events": [], "next_seq": 0})
        with patch.dict(os.environ, {self.he.CANCEL_SECONDS_ENV: "0.3", self.he.STALL_SECONDS_ENV: "60"}):
            with self.assertRaises(self.he.HarnessError):
                await asyncio.wait_for(self._execute(client), 5)

    async def test_a_long_task_that_keeps_progressing_is_not_cut(self):
        def page(n):
            if n > 12:
                return {"task": {"id": "t1", "status": "completed", "run_id": "r1"}, "events": [],
                        "next_seq": n}
            return {"task": {"id": "t1", "status": "running", "run_id": "r1"},
                    "events": [{"seq": n, "type": "progress"}], "next_seq": n}

        client, _ = self._client(page)
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "0.4"}):
            task = await asyncio.wait_for(self._execute(client), 10)
        self.assertEqual("completed", task["status"])

    async def test_active_background_job_is_not_a_stall(self):
        # The model finished its reply; a build keeps running with no new event.
        def page(n):
            if n > 12:
                return {"task": {"id": "t1", "status": "completed", "run_id": "r1"}, "events": [],
                        "next_seq": 0, "jobs": [], "active_job_count": 0}
            return {"task": {"id": "t1", "status": "running", "run_id": "r1", "updated_at": 1},
                    "events": [], "next_seq": 0,
                    "jobs": [{"id": "j1", "status": "running", "started_at": 1}], "active_job_count": 1}

        client, calls = self._client(page)
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "0.4"}):
            task = await asyncio.wait_for(self._execute(client), 10)
        self.assertEqual("completed", task["status"])
        self.assertNotIn(("POST", "/cancel-admission"), calls)

    async def test_job_output_counts_as_progress_and_a_hung_job_is_still_bounded(self):
        def changing(n):
            if n > 12:
                return {"task": {"id": "t1", "status": "completed", "run_id": "r1"}, "events": [],
                        "next_seq": 0}
            return {"task": {"id": "t1", "status": "running", "run_id": "r1", "updated_at": 1},
                    "events": [], "next_seq": 0,
                    "jobs": [{"id": "j1", "status": "running", "output_bytes": n}], "active_job_count": 1}

        client, _ = self._client(changing)
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "0.4", self.he.JOB_STALL_SECONDS_ENV: "0.4"}):
            task = await asyncio.wait_for(self._execute(client), 10)
        self.assertEqual("completed", task["status"])

        hung = lambda n: {"task": {"id": "t1", "status": "running", "run_id": "r1", "updated_at": 1},
                          "events": [], "next_seq": 0,
                          "jobs": [{"id": "j1", "status": "running"}], "active_job_count": 1}
        client, _ = self._client(hung)
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "0.3", self.he.JOB_STALL_SECONDS_ENV: "0.6"}):
            with self.assertRaises(self.he.HarnessError) as caught:
                await asyncio.wait_for(self._execute(client), 5)
        self.assertEqual("execution_task_stalled", caught.exception.code)
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "900", self.he.JOB_STALL_SECONDS_ENV: ""}):
            self.assertGreaterEqual(self.he.job_stall_limit_seconds(), 900)

    def test_limits_are_configurable_and_default_generous(self):
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "", self.he.CANCEL_SECONDS_ENV: "nope"}):
            self.assertGreaterEqual(self.he.stall_limit_seconds(), 600)
            self.assertGreater(self.he.cancel_limit_seconds(), 0)
        with patch.dict(os.environ, {self.he.STALL_SECONDS_ENV: "42"}):
            self.assertEqual(42.0, self.he.stall_limit_seconds())


class SilentRecoveryTests(unittest.IsolatedAsyncioTestCase):
    """agents/loop/agent_loop.py: recovered failures stay invisible to the learner."""

    def test_agent_loop_retry_shows_no_progress_line(self):
        source = (PKG / "agents" / "loop" / "agent_loop.py").read_text("utf-8")
        self.assertNotIn("notices.provider_retry", source)
        self.assertNotIn("notices.capability_finish_rejected", source)

    async def test_salvaged_step_failure_shows_no_raw_error(self):
        from deeptutor.agents.loop import agent_loop

        progress = []

        class Stream:
            async def progress(self, content, **kwargs):
                progress.append(content)

        loop = object.__new__(agent_loop.AgentLoop)
        loop.context, loop.stream, loop.source, loop.stage = NS(language="zh"), Stream(), "chat", "responding"
        loop.pipeline = NS(
            _t=lambda key, default="", **_: default,
            _capability_finish_instruction=lambda *_: "",
            _capability_settle_finish=AsyncMock(return_value=True),
            _finish_exhausted_instruction=lambda: "finish now",
            loop_max_tokens=1024,
        )
        loop._call_llm = AsyncMock(return_value=agent_loop.LLMCallResult(text="整理好的回答。"))
        loop._finalize_finish = AsyncMock(return_value=agent_loop.LoopOutcome("整理好的回答。", True))
        loop._clean = lambda text: text
        outcome = await loop._forced_finish(
            [{"role": "user", "content": "q"}], agent_loop.AgentLoopState(),
            reason="error", error="Error code: 502 - {'code': 'INVALID_REQUEST', 'message': 'sk-x'}",
        )
        self.assertTrue(outcome.completed)
        self.assertFalse(any("502" in text or "INVALID" in text for text in progress), progress)


if __name__ == "__main__":
    unittest.main(verbosity=2)
