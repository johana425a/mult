"""Loopback and in-memory fixtures. No sign-in, provider calls or user profile."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integration.harness_bridge import HarnessBridge, HarnessError, HarnessTransport
from integration.unified_model_runtime import ExecutionLease, UnifiedModelRuntime, install_unified_model_routes
from portal.storage import Store
from scripts import harness_runtime
from scripts.storage_paths import StoragePaths


def route(name='current', previous=None):
    identity = 'dsroute_' + name
    return {'model': 'deepseek-flash', 'route_id': identity, 'route': 'account',
            'profile_id': 'deepsteam-harness-' + identity, 'targets': ['learning'],
            'capabilities': {'text': True, 'vision': False}, 'previous': previous,
            'context_metadata_revision': 1, 'learning_defaults_revision': 1,
            'guard': 'test-only-guard' * 3}


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name))
        self.health = {'healthy': True, 'instance_id': 'first'}
        self.account = {'authenticated': False}
        self.posts = []
        self.transport = SimpleNamespace(host=self.host, native=AsyncMock(), native_service=AsyncMock())
        self.bridge = HarnessBridge(self.store, transport=self.transport)

    async def host(self, method, path, body=None, **kwargs):
        if path == '/health':
            return dict(self.health)
        if path == '/account/status':
            return dict(self.account)
        if path == '/routes':
            self.posts.append(body['route_id'])
            await asyncio.sleep(0)
            if body['route_id'] == 'dsroute_retired':
                raise HarnessError('invalid_route', 'Retired', 400)
            return {'registered': True}
        raise AssertionError('Unexpected Host operation ' + path)

    def operation(self, status, **fields):
        value = {'id': 'operation', 'mode': 'account', 'status': status, 'revision': 2, **fields}
        self.store.save_harness_state(value)
        return value

    async def test_concurrent_resolutions_restore_once_per_restart(self):
        current = route(previous=route('retired', previous=route('older')))
        self.store.save_harness_state(current, 'current')
        await self.bridge.restore_routes()
        self.assertEqual(self.posts, ['dsroute_current', 'dsroute_retired', 'dsroute_older'])
        self.health['instance_id'] = 'second'
        selection = {'profile_id': current['profile_id'], 'model_id': current['route_id']}
        self.transport.native_service.return_value = {'selection': selection, 'provider': {},
            'harness_route': {'route_id': current['route_id'], 'base_url': 'http://127.0.0.1:3796/v1',
                               'guard': current['guard']},
            'resolved_model': {'model': 'deepseek-flash', 'provider': 'deepseek', 'capabilities': {'tools': True}}}
        results = await asyncio.gather(*(self.bridge.workspace_provider(selection) for _ in range(4)))
        self.assertEqual(self.posts.count('dsroute_current'), 2)
        self.assertTrue(all(item['route_id'] == 'dsroute_current' for item in results))
        self.assertEqual(self.transport.native_service.await_count, 4)

    async def test_unchanged_host_can_register_an_inactive_route(self):
        current = route(previous=route('older'))
        self.store.save_harness_state(current, 'current')
        await self.bridge._ensure_routes(route_id='dsroute_current')
        await self.bridge._ensure_routes(route_id='dsroute_older')
        self.assertEqual(self.posts, ['dsroute_current', 'dsroute_older'])
        self.store.save_harness_state(None, 'current')
        with self.assertRaises(HarnessError) as failure:
            await self.bridge._ensure_routes(route_id='dsroute_older')
        self.assertEqual(failure.exception.code, 'connection_unavailable')

    async def test_no_stale_metadata_overwrites_newer_route(self):
        old = route()
        self.store.save_harness_state(old, 'current')
        async def catalog(method, path):
            self.store.save_harness_state(route('new'), 'current')
            return {'catalog': {'services': {'llm': {'profiles': [
                {'id': old['profile_id'], 'base_url': 'http://127.0.0.1:3796/v1',
                 'models': [{'id': old['route_id'], 'model': old['route_id']}]}
            ]}}}}
        self.transport.native = catalog
        with self.assertRaises(HarnessError):
            await self.bridge._reconcile_context_metadata(old)
        self.assertEqual(self.store.harness_state('current'), route('new'))

    async def test_foreign_model_does_not_need_a_managed_catalog_repair(self):
        current = route()
        current.pop('context_metadata_revision')
        self.store.save_harness_state(current, 'current')
        selection = {'profile_id': 'custom', 'model_id': 'independent'}
        self.transport.native_service.return_value = {'execution_id': 'lease', 'selection': selection,
            'provider': {'model': 'lease', 'base_url': 'http://localhost', 'api_key': 'fixture'},
            'resolved_model': {'model': 'alternate'}}
        result = await self.bridge.workspace_provider(selection)
        self.assertEqual(result['resolved_model']['model'], 'alternate')
        self.assertFalse(result['search_route']['eligible'])
        self.transport.native.assert_not_awaited()
        self.assertFalse(self.posts)

    async def test_official_route_uses_native_adapter_once_without_proxy_lease(self):
        for mode, provider in [('account', 'deepseek-account'), ('apikey', 'deepseek-official')]:
            with self.subTest(mode=mode):
                current = route(mode)
                current.update(route=mode, secret_ref='test-ref')
                self.store.save_harness_state(current, 'current')
                selection = {'profile_id': current['profile_id'], 'model_id': current['route_id'],
                             'reasoning_effort': 'low'}
                snapshot = {'provider': 'deepseek', 'model': current['model'], 'reasoning_effort': 'low',
                    'configuration_revision': 'revision', 'context_window': 1000000,
                    'capabilities': {'tools': True, 'vision': True, 'vision_verified': True}}
                config = SimpleNamespace(model=current['route_id'], base_url='http://127.0.0.1:3796/v1',
                    effective_url=None, extra_headers={}, get_api_key=lambda: current['guard'])
                runtime = UnifiedModelRuntime()
                runtime.resolve = Mock(return_value=(config, selection, snapshot))
                async def native(method, path, body):
                    self.assertEqual((method, path), ('POST', 'model-executions'))
                    self.assertTrue(body.get('prefer_harness'))
                    return runtime.freeze(body['llm_selection'], body['surface'], prefer_harness=True)
                self.transport.native_service = native
                context = SimpleNamespace(get_current_user=lambda: None)
                with patch.dict(sys.modules, {'deeptutor.multi_user.context': context}), patch.object(
                        self.store, 'harness_secret', return_value='fixture-key') as secret:
                    result = await self.bridge.workspace_provider(selection)
                runtime.resolve.assert_called_once_with(selection, 'workspace')
                self.assertFalse(runtime.leases)
                self.assertEqual(result['provider'], provider)
                self.assertEqual(result['model'], current['model'])
                self.assertEqual(result['route_id'], current['route_id'])
                self.assertEqual(result['context_window'], snapshot['context_window'])
                self.assertEqual(result['resolved_model'], snapshot)
                self.assertEqual(result['llm_selection'], selection)
                self.assertNotIn('base_url', result)
                self.assertNotIn(current['guard'], json.dumps(result))
                if mode == 'apikey':
                    secret.assert_called_once_with('test-ref')
                    self.assertEqual(result['api_key'], 'fixture-key')
                    self.assertEqual(result['search_route']['api_key'], 'fixture-key')
                else:
                    secret.assert_not_called()
                    self.assertNotIn('api_key', result)

    async def test_reused_profile_id_without_managed_guard_never_inherits_search(self):
        current = route()
        current.update(route='apikey', secret_ref='test-ref', capabilities={'text': True, 'vision': True})
        self.store.save_harness_state(current, 'current')
        selection = {'profile_id': current['profile_id'], 'model_id': current['route_id']}
        self.transport.native_service.return_value = {'execution_id': 'lease', 'selection': selection,
            'provider': {'model': 'lease', 'base_url': 'http://localhost', 'api_key': 'fixture'},
            'resolved_model': {'model': 'alternate', 'image_verification': {'status': 'not_verified'}}}
        with patch.object(self.store, 'harness_secret') as secret:
            result = await self.bridge.workspace_provider(selection)
            secret.assert_not_called()
        self.assertEqual(result['provider'], 'deepsteam-custom')
        self.assertFalse(result['search_route']['eligible'])
        self.assertFalse(result['vision_verified'])
        self.transport.native_service.assert_awaited_once()

    async def test_mismatched_direct_route_never_receives_a_secret(self):
        current = route()
        current.update(route='apikey', secret_ref='test-ref')
        selection = {'profile_id': current['profile_id'], 'model_id': current['route_id']}
        result = {'selection': selection, 'provider': {},
                  'harness_route': {'route_id': current['route_id'], 'base_url': 'http://127.0.0.1:3796/v1',
                                    'guard': current['guard']},
                  'resolved_model': {'model': current['model'], 'provider': 'deepseek', 'capabilities': {'tools': True}}}
        with patch.object(self.store, 'harness_secret') as secret:
            for section, patch_fields in [
                    ('selection', {'profile_id': 'other'}),
                    ('harness_route', {'base_url': 'https://wrong.invalid'}),
                    ('harness_route', {'guard': 'changed' * 6}),
                    ('harness_route', {'route_id': 'dsroute_other'}),
                    ('resolved_model', {'model': 'deepseek-v4-pro'}),
                    ('resolved_model', {'capabilities': {'tools': False}}),
                    ('current', {'targets': ['classroom']}),
                    ('current', {'capabilities': {'text': False}})]:
                with self.subTest(section=section, changed=next(iter(patch_fields))):
                    changed = deepcopy(result)
                    saved = deepcopy(current)
                    (saved if section == 'current' else changed[section]).update(patch_fields)
                    self.store.save_harness_state(saved, 'current')
                    self.transport.native_service.return_value = changed
                    with self.assertRaises(HarnessError) as failure:
                        await self.bridge.workspace_provider(selection)
                    self.assertEqual(failure.exception.code, 'model_configuration_changed')
            secret.assert_not_called()
            self.assertFalse(self.posts)

    async def test_direct_route_image_proof_keeps_selected_model_and_reasoning(self):
        current = route()
        current['capabilities']['vision'] = True
        self.store.save_harness_state(current, 'current')
        selection = {'profile_id': current['profile_id'], 'model_id': current['route_id']}
        public = {'provider': 'deepseek', 'model': current['model'], 'configuration_revision': 'stable',
                  'reasoning_effort': 'none', 'selection_source': 'default',
                  'capabilities': {'tools': True}, 'image_verification': {'status': 'not_verified'}}
        async def native(method, path, body):
            if path == 'model-executions':
                return {'selection': selection, 'provider': {}, 'resolved_model': public,
                    'harness_route': {'route_id': current['route_id'], 'base_url': 'http://127.0.0.1:3796/v1',
                                      'guard': current['guard']}}
            self.assertEqual(path, 'model-image-verification')
            self.assertNotIn('execution_id', body)
            return {'selection': selection, 'resolved_model': {**public, 'selection_source': 'override',
                'capabilities': {'tools': True, 'vision': True, 'vision_verified': True},
                'image_verification': {'status': 'verified'}}}
        self.transport.native_service = native
        result = await self.bridge.workspace_provider()
        self.assertTrue(result['vision_verified'])
        self.assertEqual(result['resolved_model']['selection_source'], 'default')
        self.assertEqual(result['resolved_model']['reasoning_effort'], 'none')

    async def test_health_or_account_outage_does_not_end_authorization(self):
        self.operation('authorizing', auth_attempt_id='attempt')
        self.health['healthy'] = False
        self.assertFalse((await self.bridge.status())['available'])
        self.assertEqual(self.store.harness_state()['status'], 'authorizing')
        self.transport.host = AsyncMock(side_effect=HarnessError('host_unavailable', 'Offline'))
        self.assertFalse((await self.bridge.status())['available'])
        self.assertEqual(self.store.harness_state()['status'], 'authorizing')

    async def test_poll_started_before_login_cannot_end_new_attempt(self):
        async def stale_get(method, path):
            if path == '/account/status':
                self.operation('authorizing', auth_attempt_id='attempt')
            return await self.host(method, path)
        self.transport.host = stale_get
        result = await self.bridge.status()
        self.assertEqual(result['operation']['status'], 'authorizing')
        self.account = {'authenticated': True, 'attempt': {'id': 'attempt', 'phase': 'succeeded'}}
        self.transport.host = self.host
        self.assertEqual((await self.bridge.status())['operation']['status'], 'awaiting_model')

    async def test_invalid_login_location_leaves_connection_retryable(self):
        self.transport.host = AsyncMock(side_effect=[{'attempt_id': 'first',
            'authorization_url': 'https://platform.deepseek.com:invalid/dsh/authorize'}, {}, {
            'attempt_id': 'second', 'authorization_url': 'https://platform.deepseek.com/dsh/authorize'}])
        with self.assertRaises(HarnessError) as failure:
            await self.bridge.start()
        self.assertEqual(failure.exception.code, 'authorization_url_invalid')
        self.assertEqual(self.store.harness_state()['status'], 'failed')
        self.assertEqual((await self.bridge.start())['operation']['status'], 'authorizing')

    async def test_cancelled_login_can_restart(self):
        started = asyncio.Event()
        async def pending(method, path, *args, **kwargs):
            if path == '/account/login/cancel':
                return {}
            started.set()
            await asyncio.Event().wait()
        self.transport.host = pending
        task = asyncio.create_task(self.bridge.start())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.store.harness_state()['status'], 'failed')
        self.assertEqual(self.store.harness_state()['error_code'], 'authorization_interrupted')

    async def test_search_preview_rejects_changed_endpoint(self):
        current = route()
        self.store.save_harness_state(current, 'current')
        self.account = {'authenticated': True}
        profile = {'id': current['profile_id'], 'base_url': 'http://127.0.0.1:3796/v1',
                   'models': [{'id': current['route_id'], 'model': current['route_id'],
                               'actual_model': current['model']}]}
        self.transport.native.return_value = {'catalog': {'services': {'llm': {
            'profiles': [profile], 'active_profile_id': current['profile_id'], 'active_model_id': current['route_id']}}}}
        self.assertTrue((await self.bridge.workspace_search_status())['eligible'])
        profile['base_url'] = 'https://custom.invalid'
        self.assertFalse((await self.bridge.workspace_search_status())['eligible'])

    async def test_cancel_stops_inflight_probe_without_overwriting_terminal_state(self):
        self.operation('awaiting_model', credential_set=True)
        started, stopped = asyncio.Event(), asyncio.Event()
        async def probe(method, path, *args, **kwargs):
            if path == '/account/login/cancel':
                return {}
            self.assertEqual(path, '/probe')
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        self.transport.host = probe
        task = asyncio.create_task(self.bridge.probe('operation', 2, 'deepseek-flash'))
        await asyncio.wait_for(started.wait(), 2)
        await self.bridge.cancel('operation', 3)
        result = await asyncio.wait_for(task, 2)
        self.assertTrue(stopped.is_set())
        self.assertEqual(result['operation']['status'], 'cancelled')
        self.assertEqual(self.store.harness_state()['status'], 'cancelled')
        self.assertFalse(self.bridge.probes)

    async def test_missing_secret_and_interrupted_probe_are_retryable_states(self):
        self.operation('awaiting_model', credential_set=True, mode='apikey', secret_ref='missing')
        result = await self.bridge.probe('operation', 2, 'deepseek-flash')
        self.assertEqual(result['operation']['status'], 'credential_invalid')
        self.operation('probing', credential_set=True)
        await self.bridge.restore_routes()
        self.assertEqual(self.store.harness_state()['status'], 'probe_failed')
        self.assertFalse(self.posts)

    async def test_binding_failures_keep_task_code(self):
        async def handle(request):
            return httpx.Response(403, json={'detail': {'code': 'execution_workspace_protected',
                                                       'message': 'Choose another workspace.'}})
        @asynccontextmanager
        async def client(**kwargs):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle), **kwargs) as conn:
                yield conn
        transport = HarnessTransport(ROOT)
        with patch('integration.harness_bridge._internal_http_client', client), patch.object(transport, 'token', return_value='test'):
            with self.assertRaises(HarnessError) as failure:
                await transport.native_service('POST', 'workspace-binding', {})
        self.assertEqual(failure.exception.code, 'execution_workspace_protected')

    async def test_verified_image_evidence_uses_only_original_lease(self):
        current = route()
        current['capabilities']['vision'] = True
        self.store.save_harness_state(current, 'current')
        selection = {'profile_id': current['profile_id'], 'model_id': current['route_id']}
        pending = {'status': 'not_verified', 'verified': False, 'supported': False}
        verified = {'verified': True, 'status': 'verified', 'supported': True}
        evidence = SimpleNamespace(status=lambda *args: pending, record=lambda *args, **kwargs: verified)
        runtime = UnifiedModelRuntime(image_registry=evidence)
        config = SimpleNamespace(model=current['route_id'])
        snapshot = {'model': current['model'], 'configuration_revision': 'revision-1',
                    'provider': 'deepseek', 'provider_label': 'DeepSeek', 'capabilities': {'tools': True},
                    'image_verification': pending}
        runtime.leases['fixture'] = ExecutionLease(config, selection, deepcopy(snapshot), None, 'guard', time.monotonic())
        app = FastAPI()
        auth = SimpleNamespace(require_auth=lambda: None)
        with patch.dict(sys.modules, {'deeptutor.api.routers.auth': auth}):
            install_unified_model_routes(app, lambda request: None, runtime=runtime)
        calls = []
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            async def post(method, path, body):
                calls.append(path)
                if path == 'model-executions':
                    return runtime.execution('fixture')
                response = await client.post('/api/contest/internal/' + path, json=body)
                response.raise_for_status()
                return response.json()
            self.transport.native_service = post
            result = await self.bridge.execution_config(llm_selection=selection)
            self.assertEqual(calls, ['model-executions', 'model-image-verification'])
            self.assertEqual(result['execution_id'], 'fixture')
            self.assertTrue(result['resolved_model']['capabilities']['vision_verified'])
            self.assertTrue(runtime.leases['fixture'].snapshot['capabilities']['vision'])
            self.assertEqual(len(runtime.leases), 1)
            mismatch = await client.post('/api/contest/internal/model-image-verification',
                json={'execution_id': 'fixture', 'llm_selection': {'model_id': 'different'}})
            self.assertEqual(mismatch.status_code, 409)
            failed = {'status': 'probe_failed', 'checked_at': 'later', 'verified': False, 'supported': False}
            evidence.status = lambda *args: failed
            denied = await client.post('/api/contest/internal/model-image-verification', json={
                'execution_id': 'fixture', 'llm_selection': selection, 'expected_configuration_revision': 'revision-1',
                'route_id': current['route_id'], 'model': current['model'], 'verified': True})
            self.assertFalse(denied.json()['resolved_model']['capabilities']['vision_verified'])


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        storage = StoragePaths(ROOT, Path(temporary.name).resolve(), True)
        state = storage.process_root / 'harness-state'
        storage.prepare(state)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        isolated = patch.multiple(harness_runtime, STORAGE=storage, STATE=state,
            TOKEN=state / 'control-token', PROFILE=state / 'profile', RECORD=state / 'runtime.json',
            PORT=port, BASE='http://127.0.0.1:' + str(port))
        isolated.start()
        self.addCleanup(isolated.stop)

    def test_invalid_token_repaired_only_when_port_is_free(self):
        harness_runtime.TOKEN.write_bytes(b'broken')
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1', harness_runtime.PORT))
            occupied.listen()
            with self.assertRaisesRegex(RuntimeError, 'occupied'):
                harness_runtime.start()
            self.assertEqual(harness_runtime.TOKEN.read_bytes(), b'broken')
        harness_runtime._ensure_token()
        valid = harness_runtime.TOKEN.read_bytes()
        self.assertGreaterEqual(len(valid), 40)
        harness_runtime._ensure_token()
        self.assertEqual(harness_runtime.TOKEN.read_bytes(), valid)

    def test_stale_pid_record_does_not_authorize_requests(self):
        harness_runtime.RECORD.write_text(json.dumps({'root': str(ROOT), 'pid': os.getpid(),
            'entry': str(ROOT / 'runtime' / 'harness' / 'sidecar.mjs'), 'created': 0}))
        with patch.object(harness_runtime, 'http') as http:
            self.assertFalse(harness_runtime.status()['running'])
            with self.assertRaisesRegex(RuntimeError, 'ownership'):
                harness_runtime.stop()
            http.assert_not_called()

    @unittest.skipUnless(os.name == 'nt' and (ROOT / 'runtime' / 'harness' / 'node_modules').is_dir(),
                         'Requires the bundled Windows Host')
    def test_bundled_host_starts_authenticates_and_stops_in_isolation(self):
        harness_runtime.TOKEN.write_bytes(b'truncated')
        # Keep this test's launcher handle until the background child exits.
        handles, popen = [], harness_runtime.subprocess.Popen
        def retain(*args, **kwargs):
            process = popen(*args, **kwargs)
            handles.append(process)
            return process
        with patch.object(harness_runtime.subprocess, 'Popen', retain):
            first = harness_runtime.start()
            try:
                self.assertTrue(first['running'])
                self.assertIn(str(ROOT / 'scripts' / 'patient_files.cjs'), handles[0].args)
                self.assertEqual(harness_runtime.start()['pid'], first['pid'])
                self.assertTrue(harness_runtime.http('/health')['instance_id'])
                self.assertTrue(harness_runtime.http('/models')['models'])
            finally:
                self.assertFalse(harness_runtime.stop()['running'])
                for process in handles:
                    process.wait(timeout=5)
        self.assertFalse(harness_runtime.status()['running'])


if __name__ == '__main__':
    unittest.main()
