"""Offline turn lifecycle checks for the packaged DeepTutor backend."""

import asyncio
from contextlib import ExitStack, nullcontext
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "runtime" / "deeptutor-packages"


def setUpModule():
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    home = stack.enter_context(tempfile.TemporaryDirectory())
    stack.enter_context(patch.dict(os.environ, {
        name: home for name in (
            "DEEPTUTOR_HOME", "DEEPTUTOR_WORKSPACE_ROOT", "DEEPSTEAM_STATE_ROOT",
            "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
        )
    }))
    stack.enter_context(patch.object(sys, "path", [str(PACKAGES), str(ROOT), *sys.path]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)
    from deeptutor.services.session import turn_runtime

    if not Path(turn_runtime.__file__).is_relative_to(PACKAGES):
        raise AssertionError("Follow-up tests must use the installed DeepSteam package")


class TurnLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from deeptutor.services.session.turn_runtime import TurnRuntimeManager, _TurnExecution

        self.store = SQLiteSessionStore(Path.cwd() / self._testMethodName / "session.db")
        self.owner = MemoryCoordinator()
        self.runtime = TurnRuntimeManager(
            store=self.store, coordinator=self.owner, owner_id="local", turn_engine=object()
        )
        self.service = TurnApplicationService(
            SimpleNamespace(get=lambda: self.store),
            SimpleNamespace(get=lambda store: self.runtime),
            self.owner,
        )
        await self.store.create_session(session_id="s")
        self.lease = await self.owner.acquire_turn("t", "scope:s", "local")
        await self.store.begin_turn(
            "s", capability="chat", turn_id="t", owner_id="local",
            fencing_token=self.lease.fencing_token,
        )
        self.user_id = await self.store.add_message("s", "user", "Question", metadata={"turn_id": "t"})
        self.execution = _TurnExecution(
            "t", "s", "chat", {"reading_material_id": "ab" * 32}, lease=self.lease
        )
        self.runtime.start_turn = AsyncMock(return_value=({"id": "s"}, {"id": "next"}))

    async def test_regenerate_can_recover_a_lost_worker(self):
        await self.owner.release_turn(self.lease)
        _, turn = await self.service.regenerate_last_turn("s")
        self.assertEqual("next", turn["id"])
        self.assertEqual("worker_lost", (await self.store.get_turn("t"))["failure_code"])
        self.assertEqual(self.user_id, self.runtime.start_turn.await_args.args[0]["regenerated_from_message_id"])

    async def test_regeneration_receipt_never_enters_the_model_request(self):
        await self.store.transition_turn("t", "completed", expected_status="running")
        await self.owner.release_turn(self.lease)
        receipt = "26660954-2454-40f9-af49-f14c197ab179"
        for invalid in (True, {}, "not-an-id", "a"*4096, receipt.upper(), receipt.replace("40f9", "10f9")):
            with self.assertRaisesRegex(RuntimeError, "Invalid regeneration"):
                await self.runtime.regenerate_last_turn("s", {"regeneration_request_id": invalid})
        self.runtime.start_turn.assert_not_awaited()
        await self.runtime.regenerate_last_turn("s", {"regeneration_request_id": receipt})
        call = self.runtime.start_turn.await_args
        self.assertNotIn("regeneration_request_id", call.args[0])
        self.assertEqual(receipt, call.kwargs["regeneration_request_id"])

    async def test_regeneration_requires_the_visible_leaf_in_this_session(self):
        answer = await self.store.add_message("s", "assistant", "first")
        await self.store.link_turn_message("t", answer)
        await self.store.transition_turn("t", "completed", expected_status="running")
        await self.owner.release_turn(self.lease)
        await self.store.create_session(session_id="other")
        await self.store.add_message("other", "user", "unrelated")
        foreign = await self.store.add_message("other", "assistant", "unrelated reply")
        await self.store.add_message("s", "user", "sibling", parent_message_id=None)
        sibling = await self.store.add_message("s", "assistant", "second")
        for bad_id in (True, -1, 2**70, foreign, self.user_id):
            with self.assertRaises(RuntimeError):
                await self.runtime.regenerate_last_turn("s", {"target_assistant_id": bad_id})
        self.runtime.start_turn.assert_not_awaited()
        await self.runtime.regenerate_last_turn("s", {"target_assistant_id": answer})
        payload = self.runtime.start_turn.await_args.args[0]
        self.assertEqual(("Question", self.user_id, "t"),
                         (payload["content"], payload["regenerated_from_message_id"], payload["superseded_turn_id"]))
        self.assertEqual(answer, self.runtime.start_turn.await_args.kwargs["replace_assistant_message_id"])
        # Another tab has now continued the original answer. Never detach its child.
        child = await self.store.add_message("s", "user", "follow", parent_message_id=answer)
        self.assertFalse(await self.store.remove_regeneration_answer("s", self.user_id, answer))
        with self.assertRaises(RuntimeError):
            await self.store.regeneration_pair("s", answer)
        self.assertEqual([self.user_id, answer, child],
                         [m["id"] for m in await self.store.get_message_path("s", child)])
        self.assertEqual("sibling", (await self.store.regeneration_pair("s", sibling))[0]["content"])

    async def test_deleting_an_ancestor_invalidates_the_old_host_path(self):
        answer = await self.store.add_message("s", "assistant", "first")
        await self.store.link_turn_message("t", answer)
        await self.store.transition_turn("t", "completed", expected_status="running")
        second = await self.store.create_turn("s")
        await self.store.add_message("s", "user", "follow")
        latest = await self.store.add_message("s", "assistant", "reply")
        await self.store.link_turn_message(second["id"], latest)
        await self.store.transition_turn(second["id"], "completed", expected_status="running")
        async def branch():
            return await self.store.resolve_turn_history("s", parent=None, pinned=False)
        _, before = await branch()
        self.assertTrue((await self.store.delete_turn_by_message("s", answer))["deleted"])
        leaf, after = await branch()
        self.assertEqual(leaf, latest)
        self.assertEqual(after["parent_turn"], before["parent_turn"])
        self.assertNotEqual(after["parent_path"], before["parent_path"])
        root, _ = await self.store.resolve_turn_history("s", parent=None, pinned=True)
        self.assertEqual([], await self.store.get_messages_for_context("s", leaf_message_id=root))

    async def test_continue_does_not_rebind_a_sibling_task(self):
        from integration.harness_execution import ExecutionClient

        client = ExecutionClient(transport=object())
        old = {"owner": "owner", "native_workspace_id": "work", "source": "chat",
               "surface": "chat", "conversation_id": "s", "id": "prior", "task_key": "k1",
               "status": "interrupted", "resume_binding": {"native_branch": {"turn": "t", "path": "p"}}}
        new = {**old, "id": "fresh", "status": "completed"}
        for turn, path, expected in (("t", "p", "/prior/resume"), ("x", "p", ""), ("t", "q", "")):
            # Resume keeps the task identity. A sibling creates its own task.
            admitted = {**old, "status": "completed"} if expected else new
            client.request = AsyncMock(side_effect=[{"tasks": [old]}, {"task": admitted}, {"task": admitted}])
            result = await client.execute(
                text="continue", workspace_id="work", source="chat", surface="chat",
                task_key="k2", conversation_id="s", owner="owner",
                interaction={"native_branch": {"parent_turn": turn, "parent_path": path}},
            )
            self.assertEqual(expected, client.request.await_args_list[1].args[1])
            self.assertEqual(admitted["id"], result["id"])
            self.assertTrue(client.request.await_args.args[1].startswith("/" + admitted["id"] + "?"))

    async def test_regenerate_rejects_a_live_reply_card_without_waiting(self):
        await self.store.transition_turn("t", "waiting_input", expected_status="running")
        with self.assertRaisesRegex(RuntimeError, "regenerate_busy"):
            await asyncio.wait_for(self.service.regenerate_last_turn("s"), timeout=1)
        self.assertEqual("waiting_input", (await self.store.get_turn("t"))["status"])
        self.runtime.start_turn.assert_not_awaited()

    async def test_regenerate_after_stop_reads_the_saved_partial_answer(self):
        await self.owner.submit_command("t", "cancel")
        commands_read = asyncio.Event()
        read_commands = self.owner.read_commands

        async def read(*args, **kwargs):
            commands = await read_commands(*args, **kwargs)
            commands_read.set()
            return commands

        async def finish_stop():
            await commands_read.wait()
            answer_id = await self.store.add_message("s", "assistant", "Partial")
            await self.store.transition_turn("t", "cancelled", expected_status="running")
            await self.owner.release_turn(self.lease)
            return answer_id

        with patch.object(self.owner, "read_commands", read):
            finishing = asyncio.create_task(finish_stop())
            try:
                await asyncio.wait_for(self.service.regenerate_last_turn("s"), timeout=2)
                answer_id = await finishing
            finally:
                if not finishing.done():
                    finishing.cancel()
                    await asyncio.gather(finishing, return_exceptions=True)
        self.assertEqual(answer_id, self.runtime.start_turn.await_args.kwargs["replace_assistant_message_id"])

    async def test_stop_does_not_allow_replacing_another_tabs_turn(self):
        await self.owner.submit_command("t", "cancel")
        read_commands = self.owner.read_commands

        async def finish_and_replace(*args, **kwargs):
            commands = await read_commands(*args, **kwargs)
            await self.store.transition_turn("t", "cancelled", expected_status="running")
            await self.owner.release_turn(self.lease)
            await self.owner.acquire_turn("other", "scope:s", "other-tab")
            await self.store.begin_turn("s", turn_id="other")
            return commands

        with patch.object(self.owner, "read_commands", finish_and_replace):
            with self.assertRaisesRegex(RuntimeError, "regenerate_busy"):
                await asyncio.wait_for(self.service.regenerate_last_turn("s"), timeout=1)
        self.runtime.start_turn.assert_not_awaited()
        self.assertEqual("other", (await self.store.get_active_turn("s"))["id"])

    async def _interrupt(self, exc):
        from deeptutor.multi_user import learning_access
        from deeptutor.runtime import memory_reclaim
        from deeptutor.services.workspace import activity

        self.runtime._executions["t"] = self.execution
        with patch.object(activity, "data_activity", nullcontext), \
                patch.object(memory_reclaim, "schedule_memory_reclaim"), \
                patch.object(learning_access, "assert_learning_material", side_effect=exc), \
                patch("deeptutor.services.session.turns.executor.logger") as self.log:
            await self.runtime._run_turn(self.execution)

    def _assert_calm_failure(self, shown, raw):
        """The learner reads calm, retryable copy; the raw text stays in the log."""
        from deeptutor.services.llm import turn_recovery as recovery

        self.assertTrue(recovery.is_learner_safe(shown), shown)
        self.assertNotIn(raw, shown)
        self.assertIn(raw, " ".join(str(arg) for call in self.log.error.call_args_list for arg in call.args))

    async def _check_released(self, status):
        self.assertEqual(status, (await self.store.get_turn("t"))["status"])
        self.assertIsNone(await self.owner.get_lease("t"))
        self.assertNotIn("t", self.runtime._executions)
        self.assertNotIn("t", self.runtime._reply_queues)
        self.assertEqual("running", (await self.store.create_turn("s"))["status"])

    async def test_done_is_published_after_failed_status(self):
        publish = self.owner.publish_event
        observed = []

        async def record(turn_id, event):
            if event["type"] == "done":
                observed.append((await self.store.get_turn(turn_id))["status"])
            return await publish(turn_id, event)

        with patch.object(self.owner, "publish_event", record):
            await self._interrupt(ValueError("offline failure"))
        self.assertEqual(["failed"], observed)
        events = await self.store.get_events("t", 0)
        self.assertEqual(["error", "done"], [e["type"] for e in events])
        self._assert_calm_failure(events[0]["content"], "offline failure")
        self.assertTrue(events[-1]["metadata"]["retryable"])
        await self._check_released("failed")

    async def test_failed_event_flush_cannot_block_the_next_turn(self):
        with patch.object(self.store, "append_events", side_effect=OSError("journal unavailable")):
            await self._interrupt(RuntimeError("failed request"))
        await self._check_released("failed")

    async def test_lost_error_frame_still_delivers_a_retryable_failure(self):
        publish = self.owner.publish_event

        async def lose_error(turn_id, event):
            if event["type"] == "error":
                raise OSError("temporary interruption")
            return await publish(turn_id, event)

        with patch.object(self.owner, "publish_event", lose_error):
            await self._interrupt(RuntimeError("request interrupted"))
        events = await self.owner.read_events("t")
        self.assertEqual(["done"], [event["type"] for event in events])
        self._assert_calm_failure(events[0]["metadata"]["error"], "request interrupted")
        self.assertTrue(events[0]["metadata"]["retryable"])
        await self._check_released("failed")

    async def test_cancel_with_unavailable_transport_preserves_cancellation(self):
        await self.store.transition_turn("t", "waiting_input", expected_status="running")
        with patch.object(self.owner, "publish_event", side_effect=OSError("offline")):
            with self.assertRaises(asyncio.CancelledError):
                await self._interrupt(asyncio.CancelledError())
        await self._check_released("cancelled")

    async def test_cannot_overwrite_an_already_committed_outcome(self):
        await self.store.transition_turn("t", "completed", expected_status="running")
        await self._interrupt(RuntimeError("late delivery failure"))
        self.assertEqual([], await self.owner.read_events("t"))
        await self._check_released("completed")


if __name__ == "__main__":
    unittest.main()
