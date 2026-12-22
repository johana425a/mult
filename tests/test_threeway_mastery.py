"""Offline topic boundaries across native admission, Harness and branch replay."""
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import test_followup_replay as replay
    from test_management_mastery import inventory, setUpModule
finally:
    sys.path.pop(0)


class MasteryBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")))

    async def test_inherited_topic_explicit_exit_and_legacy_binding(self):
        from deeptutor.api.contracts.turn_protocol import StartTurnCommand
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from deeptutor.runtime.stream_bus import StreamBus
        from integration import harness_turn as turn

        fixture = replay.RoutedToolTests()
        # Its own cleanup needs an event loop it never gets, so its patches would stay.
        fixture.enterContext = self.enterContext
        fixture.setUp()
        fixture.runtime.store.get_turn.return_value = {"status": "running"}
        fixture.runtime._validate_mastery_session_topic = AsyncMock()
        fixture.runtime._acquire_mastery_path_lease = AsyncMock()
        pipeline = Mock(event_source="chat", llm_config=object(), _prompt_assembler=None, _last_prompt_blocks=[])
        pipeline._prepare_deferred_tools = AsyncMock()
        pipeline._prepare_kb_manifests = AsyncMock()
        pipeline._capability_pre_loop_seed.return_value = ""
        pipeline._capability_buffers_visible_output.return_value = False
        pipeline._capability_settle_finish = AsyncMock(return_value=False)
        pipeline._active_loop_capabilities.return_value = ()
        pipeline._build_loop_messages.return_value = [{"role": "system", "content": "Tutor"},
                                                      {"role": "user", "content": "Explain"}]
        pipeline._capability_finish_instruction.return_value = ""
        pipeline._capability_final_text_override.return_value = None
        # Each finished turn lets the capability settle an unmet requirement.
        pipeline._capability_settle_finish = AsyncMock(return_value=False)
        stream = StreamBus()
        self.addAsyncCleanup(stream.close)
        self.enterContext(patch.object(turn, "execution_available", return_value=True))
        self.enterContext(patch.object(turn, "_surface_catalog", return_value=({}, {}, [])))
        self.enterContext(patch("integration.execution_workspace_binding.owner_workspace_binding", return_value={}))
        self.enterContext(patch("deeptutor.services.model_selection.runtime.resolved_model_snapshot", return_value={}))
        execute = self.enterContext(patch("integration.harness_execution.ExecutionClient.execute",
                                          return_value={"id": "fixture", "status": "completed", "result": "ok"}))

        async def dispatch(**metadata):
            ctx = UnifiedContext(session_id="s", user_message="Explain", active_capability="chat",
                metadata={**metadata, "_resolved_llm_selection": {"profile_id": "p", "model_id": "m"}})
            ctx.runtime.workspace = WorkspaceRuntimeContext(workspace_id="ws", output_dir=str(Path.cwd()))
            execute.reset_mock()
            await turn.run_pipeline(pipeline, ctx, stream)
            execute.assert_awaited_once()
            args = execute.await_args.kwargs
            interaction = args["interaction"]
            self.assertEqual(args["surface"], interaction["surface"])
            self.assertEqual(args["surface"] == "learning", any(
                entry["source_id"] == "mastery-binding" for entry in interaction["source_snapshot"]))
            return args["surface"], interaction["binding_identity"]["mastery_path"]

        for fields, expected in (
            ({}, ("learning", "A")),
            ({"workspace_mode": ""}, ("chat", "")),
            ({"workspace_mode": "", "mastery_path_id": "A"}, ("chat", "")),
            ({"workspace_mode": None, "mastery_path_id": "A"}, ("chat", "")),
            ({"workspace_mode": "", "mastery_path_id": None}, ("chat", "")),
            ({"workspace_mode": "mastery_path", "mastery_path_id": None}, ("learning", "s")),
        ):
            with self.subTest(fields=fields):
                fixture.session["preferences"] = {"workspace_mode": "mastery_path", "mastery_path_id": "A"}
                wire = StartTurnCommand(protocol_version="2.0", content="Explain", **fields).to_payload()
                wire.pop("protocol_version")
                payload = await fixture.admit([], **wire)
                self.assertEqual(expected, await dispatch(
                    mastery_mode=payload["workspace_mode"] == "mastery_path",
                    mastery_path_id=payload["mastery_path_id"]))
        self.assertEqual(("learning", "A"), await dispatch(mastery_path_id="A"))
        self.assertEqual(("chat", None), await dispatch(mastery_mode=False))

    async def test_left_course_chat_never_loads_the_remembered_course(self):
        """After the learner leaves a course, the session still names it; the
        chat turn must stay a chat turn (no lesson policy, no held prose)."""
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from deeptutor.learning import storage
        from deeptutor.runtime.stream_bus import StreamBus
        from integration import harness_turn as turn

        pipeline = Mock(event_source="chat", llm_config=object(), _prompt_assembler=None, _last_prompt_blocks=[])
        pipeline._prepare_deferred_tools = pipeline._prepare_kb_manifests = AsyncMock()
        pipeline._active_loop_capabilities.return_value = ()
        pipeline._build_loop_messages.return_value = [{"role": "system", "content": "Tutor"},
                                                      {"role": "user", "content": "Explain"}]
        pipeline._capability_finish_instruction.return_value = ""
        pipeline._capability_final_text_override.return_value = None
        pipeline._capability_settle_finish = AsyncMock(return_value=False)
        stream = StreamBus()
        self.addAsyncCleanup(stream.close)
        self.enterContext(patch.object(turn, "execution_available", return_value=True))
        self.enterContext(patch.object(turn, "_surface_catalog", return_value=({}, {}, [])))
        self.enterContext(patch("integration.execution_workspace_binding.owner_workspace_binding", return_value={}))
        self.enterContext(patch("deeptutor.services.model_selection.runtime.resolved_model_snapshot", return_value={}))
        self.enterContext(patch.object(storage, "LearningStore",
                                       side_effect=AssertionError("the left course was loaded")))

        async def execute(**kwargs):
            await kwargs["on_live"]({"id": "a", "text": "Plain answer."})
            return {"id": "fixture", "status": "completed", "result": "Plain answer."}

        execute = self.enterContext(patch("integration.harness_execution.ExecutionClient.execute",
                                          side_effect=execute))
        ctx = UnifiedContext(session_id="s", user_message="Explain", active_capability="chat",
            metadata={"mastery_mode": False, "mastery_path_id": "A",
                      "_resolved_llm_selection": {"profile_id": "p", "model_id": "m"}})
        ctx.runtime.workspace = WorkspaceRuntimeContext(workspace_id="ws", output_dir=str(Path.cwd()))
        outcome = await turn.run_pipeline(pipeline, ctx, stream)
        self.assertIs(False, ctx.metadata["mastery_mode"])
        self.assertIsNone(ctx.metadata.get("mastery_policy"))
        self.assertEqual("chat", execute.await_args.kwargs["surface"])
        self.assertEqual("Plain answer.", outcome.final_text)
        self.assertEqual("Plain answer.", "".join(e.content for e in stream._history if e.type == "content"))

    async def test_regeneration_cuts_old_topic_and_sibling_but_keeps_current_answers(self):
        from deeptutor.services.session.model_history import replay_history
        from deeptutor.services.session.source_inventory import collect_prior_image_attachments
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from integration.mastery_history import topic_history

        store = SQLiteSessionStore(Path.cwd() / self._testMethodName / "fixture.db")
        await store.create_session(session_id="lesson")

        async def pair(topic, parent, key="request_snapshot"):
            uid = await store.add_message("lesson", "user", "q-" + topic, parent_message_id=parent,
                metadata={key: {"masteryPathId": topic, "workspaceMode": "mastery_path"}},
                attachments=[{"id": topic, "mime_type": "text/plain", "extracted_text": "doc-" + topic},
                             {"id": "img-" + topic, "mime_type": "image/png", "url": "/img/" + topic}])
            aid = await store.add_message("lesson", "assistant", "response-" + topic, parent_message_id=uid,
                events=[{"type": "tool_result", "metadata": {"ask_user": {
                    "questions": [{"id": "q", "prompt": "Preference?"}]}}},
                    {"type": "progress", "metadata": {"ask_user_resolved": True,
                     "answers": [{"questionId": "q", "text": "answer-" + topic}]}}])
            return uid, aid

        for key in ("request_snapshot", "requestSnapshot"):
            with self.subTest(key=key):
                _, a = await pair("A", None, key)
                _, b = await pair("B", a, key)
                await pair("sibling", a)
                retry, _ = await pair("B", b)
                leaf, _ = await store.resolve_turn_history("lesson", parent=None, pinned=False,
                                                           regenerate_from=retry)
                self.assertEqual(b, leaf)
                self.assertIs(store, await topic_history(store, "lesson", a, "A"))
                view = await topic_history(store, "lesson", leaf, "B")
                rows = await view.get_messages_for_context("lesson", leaf_message_id=leaf)
                self.assertEqual(["q-B", "response-B"], [r["content"] for r in rows])
                self.assertIn("answer-B", replay_history(rows)[1]["content"])
                self.assertEqual({"at-B": "doc-B"}, (await inventory(view, leaf=leaf))[1])
                images = await collect_prior_image_attachments(view, session_id="lesson",
                                                               leaf_message_id=leaf, limit=4)
                self.assertEqual(["/img/B"], [image["url"] for image in images])


if __name__ == "__main__":
    unittest.main()
