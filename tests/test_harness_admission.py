"""Offline DeepSteam / DeepTutor checks. Run with the bundled Python and -I -B."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch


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

class SelectionTests(unittest.TestCase):
    def test_harness_keeps_setup_on_demand_and_separates_search(self):
        from deeptutor.capabilities.setup import binding
        from deeptutor.services.config import settings_spec
        def context(message):
            state = {}
            return NS(active_capability='chat', user_message=message,
                      conversation_history=[], extension=lambda _: state)
        with patch.dict(os.environ, {'DEEPSTEAM_HARNESS_CORE':'1'}), \
                patch.object(settings_spec, 'setting_specs', return_value={
                    'catalog.search': NS(read=lambda: None),
                    'catalog.embedding': NS(read=lambda: None)}):
            self.assertFalse(binding.is_setup_turn(context('Please read this text file.')))
            self.assertTrue(binding.is_setup_turn(context('Configure DeepSteam')))
            search = next(x for x in binding.setup_gaps() if x.key=='catalog.search')
            self.assertIn('Harness', search.remedy)
            self.assertNotIn('unavailable', search.remedy)
            os.environ['DEEPSTEAM_HARNESS_CORE']='0'
            self.assertIn('unavailable', next(x for x in binding.setup_gaps() if x.key=='catalog.search').remedy)

    def test_transport_and_service_normalize_the_same_vocabulary(self):
        from deeptutor.core.turn_request import LLMSelection as Wire
        from deeptutor.services.model_selection.llm import LLMSelection as Service
        for effort in ('none','minimal','low','medium','high','xhigh','max','',None):
            request = dict(profile_id='fixture', model_id='id',
                           reasoning_effort=f' {effort.upper()} ' if effort is not None else None)
            self.assertEqual(Wire.model_validate(request).reasoning_effort, effort or None)
            self.assertEqual(Service.from_payload(request).reasoning_effort, effort or None)
        for value in ('invalid', 0, False, ['low']):
            request['reasoning_effort'] = value
            for parse in (Wire.model_validate, Service.from_payload):
                with self.assertRaises(ValueError):
                    parse(request)

    def test_missing_model_options_are_absent(self):
        from deeptutor.multi_user.model_access import _reasoning_options
        self.assertEqual({}, _reasoning_options({'reasoning_effort': None, 'levels': None}, 'levels'))
        self.assertEqual({'reasoning_effort':'none','supported_reasoning_efforts':['none','max']},
                         _reasoning_options({'reasoning_effort':' NONE ', 'levels':['none','max']},'levels'))

    def test_video_zero_is_not_absence(self):
        from deeptutor.core.turn_request import ReadingViewport
        self.assertEqual(ReadingViewport(time_seconds=0).time_seconds, 0)
        self.assertIsNone(ReadingViewport().time_seconds)
        for bad in (True, False, float('inf'), -1.0, float('nan')):
            with self.assertRaises(ValueError):
                ReadingViewport(time_seconds=bad)

    def test_default_selection_replay_only_stores_public_identity(self):
        from deeptutor.services.session._turn_runtime_shared import _request_snapshot_metadata
        payload = {'_resolved_llm_selection': {'profile_id':'p','model_id':'m','api_key':'fixture-only'},
                   '_resolved_model':{'model':'public','reasoning_effort':'high','secret':'fixture-only'}}
        metadata = _request_snapshot_metadata(
            payload=payload, content='question', capability='chat', config={},
            attachments=[], notebook_references=[], history_references=[],
            partner_group_references=[], question_notebook_references=[], book_references=[],
            persona='', memory_references=[], llm_selection=None)
        self.assertNotIn('fixture-only', json.dumps(metadata))
        self.assertEqual(metadata['request_snapshot']['resolvedLlmSelection'],
                         dict(profile_id='p',model_id='m',reasoning_effort='high'))


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def _interrupt(self, replay):
        from deeptutor.services.session.turns.request_preparer import (
            _write_admission, SUBMISSION_REPLAY_FIELD)
        store, coordinator, lease = AsyncMock(), AsyncMock(), NS(fencing_token=73)
        started, commit = asyncio.Event(), asyncio.Event()

        async def write():
            started.set()
            await commit.wait()
            return {'id':'turn-1',SUBMISSION_REPLAY_FIELD:replay}

        waiter = asyncio.create_task(_write_admission(store, coordinator, lease, write()))
        async with asyncio.timeout(5):
            await started.wait()
            waiter.cancel()
            await asyncio.sleep(0)
            waiter.cancel()
            await asyncio.sleep(0)
            coordinator.release_turn.assert_not_called()
            commit.set()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
        coordinator.release_turn.assert_awaited_once_with(lease)
        if replay:
            store.transition_turn.assert_not_awaited()
        else:
            store.transition_turn.assert_awaited_once_with(
                'turn-1','cancelled',expected_status='running',fencing_token=73,
                error='Turn cancelled during admission')

    async def test_disconnect_during_commit(self):
        await self._interrupt(False)

    async def test_duplicate_disconnect_does_not_cancel_a_replayed_turn(self):
        await self._interrupt(True)

    async def test_failed_insert_still_releases_lease(self):
        from deeptutor.services.session.turns.request_preparer import _write_admission
        store, coordinator, lease = AsyncMock(), AsyncMock(), NS(fencing_token=71)
        with self.assertRaisesRegex(RuntimeError, 'insert failed'):
            await _write_admission(store, coordinator, lease, AsyncMock(side_effect=RuntimeError('insert failed'))())
        coordinator.release_turn.assert_awaited_once_with(lease)
        store.transition_turn.assert_not_called()

    async def test_model_change_keeps_active_streams_until_last_release(self):
        from deeptutor.services.llm import provider_factory as pool
        clients = [NS(aclose=AsyncMock()) for _ in range(4)]
        def cfg(model):
            return pool.LLMConfig(model=model, api_key='fixture-only', provider_name='openai')
        with patch.object(pool,'_build_runtime_provider',side_effect=clients):
            with pool.borrow_runtime_provider(cfg('a')) as first:
                with pool.borrow_runtime_provider(cfg('a')) as second:
                    self.assertIs(first, second)
                    pool.get_runtime_provider(cfg('b'))
                    pool.get_runtime_provider(cfg('c'))
                    self.assertEqual(pool.runtime_provider_pool_size(), 2)
                    pool.reset_runtime_provider_pool()
                    await asyncio.sleep(0)
                    first.aclose.assert_not_called()
                    self.assertIsNot(first, pool.get_runtime_provider(cfg('a')))
                await pool.close_runtime_provider_pool()
                first.aclose.assert_not_called()
            await asyncio.sleep(0)
            for client in clients:
                client.aclose.assert_awaited_once()
            self.assertFalse(pool._borrowers or pool._retired)


if __name__ == '__main__':
    unittest.main()
