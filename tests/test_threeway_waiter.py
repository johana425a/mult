"""Offline races between a Harness settlement and native answer delivery."""

import asyncio
from contextlib import nullcontext
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch


def setUpModule():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    unittest.addModuleCleanup(sys.path.pop, 0)
    import test_cross_session

    # The same temporary workspace, store and isolated environment as the
    # existing delayed-tab tests. Neither fixture touches the running desktop.
    test_cross_session.setUpModule()


class WaiterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.enterContext(patch.dict(os.environ, LITELLM_LOCAL_MODEL_COST_MAP="True",
                                    DEEPTUTOR_VERSION_CHECK_ENABLED="false"))
        import test_cross_session
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore

        self.session = test_cross_session.SessionTests()
        self.store = self.session.store = SQLiteSessionStore(Path.cwd() / self._testMethodName / "t.db")
        await self.store.create_session(session_id="s")
        self.execution = await self.session._start()
        self.runtime = self.session.runtime
        history = NS(conversation_history=[], conversation_summary="", context_text="", token_count=0, budget=100)
        self.runtime._create_context_builder = lambda: NS(build=AsyncMock(return_value=history))
        self.runtime._maybe_generate_session_title = AsyncMock()
        self.enterContext(patch("deeptutor.services.workspace.activity.data_activity", nullcontext))
        self.enterContext(patch("deeptutor.runtime.memory_reclaim.schedule_memory_reclaim"))
        self.enterContext(patch("deeptutor.services.storage.get_attachment_store", return_value=NS()))
        self.processed = asyncio.Event()
        read = self.session.owner.read_commands

        async def track_cursor(turn_id, after_id="0-0"):
            if asyncio.current_task() is self.execution.coordination_task and after_id != "0-0":
                self.processed.set()
            return await read(turn_id, after_id)

        self.session.owner.read_commands = track_cursor

    async def _run_engine(self, engine):
        self.runtime.turn_engine = NS(execute=engine)
        self.execution.task = asyncio.create_task(self.runtime._run_turn(self.execution))
        self.execution.coordination_task = asyncio.create_task(self.runtime._coordinate_execution(self.execution))
        await asyncio.wait_for(self.execution.task, 15)
        turn = await self.store.get_turn("t")
        self.assertEqual(turn["status"], "completed", turn.get("error"))

    async def _settle_then_advance(self, *, block_lock):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        execution = self.execution
        paused, release = asyncio.Event(), asyncio.Event()
        get_turn = self.store.get_turn
        observed = []

        async def delay():
            if asyncio.current_task() is execution.coordination_task and not paused.is_set():
                paused.set()
                await release.wait()

        async def slow_read(*args, **kwargs):
            row = await get_turn(*args, **kwargs)
            if row and row["status"] == "waiting_input":
                await delay()
            return row

        class SlowLock(asyncio.Lock):
            async def acquire(self):
                await delay()
                return await super().acquire()

        if block_lock:
            self.runtime._lock = SlowLock()
        else:
            self.store.get_turn = slow_read

        def card(name):
            return StreamEvent(type=StreamEventType.TOOL_RESULT, source="chat", metadata={
                "tool": "ask_user", "tool_call_id": name,
                "tool_metadata": {"ask_user": {"questions": [{"id": "topic"}]}},
            })

        async def send(name, version, text):
            ack = await self.session._wire_reply(name, waiting_version=version, text=text)
            observed.append((name, ack["accepted"]))

        async def engine(context):
            yield card("A")
            old = asyncio.create_task(context.runtime.wait_for_user_reply())
            await send("old", 2, "expired-A")
            await asyncio.wait_for(paused.wait(), 3)
            old.cancel("harness_question_settled")
            await asyncio.gather(old, return_exceptions=True)
            observed.append((await get_turn("t"))["status"])
            yield card("B")
            observed.append((await get_turn("t"))["state_version"])
            release.set()
            await asyncio.wait_for(self.processed.wait(), 3)
            # The old receipt stays valid, even when the old card settled in
            # another view. Only the fresh answer can occupy the second slot.
            await send("old", 2, "expired-A")
            await send("stale", 2, "expired-A")
            await send("current", 4, "actual-B")
            reply = await asyncio.wait_for(context.runtime.wait_for_user_reply(), 3)
            observed.append(reply["text"])
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="done")

        await self._run_engine(engine)
        self.assertEqual(observed, [
            ("old", True), "running", 4, ("old", True), ("stale", False), ("current", True), "actual-B",
        ])

    async def test_stale_turn_snapshot_cannot_answer_next_card(self):
        await self._settle_then_advance(block_lock=False)

    async def test_lock_wait_cannot_redirect_a_checked_command(self):
        await self._settle_then_advance(block_lock=True)

    async def test_delivery_can_beat_the_parked_version_read(self):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        committed, release = asyncio.Event(), asyncio.Event()
        get_turn = self.store.get_turn
        observed = []

        async def slow_read(*args, **kwargs):
            row = await get_turn(*args, **kwargs)
            if row and row["status"] == "waiting_input" and not committed.is_set():
                committed.set()
                await release.wait()
            return row

        async def engine(context):
            pending = asyncio.create_task(context.runtime.wait_for_user_reply())
            await asyncio.wait_for(committed.wait(), 3)
            try:
                ack = await self.session._wire_reply("early", waiting_version=2, text="accepted")
                observed.append(ack["accepted"])
                await asyncio.wait_for(self.processed.wait(), 3)
            finally:
                release.set()
            observed.append((await asyncio.wait_for(pending, 3))["text"])
            yield StreamEvent(type=StreamEventType.CONTENT, source="chat", content="done")

        self.store.get_turn = slow_read
        await self._run_engine(engine)
        self.assertEqual(observed, [True, "accepted"])

    async def test_only_a_missing_waiter_for_the_same_pause_cancels_the_runner(self):
        await self.session.owner.submit_command("t", "submit_user_reply", {
            "text": "expired", "waiting_version": 2,
        })
        commands = await self.session.owner.read_commands("t")
        for version, restored, cancelled in [(4, False, False), (2, True, False), (2, False, True)]:
            with self.subTest(version=version, restored=restored):
                self.runtime._reply_queues.clear()
                self.session.owner.read_commands = AsyncMock(side_effect=[commands, asyncio.CancelledError()])
                values = iter((2, version))

                async def get_turn(_):
                    current = next(values)
                    if restored and self.store.get_turn.await_count == 2:
                        self.runtime._reply_queues["t"] = asyncio.Queue(maxsize=1)
                    return {"status": "waiting_input", "state_version": current}

                self.store.get_turn = AsyncMock(side_effect=get_turn)
                task = self.execution.task = asyncio.create_task(asyncio.Event().wait())
                try:
                    await asyncio.gather(self.runtime._coordinate_execution(self.execution),
                                         return_exceptions=True)
                    self.assertEqual(bool(task.cancelling()), cancelled)
                    self.assertFalse(self.execution.lease_lost)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
