"""Offline checks for delayed card replies and retried submission receipts."""

import asyncio
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[1]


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
    stack.enter_context(patch.object(sys, "path", [
        str(ROOT / "runtime" / "deeptutor-packages"), str(ROOT), *sys.path,
    ]))
    stack.callback(os.chdir, Path.cwd())
    os.chdir(home)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Windows creates an internal socket pair while starting the loop.
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        self.store = SQLiteSessionStore(Path.cwd() / self._testMethodName / "session.db")
        await self.store.create_session(session_id="s")

    async def _start(self):
        from deeptutor.app.service import TurnApplicationService
        from deeptutor.runtime.coordination.memory import MemoryCoordinator
        from deeptutor.services.session.turn_runtime import TurnRuntimeManager, _TurnExecution

        self.owner = MemoryCoordinator()
        self.runtime = TurnRuntimeManager(
            store=self.store, coordinator=self.owner, owner_id="local", turn_engine=object()
        )
        self.service = TurnApplicationService(
            NS(get=lambda: self.store), NS(get=lambda store: self.runtime), self.owner
        )
        lease = await self.owner.acquire_turn("t", "scope:s", "local")
        await self.store.begin_turn(
            "s", capability="chat", turn_id="t", owner_id="local", fencing_token=lease.fencing_token
        )
        execution = _TurnExecution("t", "s", "chat", {
            "capability": "chat", "content": "question", "language": "en",
            "_resolved_model": {"model_id": "fixture"},
        }, lease=lease)
        execution.frozen_llm_config = NS(model="offline")
        self.runtime._executions["t"] = execution
        return execution

    async def _wire_reply(self, command_id, **payload):
        from deeptutor.api.routers import auth, unified_ws
        from fastapi import WebSocketDisconnect

        frame = json.dumps({
            "type": "submit_user_reply", "turn_id": "t", "protocol_version": "2.0",
            "command_id": command_id, **payload,
        })
        socket = NS(
            accept=AsyncMock(), send_text=AsyncMock(),
            receive_text=AsyncMock(side_effect=[frame, WebSocketDisconnect()]),
            app=NS(state=NS(application_container=NS(turns=self.service))),
        )
        with patch.object(auth, "ws_require_auth", AsyncMock(return_value=None)):
            await unified_ws.unified_websocket(socket)
        socket.send_text.assert_awaited_once()
        return json.loads(socket.send_text.await_args.args[0])

    async def test_delayed_tab_cannot_claim_the_next_card_in_one_turn(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        execution = await self._start()
        history = NS(conversation_history=[], conversation_summary="", context_text="", token_count=0, budget=100)
        self.runtime._create_context_builder = lambda: NS(build=AsyncMock(return_value=history))
        self.runtime._maybe_generate_session_title = AsyncMock()
        receipts, delivered = [], []

        async def send(name, version, text):
            ack = await self._wire_reply(name, waiting_version=version, answers=[{
                "questionId": "q1", "text": text,
            }])
            receipts.append((ack["command_id"], ack["accepted"]))

        async def engine(context):
            # Different cards may legitimately reuse a short question ID.
            for index in (1, 2):
                yield StreamEvent(type=StreamEventType.TOOL_RESULT, source="chat", metadata={
                    "tool": "ask_user", "tool_call_id": f"call-{index}",
                    "tool_metadata": {"ask_user": {"questions": [{"id": "q1"}]}},
                })
                card = (await self.owner.read_events("t"))[-1]
                version = card["metadata"]["waiting_version"]
                if index == 1:
                    first = version
                    await send("sent", first, "first")
                else:
                    await send("sent", first, "first")  # first ACK lost
                    await send("late", first, "stale")
                    await send("current", version, "second")
                reply = await context.runtime.wait_for_user_reply()
                delivered.append(reply["answers"][0]["text"])
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="done")

        self.runtime.turn_engine = NS(execute=engine)
        with patch("deeptutor.services.workspace.activity.data_activity", nullcontext), \
                patch("deeptutor.runtime.memory_reclaim.schedule_memory_reclaim"), \
                patch("deeptutor.services.storage.get_attachment_store", return_value=NS()):
            execution.task = asyncio.create_task(self.runtime._run_turn(execution))
            execution.coordination_task = asyncio.create_task(self.runtime._coordinate_execution(execution))
            await asyncio.wait_for(execution.task, 15)
        turn = await self.store.get_turn("t")
        self.assertEqual("completed", turn["status"], turn.get("error"))
        self.assertEqual([("sent", True), ("sent", True), ("late", False), ("current", True)], receipts)
        self.assertEqual(["first", "second"], delivered)
        events = await self.store.get_events("t", 0)
        self.assertEqual([2, 4], [event["metadata"]["waiting_version"]
                                 for event in events if event["type"] == "tool_result"])

    async def test_version_validation_and_legacy_text(self):
        await self._start()
        await self.store.transition_turn("t", "waiting_input", expected_status="running")
        with patch("deeptutor.services.workspace.activity.data_activity", nullcontext):
            for value in (True, 0, -1, 2.5, "2"):
                ack = await self._wire_reply("invalid", waiting_version=value, text="stale")
                self.assertEqual("invalid_command", ack["error_code"])
            self.assertTrue((await self._wire_reply("legacy", text="answer"))["accepted"])
        self.assertEqual(1, len(await self.owner.read_commands("t")))

    async def test_reply_after_stop_is_not_acknowledged_as_delivered(self):
        await self._start()
        await self.store.transition_turn("t", "waiting_input", expected_status="running")
        with patch("deeptutor.services.workspace.activity.data_activity", nullcontext):
            self.assertTrue(await self.service.cancel_turn("t", command_id="stop"))
            ack = await self._wire_reply("late", waiting_version=2, text="answer")
        self.assertFalse(ack["accepted"])
        self.assertEqual(["cancel"], [cmd.kind for _, cmd in await self.owner.read_commands("t")])

    async def _failed_submission(self, *, with_answer=True):
        await self.store.reserve_submission("submission", "fixture", "s")
        await self.store.begin_turn("s", turn_id="original", submission_id="submission")
        user = await self.store.add_message("s", "user", "question", metadata={
            "client_submission_id": "submission", "turn_id": "original",
        })
        answer = None
        if with_answer:
            answer = await self.store.add_message("s", "assistant", "partial", parent_message_id=user)
            await self.store.link_turn_message("original", answer)
        await self.store.transition_turn("original", "failed", expected_status="running")
        return user, answer

    async def test_repeated_stale_resend_cannot_bypass_branch_check(self):
        user, answer = await self._failed_submission()
        child = await self.store.add_message("s", "user", "follow-up", parent_message_id=answer)
        for attempt in ("first-retry", "second-retry"):
            with self.assertRaisesRegex(RuntimeError, "Reload"):
                await self.store.begin_turn("s", turn_id=attempt, submission_id="submission")
            self.assertIsNone(await self.store.get_turn(attempt))
            self.assertEqual("original", (await self.store.submission_turn("submission"))["id"])
        self.assertEqual([user, answer, child], [row["id"] for row in await self.store.get_message_path("s", child)])

    async def test_resend_after_another_tab_replaced_the_answer(self):
        user, answer = await self._failed_submission()
        self.assertTrue(await self.store.remove_regeneration_answer("s", user, answer))
        replacement = await self.store.add_message("s", "assistant", "other tab", parent_message_id=user)
        with self.assertRaisesRegex(RuntimeError, "Reload"):
            await self.store.begin_turn("s", submission_id="submission")
        self.assertEqual(replacement, (await self.store.get_last_message("s"))["id"])

    async def test_missing_answer_link_must_not_bypass_a_saved_child(self):
        user, _ = await self._failed_submission(with_answer=False)
        await self.store.add_message("s", "assistant", "later answer", parent_message_id=user)
        with self.assertRaisesRegex(RuntimeError, "Reload"):
            await self.store.begin_turn("s", submission_id="submission")

    async def test_legitimate_resend_reuses_the_original_question_and_receipt(self):
        from deeptutor.services.session.protocol import (
            SUBMISSION_ASSISTANT_FIELD, SUBMISSION_PREVIOUS_TURN_FIELD,
            SUBMISSION_REPLAY_FIELD, SUBMISSION_USER_FIELD,
        )
        user, answer = await self._failed_submission()
        retry = await self.store.begin_turn("s", turn_id="retry", submission_id="submission")
        self.assertEqual((user, answer, "original"), (
            retry[SUBMISSION_USER_FIELD], retry[SUBMISSION_ASSISTANT_FIELD],
            retry[SUBMISSION_PREVIOUS_TURN_FIELD],
        ))
        replay = await self.store.begin_turn("s", turn_id="again", submission_id="submission")
        self.assertTrue(replay[SUBMISSION_REPLAY_FIELD])
        self.assertEqual("retry", replay["id"])


if __name__ == "__main__":
    unittest.main()
