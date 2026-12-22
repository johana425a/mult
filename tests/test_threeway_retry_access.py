"""Offline Resend checks using real admission, execution, traces and SQLite."""

import asyncio
from contextlib import nullcontext
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]):
    import test_followup_replay as fixtures

setUpModule = fixtures.setUpModule


class RetryAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        from deeptutor.services.session.sqlite_store import SQLiteSessionStore
        from deeptutor.services.session.turn_runtime import TurnRuntimeManager
        from deeptutor.services import workspace

        # Reuse the offline model, policy and workspace bindings, then run the
        # real manager against a separate database for each scenario.
        fixtures.RoutedToolTests.setUp(self)
        workspace.get_content_workspace_service().create_runtime_context = lambda **_: None
        self.resolver.return_value = (NS(model="offline"), None, {"model_id": "offline"})
        self.store = SQLiteSessionStore(Path.cwd() / self._testMethodName / "session.db")
        await self.store.create_session(session_id="s")
        self.grants_seen = []
        self.runtime = TurnRuntimeManager(store=self.store, turn_engine=NS(execute=self.offline_engine))
        history = NS(conversation_history=[], conversation_summary="", context_text="", token_count=0, budget=100)
        self.runtime._create_context_builder = lambda: NS(build=AsyncMock(return_value=history))
        self.runtime._maybe_generate_session_title = AsyncMock()
        self.enterContext(patch("deeptutor.services.workspace.activity.data_activity", nullcontext))
        self.enterContext(patch("deeptutor.runtime.memory_reclaim.schedule_memory_reclaim"))
        self.enterContext(patch("deeptutor.services.storage.get_attachment_store", return_value=NS()))
        self.enterContext(patch("deeptutor.services.skill.runtime.skill_manifest", return_value=""))

    async def offline_engine(self, context):
        from deeptutor.core.stream import StreamEvent, StreamEventType

        self.grants_seen.append(context.metadata["_harness_workspace_access"])
        yield StreamEvent(type=StreamEventType.ERROR, source="chat", content="fixture", metadata={
            "turn_terminal": True, "status": "failed", "retryable": True,
        })

    async def finish(self, request):
        _, turn = await request
        execution = self.runtime._executions[turn["id"]]
        await asyncio.wait_for(execution.task, 10)
        stored = await self.store.get_turn(turn["id"])
        self.assertEqual(stored["status"], "failed", stored.get("error"))
        # A retry that wrote nothing gives back the text it was to replace.
        done = (await self.store.get_turn_events(turn["id"]))[-1]
        answer = stored["assistant_message_id"] or done["metadata"].get("kept_answer_id")
        self.assertIsNotNone(answer, stored.get("error"))
        return answer

    async def start(self, access, **kwargs):
        return await self.finish(self.runtime.start_turn({
            "session_id": "s", "language": "en", "content": "question", "capability": "chat",
            "workspace_access": access, "auto_route": False, **kwargs,
        }))

    async def retry(self, answer_id, access, *, replay=True):
        from deeptutor.api.contracts.turn_protocol import RegenerateCommand

        overrides = {"workspace_access": access, "replay_snapshot": replay}
        if answer_id is not None:
            overrides["target_assistant_id"] = answer_id
        command = RegenerateCommand(session_id="s", protocol_version="2.0", overrides=overrides)
        return await self.finish(self.runtime.regenerate_last_turn("s", command.overrides))

    async def test_resend_inherits_failed_attempt_but_fresh_regenerate_uses_original(self):
        for _ in range(9):
            await self.store.add_message("s", "assistant", "padding")
        answer = await self.start("full")
        self.assertEqual(11, answer)
        failed = await self.retry(answer, "workspace", replay=False)
        self.assertEqual(12, failed)
        resent = await self.retry(failed, "full")
        self.assertEqual(["full", "workspace", "workspace"], self.grants_seen)
        fresh = await self.retry(resent, "full", replay=False)
        await self.retry(fresh, "full")
        self.assertEqual(["full", "full"], self.grants_seen[-2:])
        question = await self.store.get_last_message("s", role="user")
        self.assertEqual(10, question["id"])
        self.assertEqual("full", question["metadata"]["request_snapshot"]["workspaceAccess"])

    async def test_repeat_submission_cannot_broaden_the_last_attempt(self):
        await self.store.reserve_submission("same", "fixture", "s")
        for access in ("full", "workspace", "full"):
            await self.start(access, client_submission_id="same")
        self.assertEqual(["full", "workspace", "workspace"], self.grants_seen)

    async def test_target_branch_uses_its_own_receipt_in_both_directions(self):
        first = await self.start("full")
        narrow = await self.retry(first, "workspace", replay=False)
        other = await self.start("full", parent_message_id=None)
        full = await self.retry(other, "full", replay=False)
        await self.retry(narrow, "full")
        await self.retry(full, "full")
        self.assertEqual(["workspace", "full"], self.grants_seen[-2:])

    async def test_failed_without_an_answer_uses_only_its_own_receipt(self):
        answer = await self.start("full")
        question = await self.store.get_last_message("s", role="user")
        await self.store.delete_message(answer)
        for index, (access, question_id, expected) in enumerate((
            ("workspace", question["id"], "workspace"),
            ("full", question["id"], "full"),
            ("full", question["id"] + 1, "workspace"),
        )):
            turn_id = f"interrupted-{index}"
            await self.store.begin_turn("s", turn_id=turn_id)
            await self.store.append_events(turn_id, [{
                "seq": 1, "source": "turn_runtime", "type": "session", "metadata": {
                    "session_id": "s", "turn_id": turn_id, "regenerate": True,
                    "regenerated_from_message_id": question_id, "workspace_access": access,
                },
            }])
            await self.store.transition_turn(turn_id, "failed", expected_status="running")
            resent = await self.retry(None, "full")
            self.assertEqual(expected, self.grants_seen[-1])
            await self.store.delete_message(resent)

    async def test_linked_original_grant_and_legacy_regeneration_without_grant(self):
        original = await self.start("full")
        answer = await self.retry(original, "full")
        self.assertEqual(["full", "full"], self.grants_seen)
        question = await self.store.get_last_message("s", role="user")
        await self.store.delete_message(answer)
        await self.store.begin_turn("s", turn_id="old")
        old = await self.store.add_message("s", "assistant", "old", parent_message_id=question["id"])
        await self.store.link_turn_message("old", old)
        await self.store.transition_turn("old", "failed", expected_status="running")
        await self.retry(old, "full")
        self.assertEqual("workspace", self.grants_seen[-1])

    async def test_legacy_answer_without_proof_is_workspace_only(self):
        await self.store.add_message("s", "user", "question", metadata={
            "request_snapshot": {"workspaceAccess": "full"},
        })
        answer = await self.store.add_message("s", "assistant", "legacy")
        await self.retry(answer, "full")
        self.assertEqual(["workspace"], self.grants_seen)

    async def test_a_kept_answer_does_not_undo_a_narrower_retry(self):
        answer = await self.start("full")
        with self.store._connect() as conn:
            conn.execute("UPDATE messages SET content='half an answer' WHERE id=?", (answer,))
        self.assertEqual(answer, await self.retry(answer, "workspace", replay=False))
        self.assertEqual(answer, await self.retry(answer, "full"))
        self.assertEqual(["full", "workspace", "workspace"], self.grants_seen)

    async def test_original_question_is_still_an_upper_bound(self):
        answer = await self.start("workspace")
        answer = await self.retry(answer, "full", replay=False)
        await self.retry(answer, "full")
        self.assertEqual(["workspace"] * 3, self.grants_seen)


if __name__ == "__main__":
    unittest.main()
