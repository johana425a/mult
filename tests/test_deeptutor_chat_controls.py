"""Offline DeepSteam / DeepTutor checks. Run with the bundled Python and -I -B."""
import asyncio
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "runtime" / "deeptutor-packages"


def setUpModule():
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    home = stack.enter_context(tempfile.TemporaryDirectory())
    stack.enter_context(patch.dict(os.environ, {
        key: home for key in (
            "DEEPTUTOR_HOME", "DEEPTUTOR_WORKSPACE_ROOT", "DEEPSTEAM_STATE_ROOT",
            "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
        )
    }))
    stack.enter_context(patch.object(sys, "path", [str(PACKAGES), str(ROOT), *sys.path]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)
    from deeptutor.services.subagent import models

    if not Path(models.__file__).is_relative_to(PACKAGES):
        raise AssertionError("DeepSteam uses runtime/deeptutor-packages before site-packages")


class HarnessBackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_detect_the_shared_host_without_a_cli(self):
        from deeptutor.api.routers.subagents import sync_backend
        from deeptutor.services.subagent import models
        from integration import harness_execution

        host = AsyncMock(return_value={"dependencies": []})
        with patch.object(harness_execution, "ExecutionClient", return_value=NS(transport=NS(host=host))), \
                patch.object(models, "probe_version", side_effect=AssertionError("no CLI")):
            options = await models.sync_backend_options("deepseek_harness")
            self.assertTrue(options.available)
            self.assertFalse(options.allow_custom_model)
            self.assertEqual([], options.efforts)
            host.assert_awaited_once_with("GET", "/workspace-dependencies", timeout=5)
            self.assertFalse(models.get_backend("deepseek_harness").local_cli)
            self.assertTrue((await sync_backend("deepseek_harness"))["available"])
            host.side_effect = OSError("offline")
            unavailable = await models.sync_backend_options("deepseek_harness")
            self.assertFalse(unavailable.available)
            self.assertIn("Host", unavailable.detail)

    async def test_fresh_questions_are_independent_and_explicit_retries_are_stable(self):
        from deeptutor.services.subagent import get_backend
        from deeptutor.services import workspace
        from integration import harness_execution

        svc = Mock()
        svc.general_binding.return_value = NS(workspace_id="general")
        svc.validate_chat_binding.side_effect = lambda wid: NS(workspace_id=wid)
        run = AsyncMock(return_value={"id": "task-abc", "status": "completed", "result": "done"})
        backend = get_backend("deepseek_harness")
        with patch.object(workspace, "get_content_workspace_service", return_value=svc), \
                patch.object(harness_execution, "execute_native_task", run):
            for _ in range(2):
                await backend.consult("same", on_event=AsyncMock())
            for _ in range(2):
                await backend.consult("same", on_event=AsyncMock(), session_id="task-abc",
                                      request_id="turn-2:1", workspace_id="selected")
            run.return_value = {"id": "task-bad", "status": "failed", "error": {"message": "offline"}}
            failed = await backend.consult("failed", on_event=AsyncMock())
        calls = [call.kwargs for call in run.await_args_list]
        self.assertNotEqual(calls[0]["task_key"], calls[1]["task_key"])
        self.assertEqual("general", calls[0]["workspace_id"])
        self.assertEqual(calls[2]["task_key"], calls[3]["task_key"])
        self.assertEqual("selected", calls[2]["workspace_id"])
        self.assertEqual("task-abc", calls[2]["continuation_task_id"])
        self.assertIsNone(failed.session_id)
        self.assertEqual("offline", failed.error)
        svc.current_binding.assert_not_called()

    async def test_parallel_consults_share_order_and_resume_pointer(self):
        from deeptutor.capabilities.subagent.tools import ConsultSubagentTool
        from deeptutor.services import subagent

        seen = []

        async def consult(question, **kwargs):
            seen.append((kwargs["session_id"], kwargs["request_id"], kwargs["workspace_id"]))
            await asyncio.sleep(0)
            return subagent.ConsultResult(final_text="answer", session_id=f"task-{len(seen)}")

        backend = NS(kind="deepseek_harness", consult=consult)
        tool = ConsultSubagentTool()
        spec = {"kind": backend.kind, "state": {}, "budget": 2, "turn_id": "t", "workspace_id": "w"}
        with patch.object(subagent, "get_backend", return_value=backend):
            answers = await asyncio.gather(
                *(tool.execute(question=str(i), _subagent=spec) for i in range(3))
            )
        self.assertEqual([(None, "t:1", "w"), ("task-1", "t:2", "w")], seen)
        self.assertEqual([True, True, False], [result.success for result in answers])

    async def _sidebar(self, consult):
        from deeptutor.api.routers import subagents
        from deeptutor.services import subagent

        metadata = {"type": subagents.SUBAGENT_KB_TYPE, "agent_kind": "deepseek_harness"}
        with patch.object(subagents, "account_kb_manager", return_value=NS(get_metadata=lambda _: metadata)), \
                patch.object(subagent, "get_backend", return_value=NS(consult=consult)), \
                patch.object(subagents, "load_subagent_settings", return_value=subagent.SubagentSettings()):
            return await subagents.message_connection("agent", subagents.SubagentMessageRequest(message="hi"))

    async def test_closing_sidebar_on_first_frame_cancels_admission(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def consult(*args, **kwargs):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        response = await self._sidebar(consult)
        await anext(response.body_iterator)
        await asyncio.wait_for(entered.wait(), 1)
        await response.body_iterator.aclose()
        self.assertTrue(cancelled.is_set())

    async def test_sidebar_reports_host_failure_before_done(self):
        from deeptutor.services.subagent import ConsultResult
        response = await self._sidebar(AsyncMock(return_value=ConsultResult(success=False, error="offline")))
        frames = [json.loads(line) async for line in response.body_iterator]
        self.assertEqual({"channel": "error", "text": "offline"}, frames[-2])
        self.assertFalse(frames[-1]["success"])


class ChatControlTests(unittest.IsolatedAsyncioTestCase):
    def service(self, store, coordinator):
        from deeptutor.app.service import TurnApplicationService
        return TurnApplicationService(NS(get=lambda: store), NS(get=lambda _: None), coordinator)

    async def test_main_loop_delegates_directly_to_harness(self):
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from integration import harness_turn
        pipeline = AgenticLoopPipeline.__new__(AgenticLoopPipeline)
        pipeline.emit_result = False
        context = UnifiedContext()
        context.runtime.workspace = WorkspaceRuntimeContext(workspace_id="w")
        stream = object()
        run = AsyncMock(return_value=NS(final_text="ok", completed=True))
        with patch.dict(os.environ, DEEPSTEAM_HARNESS_CORE="1"), patch.object(harness_turn, "run_pipeline", run):
            result = await pipeline.run(context, stream)
        run.assert_awaited_once_with(pipeline, context, stream)
        self.assertEqual({"response": "ok", "completed": True, "engine": "harness"}, result)

    async def test_stop_during_insert_joins_one_write_and_keeps_real_id(self):
        from deeptutor.services.session.turns.executor import _insert_turn_message
        entered, finish = asyncio.Event(), asyncio.Event()
        ids = {}

        async def insert(**row):
            entered.set()
            await finish.wait()
            return 42

        store = NS(add_message=AsyncMock(side_effect=insert))
        task = asyncio.create_task(_insert_turn_message(store, ids, role="assistant"))
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        finish.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual({"assistant_message_id": 42}, ids)
        store.add_message.assert_awaited_once()

    async def test_terminal_row_does_not_preempt_durable_done_ids(self):
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        owner = MemoryCoordinator()
        lease = await owner.acquire_turn("t", "s", "local")
        store = NS(get_turn=AsyncMock(return_value={"status": "completed"}), get_events=AsyncMock(return_value=[]))
        service = self.service(store, owner)
        pending = asyncio.create_task(anext(service.subscribe_turn("t")))
        await asyncio.sleep(0.01)
        self.assertFalse(pending.done())
        await owner.publish_event("t", {"type": "done", "metadata": {"status": "completed", "assistant_message_id": 24}})
        frame = await asyncio.wait_for(pending, 1)
        self.assertEqual(24, frame["metadata"]["assistant_message_id"])
        await owner.release_turn(lease)

    async def test_reconnect_replays_late_title_and_terminal_id(self):
        done = {"type": "done", "seq": 1, "metadata": {"status": "completed", "user_message_id": 1}}
        title = {"type": "session_meta", "seq": 2, "metadata": {"title": "late"}}
        store = NS(get_turn=AsyncMock(return_value={"status": "completed"}),
                   get_events=AsyncMock(side_effect=[[done], [title]]))
        owner = NS(read_events=AsyncMock(return_value=[]), get_lease=AsyncMock(return_value=None))
        self.assertEqual([done, title], [e async for e in self.service(store, owner).subscribe_turn("t")])

    async def test_missing_done_is_synthesized_only_after_release(self):
        store = NS(get_turn=AsyncMock(return_value={"status": "failed"}),
                   get_events=AsyncMock(return_value=[]))
        owner = NS(read_events=AsyncMock(return_value=[]), get_lease=AsyncMock(return_value=None))
        events = [e async for e in self.service(store, owner).subscribe_turn("t")]
        self.assertEqual("failed", events[0]["metadata"]["status"])
        self.assertTrue(events[0]["metadata"]["synthesized"])

    async def test_only_one_reply_per_pause_and_no_early_submission(self):
        from deeptutor.services.session.turns.lifecycle import TurnLifecycle
        turn = NS(awaiting_user_reply=False)
        lifecycle = TurnLifecycle.__new__(TurnLifecycle)
        lifecycle._lock = asyncio.Lock()
        lifecycle._executions = {"t": turn}
        lifecycle._reply_queues = {"t": asyncio.Queue(maxsize=1)}
        self.assertFalse(await lifecycle.submit_user_reply("t", "before"))
        turn.awaiting_user_reply = True
        self.assertTrue(await lifecycle.submit_user_reply("t", "first"))
        self.assertTrue(await lifecycle.submit_user_reply("t", "again"))
        self.assertFalse(turn.awaiting_user_reply)
        self.assertEqual("first", lifecycle._reply_queues["t"].get_nowait()["text"])
        self.assertFalse(await lifecycle.submit_user_reply("t", "too late"))
        self.assertTrue(lifecycle._reply_queues["t"].empty())

    async def test_only_actionable_tool_cards_pause_the_durable_turn(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType
        from deeptutor.services.session.turns.executor import _is_reply_card
        event = StreamEvent(type=StreamEventType.TOOL_RESULT)
        self.assertFalse(_is_reply_card(event))
        for name in ("ask_user", "workspace_export"):
            event.metadata = {"tool": name, "tool_metadata": {"ask_user": {"question": "continue?"}}}
            self.assertTrue(_is_reply_card(event))
        event.metadata["tool"] = "other"
        self.assertFalse(_is_reply_card(event))
        event.metadata["tool"] = "ask_user"
        event.type = StreamEventType.WAIT_FOR_INPUT
        self.assertFalse(_is_reply_card(event))

    async def test_two_tabs_claim_one_pause_and_retry_does_not_claim_the_next(self):
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        owner = MemoryCoordinator()
        await owner.acquire_turn("t", "s", "local")
        turn = {"status": "waiting_input", "state_version": 4}
        service = self.service(NS(get_turn=AsyncMock(return_value=turn)), owner)
        with patch("deeptutor.services.workspace.activity.data_activity", nullcontext):
            results = await asyncio.gather(*(
                service.submit_user_reply("t", tab, command_id=tab) for tab in ("a", "b")
            ))
            self.assertEqual(1, sum(results))
            winner = ("a", "b")[results.index(True)]
            commands = await owner.read_commands("t")
            self.assertEqual(1, len(commands))
            self.assertEqual(winner, commands[0][1].payload["text"])
            turn["state_version"] = 6
            self.assertTrue(await service.submit_user_reply("t", winner, command_id=winner))
            self.assertEqual(1, len(await owner.read_commands("t")))
            self.assertTrue(await service.submit_user_reply("t", "next", command_id="c"))
            self.assertEqual(["reply:t:4", "reply:t:6"],
                             [cmd.command_id for _, cmd in await owner.read_commands("t")])

    async def test_reply_command_is_bound_to_pause_and_not_post_done_title(self):
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        owner = MemoryCoordinator()
        await owner.acquire_turn("t", "s", "local")
        turn = {"status": "waiting_input", "state_version": 4}
        service = self.service(NS(get_turn=AsyncMock(return_value=turn)), owner)
        with patch("deeptutor.services.workspace.activity.data_activity", nullcontext):
            self.assertTrue(await service.submit_user_reply("t", "ok", command_id="one"))
            self.assertEqual(4, (await owner.read_commands("t"))[0][1].payload["waiting_version"])
            turn["status"] = "completed"
            self.assertFalse(await service.submit_user_reply("t", "late", command_id="two"))
            self.assertFalse(await service.submit_user_input("t", "late", command_id="three"))
            self.assertTrue(await service.submit_user_reply("t", "ok", command_id="one"))
        self.assertEqual(1, len(await owner.read_commands("t")))

    async def test_standalone_waiting_turn_can_be_cancelled(self):
        from deeptutor.services.session.turns.lifecycle import TurnLifecycle
        lifecycle = TurnLifecycle.__new__(TurnLifecycle)
        lifecycle._executions, lifecycle._lock, lifecycle.coordinator = {}, asyncio.Lock(), None
        lifecycle.store = NS(get_turn=AsyncMock(return_value={"status": "waiting_input"}),
                             transition_turn=AsyncMock(return_value=True))
        self.assertTrue(await lifecycle.cancel_turn("t"))
        self.assertEqual("waiting_input", lifecycle.store.transition_turn.await_args.kwargs["expected_status"])

    async def test_command_from_older_pause_does_not_answer_current_question(self):
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        from deeptutor.services.session.turns.lifecycle import TurnLifecycle
        lifecycle = TurnLifecycle.__new__(TurnLifecycle)
        lifecycle.coordinator = owner = MemoryCoordinator()
        lifecycle._lock = asyncio.Lock()
        lease = await owner.acquire_turn("t", "s", "local")
        await owner.submit_command("t", "submit_user_reply", {"text": "old", "state_version": 2})
        await owner.submit_command("t", "submit_user_reply", {"text": "stale", "waiting_version": 2})
        await owner.submit_command("t", "submit_user_reply", {"text": "current", "waiting_version": 4})
        lifecycle.store = NS(get_turn=AsyncMock(return_value={"status": "waiting_input", "state_version": 4}))
        execution = NS(lease=lease, turn_id="t", task=asyncio.current_task(), awaiting_user_reply=True)
        lifecycle._executions = {"t": execution}
        lifecycle._reply_queues = {"t": asyncio.Queue()}
        reader = asyncio.create_task(lifecycle._coordinate_execution(execution))
        try:
            payload = await asyncio.wait_for(lifecycle._reply_queues["t"].get(), 1)
            self.assertEqual("current", payload["text"])
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def test_video_revision_conflict_and_bad_retry_leave_socket_alive(self):
        from deeptutor.api.routers import auth, unified_ws
        from deeptutor.api.contracts.turn_protocol import RegenerateCommand
        from deeptutor.reading.source_revision import ReadingRevisionConflict
        from fastapi import WebSocketDisconnect
        from pydantic import ValidationError

        with self.assertRaises(ValidationError) as error:
            RegenerateCommand.model_validate({"sensitive": "do not echo"})
        turns = NS(start_turn=AsyncMock(side_effect=ReadingRevisionConflict()),
                   regenerate_last_turn=AsyncMock(side_effect=error.exception))
        commands = [{"type": "start_turn", "content": "hi"},
                    {"type": "regenerate", "session_id": "s"}, {"type": "ping"}]
        messages = [json.dumps({**command, "protocol_version": "2.0"}) for command in commands]
        ws = NS(accept=AsyncMock(), send_text=AsyncMock(),
                receive_text=AsyncMock(side_effect=[*messages, WebSocketDisconnect()]),
                app=NS(state=NS(application_container=NS(turns=turns))))
        with patch.object(auth, "ws_require_auth", AsyncMock(return_value=None)):
            await unified_ws.unified_websocket(ws)
        frames = [json.loads(call.args[0]) for call in ws.send_text.await_args_list]
        self.assertEqual(["start_turn_rejected", "regenerate_rejected", "pong"],
                         [f.get("error_code", f["type"]) for f in frames])
        self.assertNotIn("do not echo", str(frames))

    async def test_source_index_is_private_and_mastery_takes_precedence(self):
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from deeptutor.tools.builtin import ReadSourceTool
        context = UnifiedContext(metadata={"source_index": {"s": "chat"}})
        context.runtime.workspace = WorkspaceRuntimeContext(output_dir=str(Path.cwd()))
        caps = []
        pipeline = NS(_current_user_id=lambda: "user", _active_loop_capabilities=lambda _: caps)
        raw = {"source_id": "s", "source_index": {"s": "fake"}, "_source_index": {"s": "fake"},
               "_mastery_path_id": "forged"}
        augment = AgenticLoopPipeline._augment_tool_kwargs
        actual = augment(pipeline, "read_source", raw, context)
        self.assertNotIn("source_index", actual)
        self.assertNotIn("_mastery_path_id", actual)
        self.assertEqual("chat", (await ReadSourceTool().execute(**actual)).content)
        caps.append(NS(augment_kwargs=lambda _, args, ctx: {**args, "source_index": {"s": "topic"}}))
        actual = augment(pipeline, "read_source", raw, context)
        self.assertEqual("topic", (await ReadSourceTool().execute(**actual)).content)
        self.assertFalse((await ReadSourceTool().execute(_source_index={}, source_index={"s": "fake"})).success)
        # How much one call returns goes by the window of the model, and not by what it asks for.
        forged = {**raw, "_page_chars": 10**9}
        self.assertEqual(24_000, augment(pipeline, "read_source", forged, context)["_page_chars"])
        pipeline.llm_config = NS(context_window=1_000_000, model="large")
        self.assertEqual(150_000, augment(pipeline, "read_source", forged, context)["_page_chars"])

    async def test_server_bindings_are_filtered_before_alias_resolution(self):
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.agentic.tool_dispatch import _prepare_tool_args
        public = {"_id": "row", "source_id": "selected"}
        fake = dict.fromkeys((
            "_learner_message", "_sandbox_mounts", "_allowed_dir", "_turn_id", "_subagent",
            "_source_index", "_harness_task", "_mastery_path_id", "_workspace_root",
        ), "untrusted")
        registry = NS(resolve_request=Mock(return_value=("read_source", dict(public))))
        calls = [{"id": "call", "name": "alias", "arguments": json.dumps({**public, **fake})}]
        bound, raw = _prepare_tool_args(calls, UnifiedContext(), None, registry=registry)
        registry.resolve_request.assert_called_once_with("alias", public)
        self.assertEqual([public], raw)
        self.assertEqual([("call", "alias", public)], bound)

    async def test_ask_user_rebinding_cannot_restore_model_supplied_private_fields(self):
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.agentic.tool_dispatch import dispatch_tool_calls
        from deeptutor.runtime.registry.tool_registry import ToolRegistry
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.services.session.turns.executor import _is_reply_card
        from deeptutor.tools.builtin import AskUserTool

        registry, stream = ToolRegistry(), StreamBus()
        tool = AskUserTool()
        registry.register(tool)
        questions = {"questions": [{"prompt": "Which page?"}], "_id": "public"}
        received = []

        def bind(name, args, context):
            received.append(dict(args))
            return {**args, "_turn_id": f"bound-{len(received)}"}

        supplied = {**questions, "_turn_id": "fake", "_harness_task": "fake", "_sandbox_env": "fake"}
        with patch.object(tool, "execute", wraps=tool.execute) as invoke:
            outcome = await dispatch_tool_calls(
                tool_calls=[{"id": "call", "name": "ask_user", "arguments": json.dumps(supplied)}],
                context=UnifiedContext(), stream=stream, source="chat", stage="test",
                iteration_index=1, registry=registry, kwarg_augmenter=bind,
            )
        self.assertTrue(outcome.pause)
        self.assertEqual([questions, questions], received)
        self.assertEqual("bound-2", invoke.await_args.kwargs["_turn_id"])
        await stream.close()
        events = [event async for event in stream.subscribe()]
        self.assertEqual(1, sum(_is_reply_card(event) for event in events))
        self.assertNotIn("bound-", str(events))

    async def test_prior_images_do_not_block_text_followup(self):
        from deeptutor.services.session.turns.executor import _restore_prior_images
        prior = [{"type": "image", "url": "/files/attachments/previous"}]
        attachments = []
        self.assertEqual(1, _restore_prior_images(attachments, prior, {"capabilities": {"vision": False}}))
        self.assertFalse(attachments)
        self.assertEqual(0, _restore_prior_images(attachments, prior, {"capabilities": {"vision_verified": True}}))
        self.assertEqual(prior[0]["url"], attachments[0].url)

    async def test_terminal_harness_error_never_becomes_a_successful_done(self):
        from deeptutor.core.context import UnifiedContext
        from deeptutor.runtime.orchestrator import ChatOrchestrator

        async def run(context, bus):
            await bus.error("offline", metadata={"turn_terminal": True, "status": "failed",
                                                  "error_code": "host_unavailable", "retryable": True})

        agent = ChatOrchestrator.__new__(ChatOrchestrator)
        agent._cap_registry = {"chat": NS(run=run)}
        agent._publish_completion = AsyncMock()
        events = [e async for e in agent.handle(UnifiedContext(session_id="s"))]
        self.assertEqual("failed", events[-1].metadata["status"])
        # A Host code is reported as its named, learner-facing cause.
        self.assertEqual("harness_unavailable", events[-1].metadata["error_code"])
        self.assertEqual("harness_unavailable", events[-1].metadata["cause_code"])
        self.assertTrue(events[-1].metadata["retryable"])
        self.assertNotEqual("offline", events[-1].content)
        agent._publish_completion.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
