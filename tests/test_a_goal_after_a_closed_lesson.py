"""A goal can be changed again when the app was closed during its lesson (ADR 0066).

The records of the conversations and of the goal, the end of a lost turn and the
routes of the goal are real. The lesson itself is only written down.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream' / 'DeepTutor')]

with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
    from deeptutor.api.routers import mastery_path

from deeptutor.app.service import TurnApplicationService  # noqa: E402
from deeptutor.learning.models import KnowledgePoint, LearningModule  # noqa: E402
from deeptutor.learning.service import LearningService  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402
from deeptutor.runtime.coordination.memory import MemoryCoordinator  # noqa: E402
from deeptutor.runtime.coordination.recovery import end_lost_turn  # noqa: E402
from deeptutor.services.session.sqlite_store import SQLiteSessionStore  # noqa: E402
from fastapi import HTTPException  # noqa: E402


class AGoalAfterAClosedLesson(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory(prefix='closed-lesson-', ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.chats = SQLiteSessionStore(home / 'chats.db')
        self.goals = LearningStore(root=home / 'learning')
        points = [KnowledgePoint(id='bio_m0_kp0', name='Km', type='concept', module_id='bio_m0')]
        LearningService(self.goals).replace_modules_for_path(
            'bio', [LearningModule(id='bio_m0', name='Enzymes', order=0, knowledge_points=points)])
        # A new run of the app: its coordinator knows nothing of the lesson.
        self.coordinator = MemoryCoordinator()
        turns = TurnApplicationService(
            SimpleNamespace(get=lambda: self.chats), SimpleNamespace(get=lambda _store: None), self.coordinator)
        for patch in (mock.patch.dict(os.environ, {'DEEPTUTOR_HOME': folder.name}),
                      mock.patch.object(mastery_path, 'LearningStore', lambda: self.goals),
                      mock.patch.object(mastery_path, '_turn_application_service', lambda: turns)):
            patch.start()
            self.addCleanup(patch.stop)
        await self.chats.create_session(session_id='lesson')
        await self.chats.begin_turn('lesson', capability='mastery_path', turn_id='t1', owner_id='earlier run', fencing_token=1)
        self.goals.acquire_path_lease('bio', 'lesson', 't1')

    async def changed(self) -> bool:
        """What the buttons of a goal do: start again, delete, edit the outline, choose a point."""
        return (await mastery_path.clear_focus('bio'))['status'] == 'ok' and self.goals.get_path_lease('bio') is None

    async def test_the_lesson_was_ended_when_the_app_came_back(self):
        self.assertTrue(await end_lost_turn(self.coordinator, self.chats, await self.chats.get_turn('t1')))
        self.assertTrue(await self.changed())

    async def test_nobody_has_ended_the_lesson_yet(self):
        self.assertTrue(await self.changed())
        self.assertEqual('failed', (await self.chats.get_turn('t1'))['status'])

    async def test_the_conversation_was_deleted_since(self):
        await self.chats.delete_session('lesson')
        self.assertTrue(await self.changed())

    async def test_a_lesson_that_ends_by_itself_just_now_is_waited_for(self):
        lease = await self.coordinator.acquire_turn('t1', 'scope:lesson', 'this run')
        await self.chats.transition_turn('t1', 'completed', expected_status='running')
        change = asyncio.create_task(self.changed())
        await asyncio.sleep(0.2)
        self.assertFalse(change.done())
        await self.coordinator.release_turn(lease)
        self.assertTrue(await change)

    async def test_a_change_that_the_app_was_closed_in_blocks_no_other(self):
        self.goals.release_path_lease('bio')
        self.goals.acquire_path_lease('bio', '__path_api__', 'api-1', bind_session=False)
        with self.assertRaises(HTTPException) as refused:  # It is at work.
            await self.changed()
        self.assertEqual(409, refused.exception.status_code)
        with mock.patch.object(mastery_path, '_STARTED', mastery_path.time.time() + 1):  # It was, before a restart.
            self.assertTrue(await self.changed())


if __name__ == '__main__':
    unittest.main()
