"""Offline turn scope and approval tests. Pass --runtime for the second Python package."""
import ast
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

# Share only the isolated home and clean import paths with the mastery tests.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from test_management_mastery import setUpModule
finally:
    sys.path.pop(0)


class TurnAccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")))

    async def test_portal_forwards_admitted_scope_and_bound_teaching_reference(self):
        # Match the job tests: no application startup, settings, owner data or HTTP.
        path = Path(__file__).resolve().parents[1] / "portal/app.py"
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        routes = {"workspace_input", "internal_execution_task_create", "internal_surface_tool"}
        tree.body = [f for f in tree.body if isinstance(f, ast.AsyncFunctionDef) and f.name in routes]
        for function in tree.body:
            function.decorator_list = []
        host, native = AsyncMock(), AsyncMock()
        namespace = dict(Request=object, HarnessError=ValueError, json=json, authenticate_service=Mock(),
                         execution_workspace_binding=AsyncMock(return_value="host-ws"),
                         harness_bridge=lambda: NS(transport=NS(host=host, native_service=native)),
                         execution_host=host, TASK_BODY_LIMIT=1024 * 1024)
        exec(compile(tree, str(path), "exec"), namespace)
        def request(data):
            return NS(body=AsyncMock(return_value=json.dumps(data).encode()))
        body = dict(owner="u", native_workspace_id="ws", source="chat", task_key="key", text="Explain")
        for access in ("full", "workspace"):
            payload = dict(body, workspace_access=access)
            await namespace["internal_execution_task_create"](request(payload))
            host.assert_awaited_with("POST", "/execution-tasks", dict(payload, workspace_id="host-ws"))
        with self.assertRaises(ValueError):
            await namespace["internal_execution_task_create"](request(dict(body, workspace_access="other")))
        self.assertEqual(host.await_count, 2)
        record = dict(owner="u", surface="learning-records", teaching_ref="lesson-token")
        await namespace["internal_surface_tool"](request(record))
        native.assert_awaited_once_with("POST", "surface-tools/invoke", record)

    async def test_start_snapshot_and_retry_access(self):
        from deeptutor.api.contracts.turn_protocol import StartTurnCommand, RegenerateCommand
        from deeptutor.services.session._turn_runtime_shared import _request_snapshot_metadata
        from deeptutor.services.session.turns.request_preparer import TurnRequestPreparer
        base = dict(content="Explain", session_id="s", protocol_version="2.0")
        self.assertNotIn("workspace_access", StartTurnCommand(**base).to_payload())
        for value in ("computer", True, 1, ["workspace"]):
            with self.assertRaises(ValueError):
                StartTurnCommand(**base, workspace_access=value)
        runtime = TurnRequestPreparer()
        runtime.store = AsyncMock()
        runtime.store.get_session.return_value = {"id": "s", "preferences": {"workspace_access": "full"}}
        runtime.store.get_active_turn.return_value = None
        for original in ("workspace", "full", None):
            start = StartTurnCommand(**base, **({"workspace_access": original} if original else {}))
            payload = start.to_payload()
            snapshot = _request_snapshot_metadata(
                payload=payload, content=start.content, capability="chat", config={}, attachments=[],
                notebook_references=[], history_references=[], partner_group_references=[],
                question_notebook_references=[], book_references=[], persona="", memory_references=[],
                llm_selection=None)["request_snapshot"]
            self.assertEqual(snapshot.get("workspaceAccess"), original)
            runtime.store.get_last_message.return_value = {
                "id": 7, "role": "user", "content": start.content, "metadata": {"request_snapshot": snapshot}}
            for replay in (True, False):
                for current in ("workspace", "full", None, "invalid"):
                    with self.subTest(original=original, requested=current, replay=replay):
                        runtime.start_turn = AsyncMock()
                        options = {"replay_snapshot": replay}
                        if current:
                            options["workspace_access"] = current
                        command = RegenerateCommand(session_id="s", protocol_version="2.0", overrides=options)
                        if current == "invalid":
                            with self.assertRaisesRegex(RuntimeError, "workspace_access_invalid"):
                                await runtime.regenerate_last_turn("s", command.overrides)
                            runtime.start_turn.assert_not_awaited()
                            continue
                        await runtime.regenerate_last_turn("s", command.overrides)
                        expected = "full" if original == "full" and current != "workspace" else "workspace"
                        self.assertEqual(runtime.start_turn.await_args.args[0]["workspace_access"], expected)

    async def test_create_resume_rebind_and_legacy_clients(self):
        from integration.harness_execution import ExecutionClient, HarnessError
        client = ExecutionClient(transport=Mock())
        active = {"id": "t", "task_key": "key", "status": "running"}
        done = {**active, "status": "completed", "result": "fixture"}
        args = dict(text="Explain", owner="user", workspace_id="ws", source="chat", task_key="key",
                    interaction={"context_ref": "new"})
        for status, action in [("interrupted", "resume"), ("running", "rebind")]:
            client.request = AsyncMock(side_effect=[
                {"task": {**active, "status": status}, "reused": True}, {"task": active}, {"task": done}])
            self.assertEqual(await client.execute(**args, workspace_access="workspace"), done)
            create, bind, _ = client.request.await_args_list
            self.assertEqual(create.args[2]["workspace_access"], "workspace")
            self.assertEqual(create.args[2]["interaction"]["workspace_access"], "workspace")
            self.assertEqual(bind.args[1], "/t/" + action)
            self.assertEqual(bind.args[2]["interaction"]["workspace_access"], "workspace")
            self.assertNotIn("workspace_access", args["interaction"])
        client.request = AsyncMock(side_effect=[{"task": active}, {"task": done}])
        with self.assertRaises(HarnessError):
            await client.execute(**args, workspace_access="unsupported")
        client.request.assert_not_awaited()
        await client.execute(**args)
        self.assertNotIn("workspace_access", client.request.await_args_list[0].args[2])

    async def test_teaching_callbacks_keep_scope_even_when_config_changes(self):
        from integration import harness_execution as client
        service, config = Mock(), object()
        service.binding_by_id.return_value.workspace_id = "ws"
        with patch("deeptutor.services.workspace.get_content_workspace_service", return_value=service), \
             patch("deeptutor.services.model_selection.runtime.resolved_model_snapshot", return_value={}), \
             patch.object(client, "selection_for_config", return_value={}), \
             patch.object(client.ExecutionClient, "execute", AsyncMock()) as execute:
            with client.bind_teaching_model(config, {}, {}, "workspace"):
                for selected in (config, object()):
                    await client.execute_native_task("Explain", workspace_id="ws", model_config=selected)
                    self.assertEqual(execute.await_args.kwargs["workspace_access"], "workspace")
            await client.execute_native_task("Explain", workspace_id="ws", model_config=config)
            self.assertIsNone(execute.await_args.kwargs["workspace_access"])

    async def test_real_ask_user_card_requires_a_current_structured_choice(self):
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from deeptutor.runtime.agentic.usage import UsageTracker
        from deeptutor.runtime.registry.tool_registry import ToolRegistry
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.tools.builtin import AskUserTool
        from integration import harness_execution as client, harness_turn as turn
        pipeline = AgenticLoopPipeline.__new__(AgenticLoopPipeline)
        pipeline.registry, pipeline._tool_view = ToolRegistry(), None
        pipeline.registry.register(AskUserTool())
        pipeline.event_source, pipeline.event_stage, pipeline._prompts = "chat", "executing", {}
        pipeline._current_user_id = lambda: "fixture"
        pipeline._active_loop_capabilities = lambda ctx: ()
        pipeline._exclusive_capability_active = lambda ctx: False
        pipeline._compose_enabled_tools = lambda ctx: ["ask_user"]
        pipeline._usage, pipeline.llm_config = UsageTracker(), object()
        pipeline._prepare_deferred_tools = pipeline._prepare_kb_manifests = AsyncMock()
        pipeline._build_loop_messages = Mock(return_value=[{"role": "system", "content": "fixture"},
                                                            {"role": "user", "content": "Explain"}])
        context = UnifiedContext(session_id="s", user_message="Explain", active_capability="chat", metadata={
            "turn_id": "t", "_resolved_llm_selection": {"profile_id": "p", "model_id": "m"},
            "_harness_workspace_access": "workspace"})
        context.runtime.workspace = WorkspaceRuntimeContext(workspace_id="ws", output_dir=str(Path.cwd()))
        stream = StreamBus()
        self.addAsyncCleanup(stream.close)
        detail = chr(96)*3 + "\n" + "x"*4000 + "END\n" + chr(96)*3
        previous = []
        terminal = dict(id="terminal_permission", question="Check command?", detail=detail,
                        options=[{"label": "Deny"}, {"label": "Allow once"}])
        desktop = dict(id="desktop_permission", question="Allow this desktop task?",
                       options=[{"label": "Keep desktop off"}, {"label": "Allow this task"}])
        background = dict(desktop, options=[*desktop["options"], {"label": "Background window actions only"}])
        background_zh = dict(desktop, question="允许操作窗口吗？",
                             options=[{"label": x} for x in ("不允许", "允许本次任务", "仅允许后台窗口操作")])

        async def wait():
            cards = [event.metadata["tool_metadata"]["ask_user"] for event in stream._history
                     if event.type == "tool_result" and (event.metadata.get("tool_metadata") or {}).get("ask_user")]
            card = cards[-1]["questions"][0]
            if card["id"] == "regular":
                self.assertTrue(card["allow_free_text"])
                return "custom text"
            self.assertFalse(card["allow_free_text"])
            self.assertFalse(card["multi_select"])
            self.assertNotIn(card["id"], previous)
            self.assertTrue(card["id"].startswith(question["id"] + "_"))
            self.assertEqual(card["prompt"], question["question"])
            if "detail" in question:
                self.assertIn("\n\n" + detail + "\n\n", "".join(e.content for e in stream._history if e.type == "content"))
            self.assertEqual([x["label"] for x in question["options"]], [x["label"] for x in card["options"]])
            label = question["options"][-1]["label"]
            choice = {"questionId": card["id"], "text": label}
            previous.append(card["id"])
            return reply(label, choice)

        context.runtime.wait_for_user_reply = wait

        async def execute(**kwargs):
            nonlocal question, reply
            self.assertEqual(kwargs["workspace_access"], "workspace")
            await kwargs["on_live"]({"id": "prose", "text": "Review this first."})
            on_question = kwargs["on_question"]
            for question in (terminal, desktop, background, background_zh):
                for reply in (lambda label, choice: label,
                              lambda label, choice: {"text": label},
                              lambda label, choice: {"answers": [dict(choice, questionId=previous[-2])]},
                              lambda label, choice: {"answers": [choice, choice]},
                              lambda label, choice: {"answers": [choice], "text": "conflict"},
                              lambda label, choice: {"answers": [dict(choice, custom="yes")]}):
                    record = {"id": "q" + str(len(previous)), "questions": [question]}
                    self.assertEqual(await on_question(record), {"cancel": True})
                reply = lambda label, choice: {"text": label, "answers": [choice]}
                expected = {"id": question["id"], "selected": [question["options"][-1]["label"]]}
                self.assertEqual(await on_question({"id": "q" + str(len(previous)), "questions": [question]}),
                                 {"answers": [expected]})
            off, full, limited = background["options"]
            # Several permission questions, a missing command and long text are
            # asked one card at a time (tests/test_harness_turn_journeys.py);
            # only cards whose grant cannot be shown exactly are refused.
            for invalid in ([dict(desktop, multiSelect=True)],
                            [dict(terminal, options=[*terminal["options"], limited])],
                            [dict(background, options=[off, limited, full])],
                            [dict(background, options=[off, limited])],
                            [dict(background, options=[full, off, limited])],
                            [dict(background, options=[off, full, full])],
                            [dict(background, options=[off, full, background_zh["options"][-1]])],
                            [dict(background, options=[off, full, limited, {}])],
                            [dict(background, allow_free_text=True)], [dict(background, multi_select=True)]):
                self.assertEqual(await on_question({"id": "bad", "questions": invalid}), {"cancel": True})
            ordinary = {"id": "regular", "question": "What next?", "options": [{"label": "More"}]}
            self.assertEqual(await on_question({"id": "regular-card", "questions": [ordinary]}),
                             {"answers": [{"id": "regular", "selected": [], "custom": "custom text"}]})
            return {"id": "task", "status": "completed", "result": "done"}

        question = reply = None
        with patch.object(turn, "execution_available", return_value=True), \
             patch.object(turn, "_source_snapshot", return_value=[]), \
             patch.object(client.ExecutionClient, "execute", side_effect=execute), \
             patch("deeptutor.services.model_selection.runtime.resolved_model_snapshot", return_value={"model":"m"}):
            result = await turn.run_pipeline(pipeline, context, stream)
        self.assertTrue(result.completed)
        self.assertEqual(28, len(previous))


if __name__ == "__main__":
    unittest.main()
