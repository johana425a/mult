"""Offline mastery integration tests. No desktop, network, provider or real learner data."""
import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if "--runtime" in sys.argv:
    sys.argv.remove("--runtime")
    PACKAGE = ROOT / "runtime/python/Lib/site-packages"
elif (ROOT / "runtime").exists():
    PACKAGE = ROOT / "runtime/deeptutor-packages"
else:
    PACKAGE = ROOT / "upstream/DeepTutor"


def setUpModule():
    if not (PACKAGE / "deeptutor/core/turn_request.py").is_file():
        raise FileNotFoundError("指定された環境に DeepTutor がありません。")
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    home = stack.enter_context(tempfile.TemporaryDirectory(prefix="ds-mastery-"))
    stack.enter_context(patch.dict(os.environ, {
        **{k: home for k in ("DEEPTUTOR_HOME", "DEEPTUTOR_WORKSPACE_ROOT", "DEEPSTEAM_STATE_ROOT",
                             "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")},
        "DEEPTUTOR_VERSION_CHECK_ENABLED": "false", "DEEPSTEAM_HARNESS_CORE": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    }))
    stack.enter_context(patch.object(sys, "path", [str(PACKAGE), str(ROOT), *sys.path]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)
    with patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")):
        from deeptutor.core import turn_request
        if Path(turn_request.__file__).resolve() != (PACKAGE / "deeptutor/core/turn_request.py").resolve():
            raise AssertionError("指定した環境と異なる DeepTutor が読み込まれました。")


async def inventory(store, fresh=(), leaf=None):
    from deeptutor.services.session.source_inventory import build_inventory, render_manifest
    return render_manifest(await build_inventory(
        store, session_id="lesson", leaf_message_id=leaf, current_turn_ordinal=1,
        fresh_attachment_records=fresh, fresh_notebook_records=[], fresh_book_context_text="",
        fresh_book_references=[], fresh_history_session_ids=[], fresh_question_entry_ids=[]))


class MasteryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")))
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
        from deeptutor.capabilities.mastery import binding, loop, turn_policy
        from deeptutor.capabilities.mastery.tools import MasteryLeaveTool, MasterySwitchTool
        from deeptutor.core.context import UnifiedContext, WorkspaceRuntimeContext
        from deeptutor.learning import storage
        from deeptutor.runtime.registry.tool_registry import ToolRegistry
        from deeptutor.runtime.stream_bus import StreamBus
        from deeptutor.services.session._turn_runtime_shared import _mastery_loop_managed, _workspace_mode
        from deeptutor.tools.builtin import ReadSourceTool
        from integration import execution_workspace_binding, harness_turn
        self.turn = harness_turn
        self.cap = loop.MasteryLoopCapability()
        self.assertTrue(_mastery_loop_managed(_workspace_mode("mastery_path", capability="chat"), "chat"))
        self.ctx = UnifiedContext(session_id="lesson", user_message="Read the named source.", language="zh",
            active_capability="chat", source_manifest="bk-A", knowledge_bases=["A library"], metadata={
                "mastery_mode": True, "mastery_path_id": "A", "turn_id": "t",
                "source_index": {}, "mastery_topic_source_index": {"bk-A": "FULL_TEXT_A"},
            })
        self.ctx.runtime.workspace = WorkspaceRuntimeContext(workspace_id="workspace", output_dir=str(Path.cwd()))
        self.pipeline = pipeline = AgenticLoopPipeline.__new__(AgenticLoopPipeline)
        pipeline.registry, pipeline._tool_view = ToolRegistry(), None
        pipeline.event_source, pipeline.event_stage, pipeline._prompts = "chat", "executing", {}
        pipeline._current_user_id = lambda: "fixture"
        pipeline._active_loop_capabilities = lambda ctx: (self.cap,) if self.cap.is_active(ctx) else ()
        pipeline._exclusive_capability_active = lambda ctx: False
        pipeline._compose_enabled_tools = lambda ctx: list(pipeline._capability_owned_tools(ctx))
        for tool in (ReadSourceTool(), MasterySwitchTool(), MasteryLeaveTool()):
            pipeline.registry.register(tool)
        from deeptutor.learning.models import (
            KnowledgePoint, KnowledgeType, LearningModule, LearningProgress, LearningStage,
        )

        def course_progress(book_id):
            if book_id == "lesson":  # The conversation itself, once it left its course.
                return None
            self.assertIn(book_id, ("A", "B"))
            mid = f"module-{book_id}"
            kp = KnowledgePoint(id=f"kp-{book_id}", name=f"Course {book_id}",
                                type=KnowledgeType.CONCEPT, module_id=mid)
            return LearningProgress(
                book_id=book_id, current_module_id=mid, current_stage=LearningStage.EXPLAIN,
                modules=[LearningModule(id=mid, name=mid, order=1, knowledge_points=[kp])],
                focus_objective_id=kp.id, knowledge_types={kp.id: kp.type},
            )

        self.store = Mock()
        self.store.load.side_effect = course_progress
        self.store.exists.return_value = True
        self.store.release_leases_for_turn.return_value = "A"
        self.enterContext(patch.object(storage, "LearningStore", return_value=self.store))
        self.saved = self.enterContext(patch.object(binding, "_remember_on_session", AsyncMock()))
        self.enterContext(patch.object(execution_workspace_binding, "owner_workspace_binding", return_value={"scope": "fixture"}))
        self.entry = dict(pipeline=pipeline, context=self.ctx, owner="fixture", stream=StreamBus(), calls={},
                          source_snapshot=harness_turn._source_snapshot(self.ctx, "fixture"))
        self.addAsyncCleanup(self.entry["stream"].close)

    async def invoke(self, name, **args):
        key = str(len(self.entry["calls"]))
        self.entry["calls"][key] = name
        return await self.turn._dispatch_surface_tool(self.entry, name, args, key)

    async def test_mastery_chat_reads_the_entire_attached_source(self):
        body = "test paragraph. " * 1300 + "SYNTHETIC_END"
        manifest, index = await inventory(NS(get_messages=AsyncMock(return_value=[])), [
            {"id": "paper", "filename": "paper.txt", "type": "document", "extracted_text": body}])
        self.assertNotIn("SYNTHETIC_END", manifest)
        self.ctx.source_manifest = manifest
        self.ctx.metadata.update(source_index=index, mastery_topic_source_index={})
        self.entry["source_snapshot"] = self.turn._source_snapshot(self.ctx, "fixture")
        catalog, _, _ = self.turn._surface_catalog(self.pipeline, self.ctx)
        self.assertTrue({"mastery_switch", "mastery_leave", "read_source"} <= set(catalog))
        self.assertEqual(body, (await self.invoke("read_source", source_id="at-paper"))["content"])

    async def test_resolved_policy_keeps_navigation_separate_from_grading_and_delivery(self):
        from deeptutor.learning.mastery_policy import resolve_mastery_policy
        policy = resolve_mastery_policy(self.store.load("A"))
        self.ctx.metadata["mastery_policy"] = policy
        self.assertEqual(policy.state_id, "study_explain")
        self.assertTrue({"mastery_paths", "mastery_switch", "mastery_leave"} <= set(policy.allowed_tools))
        for tool in ("mastery_grade", "mastery_assess", "exec", "workspace_present"):
            with self.subTest(tool=tool):
                self.assertFalse(policy.allows_tool(tool))
                result = await self.invoke(tool, verified_delivery=True)
                self.assertIn("is not part of the current mastery step", result["content"])

    async def test_a_long_attachment_names_its_reader_and_is_read_to_the_end(self):
        from deeptutor.tools.source_pages import SOURCE_PAGE_CHARS
        body = "".join(f"{number:06d} " for number in range(SOURCE_PAGE_CHARS * 5 // 2 // 7)) + "END_OF_FILE"
        manifest, index = await inventory(NS(get_messages=AsyncMock(return_value=[])), [
            {"id": "book", "filename": "book.txt", "type": "document", "extracted_text": body},
            {"id": "note", "filename": "note.txt", "type": "document", "extracted_text": "short"}])
        self.assertIn(f"length: {len(body)} characters", manifest)
        self.assertEqual(manifest.count("length: "), 1)
        self.assertNotIn("Investigator", manifest)
        self.assertIn("read_source", manifest)
        self.ctx.source_manifest = manifest
        self.ctx.metadata.update(source_index=index, mastery_topic_source_index={})
        self.entry["source_snapshot"] = self.turn._source_snapshot(self.ctx, "fixture")
        catalog, _, _ = self.turn._surface_catalog(self.pipeline, self.ctx)
        self.assertIn("read_source", catalog)

        self.ctx.metadata["source_names"] = {"at-book": "book.txt"}
        shown = []
        async def tool_call(*, tool_name, args, **_):
            shown.append(args)
        self.enterContext(patch.object(self.entry["stream"], "tool_call", tool_call))

        read, offset = "", 0
        for _ in range(3):
            part = (await self.invoke("read_source", source_id="at-book", offset=offset))["content"]
            note, _, text = part.partition("]\n")
            read += text
            offset += len(text)
            self.assertIn(f"of {len(body)}", note)
        self.assertEqual(body, read)
        self.assertIn("This is the end", note)
        found = (await self.invoke("read_source", source_id="at-book", query="END_OF_FILE"))["content"]
        self.assertIn("END_OF_FILE", found)
        self.assertLess(len(found), 2000)
        past = await self.invoke("read_source", source_id="at-book", offset=offset)
        self.assertIn("nothing is left", past["content"])
        self.assertEqual("short", (await self.invoke("read_source", source_id="at-note"))["content"])
        self.assertEqual({"book.txt"}, {args.get("source_name") for args in shown if args["source_id"] == "at-book"})
        self.assertNotIn("source_name", shown[-1])

    async def check_transition(self, action, expected, **kwargs):
        from deeptutor.learning.mastery_policy import resolve_mastery_policy
        self.ctx.metadata["mastery_policy"] = resolve_mastery_policy(self.store.load("A"))
        self.assertIn("FULL_TEXT_A", (await self.invoke("read_source", source_id="bk-A"))["content"])
        result = await self.invoke(action, **kwargs)
        self.assertTrue(result["terminate"] and result["mastery_changed"])
        self.assertIn("下一条消息", result["content"])
        self.assertEqual(expected, self.ctx.metadata["mastery_path_id"])
        self.assertEqual("", self.ctx.source_manifest)
        self.assertFalse(self.ctx.knowledge_bases)
        self.assertFalse(self.ctx.metadata["mastery_topic_source_index"])
        self.assertNotEqual(self.entry["source_snapshot"], self.turn._source_snapshot(self.ctx, "fixture"))
        for tool in ("read_source", "mastery_status", "mastery_leave", "rag"):
            with self.assertRaisesRegex(RuntimeError, "MASTERY_BINDING_CHANGED"):
                await self.invoke(tool)

    async def test_switch(self):
        await self.check_transition("mastery_switch", "B", path_id="B")
        self.saved.assert_awaited_with("lesson", "B")

    async def test_leave(self):
        await self.check_transition("mastery_leave", "lesson")
        self.saved.assert_awaited_with("lesson", "")

    async def test_new_turn_uses_the_announced_course_and_only_its_bound_libraries(self):
        from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
        from deeptutor.capabilities.mastery.pipeline import MasteryLoopPipeline
        from deeptutor.core.context import UnifiedContext
        from deeptutor.services.session.turns.learning_adapter import LearningTurnAdapter
        from deeptutor.services.session.turns.lifecycle import TurnLifecycle
        from deeptutor.services.workspace.knowledge import learning_source_kbs
        await self.invoke("mastery_switch", path_id="B")
        lifecycle = NS(_publish_live_event=AsyncMock())
        await TurnLifecycle._publish_mastery_path_change(lifecycle, object(), capability_name="chat",
            started_on="A", ended_on=self.ctx.metadata["mastery_path_id"], mastery_mode=True)
        event = lifecycle._publish_live_event.await_args.args[1]
        self.assertEqual(event.type, "session_meta")
        selected = event.metadata["mastery_path_id"]
        self.assertEqual(selected, "B")
        self.store.path_id_for_session.return_value = selected
        await LearningTurnAdapter._validate_mastery_session_topic(
            session_id="lesson", requested_path_id=selected, remembered_path_id=selected)
        with self.assertRaisesRegex(RuntimeError, "mastery_session_topic_mismatch"):
            await LearningTurnAdapter._validate_mastery_session_topic(
                session_id="lesson", requested_path_id="A", remembered_path_id=selected)
        self.store.get_topic.return_value = NS(sources=[
            NS(kind=NS(value="knowledge_base"), source_id="B library"),
            NS(kind=NS(value="file"), metadata={"kb_name": "B file"})])
        fresh = UnifiedContext(session_id="lesson", user_message="Continue", knowledge_bases=["explicit"],
                               metadata={"mastery_mode": True, "mastery_path_id": selected})
        async def observe(context, stream):
            self.assertEqual(context.metadata["mastery_policy"].objective_id, "kp-B")
            self.assertEqual(context.knowledge_bases, ["explicit", "B library", "B file"])
            self.assertEqual(learning_source_kbs.get(), {"B library", "B file"})
            return {}
        with patch.object(AgenticLoopPipeline, "run", side_effect=observe):
            await MasteryLoopPipeline.__new__(MasteryLoopPipeline).run(fresh, self.entry["stream"])
        self.store.get_topic.assert_called_with("B")
        self.assertFalse(learning_source_kbs.get())

    async def test_failed_switch_and_identical_topic_keep_the_current_turn(self):
        self.store.exists.return_value = False
        self.assertFalse((await self.invoke("mastery_switch", path_id="missing"))["terminate"])
        self.store.exists.return_value = True
        self.assertFalse((await self.invoke("mastery_switch", path_id="A"))["terminate"])
        self.assertEqual("FULL_TEXT_A", (await self.invoke("read_source", source_id="bk-A"))["content"])

    async def test_old_inventory_images_and_summary_stop_at_the_previous_topic(self):
        from integration.mastery_history import topic_history
        from deeptutor.services.session.source_inventory import collect_prior_image_attachments
        def row(mid, topic, parent):
            return {"role": "user", "id": mid, "parent_message_id": parent, "content": topic,
                    "metadata": {"request_snapshot": {"masteryPathId": topic, "workspaceMode": "mastery_path"}},
                    "attachments": [{"id": topic, "mime_type": "text/plain", "extracted_text": "body-" + topic},
                                    {"id": "img-" + topic, "mime_type": "image/png", "url": "/images/" + topic}]}
        old = row(1, "A", None)
        rows = [old, {"role": "assistant", "id": 2, "parent_message_id": 1, "content": "old"},
                row(3, "B", 2), row(4, "other-branch", 2)]
        store = NS(get_messages=AsyncMock(return_value=rows), get_messages_for_context=AsyncMock(return_value=rows),
                   get_session=AsyncMock(return_value={"compressed_summary": "old", "summary_up_to_msg_id": 2}),
                   update_summary=AsyncMock())
        first = await topic_history(store, "lesson", 2, "B")
        self.assertEqual([], await first.get_messages("lesson"))
        scoped = await topic_history(store, "lesson", 3, "B")
        self.assertEqual([rows[2]], await scoped.get_messages_for_context("lesson", leaf_message_id=3))
        self.assertEqual({"at-B": "body-B"}, (await inventory(scoped, leaf=3))[1])
        prior = await collect_prior_image_attachments(scoped, session_id="lesson", leaf_message_id=3, limit=4)
        self.assertEqual(["/images/B"], [r["url"] for r in prior])
        self.assertFalse((await scoped.get_session("lesson"))["compressed_summary"])
        await scoped.update_summary("lesson", "only B", 3)
        store.update_summary.assert_not_awaited()
        self.assertEqual(4, len(await store.get_messages("lesson")))
        self.assertIs(store, await topic_history(store, "lesson", 2, "A"))

    async def test_receipt_after_streamed_prose_and_old_queued_calls(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from integration import harness_execution as client
        from deeptutor.runtime.agentic.usage import UsageTracker
        p, ctx, stream = self.pipeline, self.ctx, self.entry["stream"]
        p._usage, p.llm_config = UsageTracker(), object()
        p._prepare_deferred_tools = p._prepare_kb_manifests = AsyncMock()
        p._build_loop_messages = Mock(return_value=[{"role": "system", "content": "tutor"},
                                                    {"role": "user", "content": "switch to B"}])
        ctx.metadata["_resolved_llm_selection"] = {"profile_id": "p", "model_id": "m"}
        app = FastAPI()
        self.turn.install_routes(app, lambda request: None)

        async def execute(**kwargs):
            self.assertEqual(ctx.metadata["mastery_policy"].objective_id, "kp-A")
            await kwargs["on_live"]({"id": "s", "text": "Switching."})
            interaction = kwargs["interaction"]
            ref = interaction["context_ref"]
            body = dict(owner=kwargs["owner"], context_ref=ref, surface=interaction["surface"],
                        name="mastery_switch", arguments={"path_id": "B"}, call_id="change")
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture") as http:
                async def post(**changes):
                    return await http.post("/api/contest/internal/surface-tools/invoke", json={**body, **changes})
                receipt = await post()
                self.assertEqual(receipt.status_code, 200)
                self.assertTrue(receipt.json().get("mastery_changed"), receipt.json().get("content"))
                self.assertEqual(receipt.json(), (await post()).json())
                self.assertEqual(409, (await post(name="read_source", call_id="old", arguments={"source_id":"bk-A"})).status_code)
                self.assertEqual(409, (await post(surface="learning-records", teaching_ref=ref)).status_code)
            await kwargs["on_live"]({"id": "late", "text": "OLD MATERIAL"})
            with patch("deeptutor.services.workspace.get_content_workspace_service",
                       side_effect=AssertionError("late delivery reached workspace")):
                await kwargs["on_event"]({"type": "deliverables/presented", "files": [{}]})
            ctx.runtime.wait_for_user_reply = AsyncMock()
            self.assertEqual({"cancel": True}, await kwargs["on_question"]({"questions": []}))
            ctx.runtime.wait_for_user_reply.assert_not_awaited()
            return {"id": "task", "status": "completed", "result": "old plan"}

        with patch.object(self.turn, "execution_available", return_value=True), \
             patch.object(client.ExecutionClient, "execute", side_effect=execute), \
             patch.object(self.cap, "pre_loop", AsyncMock(return_value=None)), \
             patch("deeptutor.services.model_selection.runtime.resolved_model_snapshot", return_value={"model":"m"}):
            result = await self.turn.run_pipeline(p, ctx, stream)
        self.assertTrue(result.completed)
        self.assertIn("已切换课程", result.final_text)
        visible = "".join(event.content for event in stream._history if event.type == "content")
        # Mastery prose is held until the round settles; a course change
        # discards it with the old topic, so the receipt is the whole reply.
        self.assertNotIn("Switching.", visible)
        self.assertEqual(result.final_text, visible)
        self.assertEqual(1, visible.count("已切换课程"))
        self.assertNotIn("OLD MATERIAL", visible)
        self.assertFalse(self.turn._contexts)


if __name__ == "__main__":
    unittest.main()
